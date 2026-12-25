"""Reviewed outbound sends and authenticated provider callbacks."""
import hmac
import os
import time
from contextlib import contextmanager

from flask import current_app, jsonify, request

from .app import ApiError, clean_text, get_visible_lead, iso_datetime, make_id, parse_json_object
from .app import record_activity, serialize_communication
from .auth_routes import current_user, require_auth
from .channels import configured_channels
from .channels.base import Message, destination
from .crm_routes import require_consent, save_consent, sync_lead_contact_clocks
from .db import get_db


@contextmanager
def transaction():
    conn = get_db()
    conn.execute("BEGIN IMMEDIATE")
    with conn:
        yield conn


def communication(conn, message_id):
    row = conn.execute("SELECT * FROM communications WHERE id=?", (message_id,)).fetchone()
    if row is None:
        raise ApiError("Communication not found.", 404)
    return row


def prepare_send(conn, row, lead, actor_id, review=None):
    """Shared Phase 2 send gate and durable claim used by manual sends and automation."""
    if row["status"] != "Draft" or row["direction"] != "Outbound" or row["queued_at"]:
        raise ApiError("Only unsent outbound drafts can be sent.", 409)
    channel = row["channel"]
    if lead["do_not_contact"]:
        raise ApiError("This lead is marked Do Not Contact.", 403)
    if channel not in {"SMS", "WhatsApp", "Email", "Call"}:
        raise ApiError("This channel does not support sending.")
    require_consent(conn, lead["id"], channel)
    if channel == "Call":
        raise ApiError("Calls must be logged manually.")
    adapter = current_app.extensions["channels"].get(channel)
    if not adapter:
        raise ApiError(f"{channel} sending is unavailable. Check provider settings.", 503)
    address = lead["email" if channel == "Email" else "phone"]
    if review and (review.get("updatedAt") != row["updated_at"] or review.get("recipient") != address
                   or review.get("provider") != adapter.name):
        raise ApiError("The draft, recipient or provider changed. Review the message again.", 409)
    try:
        recipient = destination(channel, address)
    except ValueError as error:
        raise ApiError(str(error)) from error
    if not row["body"].strip() or (channel == "Email" and any(ch in row["subject"] for ch in "\r\n")):
        raise ApiError("Enter a message and use a single-line subject.")
    message = Message(row["id"], channel, recipient, row["subject"], row["body"])
    now = iso_datetime()
    conn.execute("UPDATE communications SET provider=?,queued_at=?,updated_at=?,agent_id=? WHERE id=?",
                 (adapter.name, now, now, actor_id, row["id"]))
    return message, adapter


def claim_draft(conn, message_id, review):
    row = communication(conn, message_id)
    lead = get_visible_lead(conn, row["lead_id"])
    return prepare_send(conn, row, lead, current_user()["id"], review)


def set_status(conn, row, status, provider_id):
    """A fast callback can arrive before the provider's HTTP response."""
    if row["provider_message_id"] and row["provider_message_id"] != provider_id:
        raise ApiError("Provider message ID mismatch.", 409)
    # A signed callback can resolve a timeout with no known provider ID.
    uncertain = row["status"] == "Failed" and not row["provider_message_id"] and provider_id
    if not uncertain and (row["status"] in {"Delivered", "Failed"} or row["status"] == status):
        return
    now = iso_datetime()
    occurred = now if row["status"] == "Draft" or uncertain else row["occurred_at"]
    conn.execute("""UPDATE communications SET status=?,provider_message_id=?,occurred_at=?,updated_at=?
                    WHERE id=?""", (status, provider_id, occurred, now, row["id"]))
    if status in {"Sent", "Delivered"}:
        conn.execute(
            """UPDATE appointment_reminders SET status='Sent', sent_at=COALESCE(sent_at, ?)
               WHERE communication_id=? AND status IN ('Pending','Queued')""",
            (now, row["id"]),
        )
    elif status == "Failed":
        conn.execute(
            """UPDATE appointment_reminders SET status='Failed'
               WHERE communication_id=? AND status IN ('Pending','Queued','Sent')""",
            (row["id"],),
        )
        conn.execute(
            """UPDATE auto_message_queue SET status='Failed', reason='Provider reported delivery failure', updated_at=?
               WHERE communication_id=? AND status IN ('Sent','NeedsReconciliation','Processing')""",
            (now, row["id"]),
        )
    if (row["status"] == "Draft" or uncertain) and status != "Failed":
        record_activity(conn, row["lead_id"], row["agent_id"], "communication_sent",
                        f"{row['channel']} sent via {row['provider']}", at=now)
    if status != "Sent" and row["status"] != status:
        record_activity(conn, row["lead_id"], row["agent_id"], "communication_" + status.lower(),
                        f"{row['channel']} {status.lower()}", at=now)
    sync_lead_contact_clocks(conn, row["lead_id"])


def signed_event():
    secret = current_app.config["MESSAGING_WEBHOOK_SECRET"]
    timestamp = request.headers.get("X-EstateIQ-Timestamp", "")
    signature = request.headers.get("X-EstateIQ-Signature", "")
    if not secret or not timestamp.isascii() or not timestamp.isdigit() or len(timestamp) > 12:
        raise ApiError("Invalid webhook signature.", 403)
    raw = request.get_data()
    digest = hmac.digest(secret.encode(), timestamp.encode() + b"." + raw, "sha256").hex()
    if abs(time.time() - int(timestamp)) > 300 or not hmac.compare_digest(digest.encode(), signature.encode()):
        raise ApiError("Invalid webhook signature.", 403)
    return parse_json_object()


def twilio_event():
    form = request.form
    channel = "WhatsApp" if form.get("From", "").startswith("whatsapp:") else "SMS"
    adapter = current_app.extensions["channels"].get(channel)
    if (not form.get("From") or not adapter or adapter.name != "twilio"
            or any(len(form.getlist(k)) != 1 for k in form)):
        raise ApiError("Invalid webhook signature.", 403)
    url = adapter.callback
    if request.query_string:
        url += "?" + request.query_string.decode("ascii", errors="replace")
    if not adapter.verify(url, form, request.headers.get("X-Twilio-Signature", "")):
        raise ApiError("Invalid webhook signature.", 403)
    sid = form.get("MessageSid")
    status = form.get("MessageStatus", "").lower()
    event = {"provider": "twilio", "providerMessageId": sid, "channel": channel}
    if status == "received" or (not status and "Body" in form):
        if form.get("To", "").removeprefix("whatsapp:") != adapter.sender:
            raise ApiError("Unknown receiving number.", 403)
        event.update(status="Received", sender=form["From"].removeprefix("whatsapp:"), body=form.get("Body"))
    else:
        states = {"delivered": "Delivered", "read": "Delivered", "failed": "Failed", "undelivered": "Failed"}
        event.update(status=states.get(status), communicationId=request.args.get("communicationId"))
    return event


def incoming_leads(conn, channel, sender):
    try:
        address = destination(channel, sender)
    except ValueError as error:
        raise ApiError(str(error)) from error
    if channel == "Email":
        return conn.execute("SELECT * FROM leads WHERE email=? COLLATE NOCASE", (address,)).fetchall()
    matches = []
    for lead in conn.execute("SELECT * FROM leads WHERE phone<>''"):
        try:
            if destination(channel, lead["phone"]) == address:
                matches.append(lead)
        except ValueError:
            continue
    return matches


def receive(conn, event, provider, provider_id, channel):
    body = clean_text(event.get("body"), "Message", max_length=4000, required=True)
    subject = clean_text(event.get("subject"), "Subject", max_length=200)
    sender = clean_text(event.get("sender"), "Sender", required=True)
    leads = incoming_leads(conn, channel, sender)
    if len(leads) != 1:
        raise ApiError("Sender must match exactly one lead.", 409 if leads else 404)
    lead = leads[0]
    now = iso_datetime()
    conn.execute("""INSERT INTO communications
        (id,lead_id,agent_id,channel,direction,status,subject,body,provider,provider_message_id,
         occurred_at,created_at,updated_at) VALUES (?,?,?,?,'Inbound','Received',?,?,?,?,?,?,?)""",
        (make_id("comm"), lead["id"], lead["agent_id"], channel, subject, body, provider, provider_id,
         now, now, now))
    record_activity(conn, lead["id"], lead["agent_id"], "communication_received", f"Incoming {channel}", at=now)
    if body.upper() in {"STOP", "UNSUBSCRIBE"}:
        save_consent(conn, lead, channel, "OptedOut", provider, "Inbound opt-out", lead["agent_id"], now)
    else:
        from .nurturing import handle_customer_reply
        handle_customer_reply(conn, lead["id"], at=now)
        from .scheduling import maybe_handle_inbound_scheduling
        maybe_handle_inbound_scheduling(conn, lead, body, provider_id, now=now)
    sync_lead_contact_clocks(conn, lead["id"])


def apply_event(conn, event):
    provider = clean_text(event.get("provider"), "Provider", max_length=40, required=True)
    provider_id = clean_text(event.get("providerMessageId"), "Provider message ID", required=True)
    status = event.get("status")
    channel = event.get("channel")
    row = conn.execute("SELECT * FROM communications WHERE provider=? AND provider_message_id=?",
                       (provider, provider_id)).fetchone()
    if status == "Received":
        if channel not in ("Email", "SMS", "WhatsApp"):
            raise ApiError("Unsupported inbound channel.")
        if row is None:
            receive(conn, event, provider, provider_id, channel)
        elif row["direction"] != "Inbound" or row["channel"] != channel:
            raise ApiError("Message ID already in use.", 409)
        return
    if status not in ("Delivered", "Failed"):
        raise ApiError("Unsupported delivery status.")
    if row is None and event.get("communicationId"):
        row = communication(conn, clean_text(event["communicationId"], "Communication ID", required=True))
    if not row or not row["queued_at"] or row["provider"] != provider or row["direction"] != "Outbound":
        raise ApiError("Unknown outbound message.", 404)
    if event.get("communicationId") and event["communicationId"] != row["id"]:
        raise ApiError("Communication ID mismatch.", 409)
    if channel and row["channel"] != channel:
        raise ApiError("Channel mismatch.", 409)
    set_status(conn, row, status, provider_id)
    # Derive queue status strictly from the persisted communication status so
    # fast or out-of-order callbacks can never create contradictory records.
    updated_comm = communication(conn, row["id"])
    now = iso_datetime()
    if updated_comm["status"] == "Failed":
        conn.execute(
            """UPDATE auto_message_queue SET status='Failed',reason=?,updated_at=?
               WHERE communication_id=? AND status IN ('Sent','NeedsReconciliation','Processing')""",
            ("Provider webhook reported delivery failure", now, row["id"]),
        )
    elif updated_comm["status"] in ("Sent", "Delivered", "Read"):
        conn.execute(
            """UPDATE auto_message_queue SET status='Sent',reason='',updated_at=?
               WHERE communication_id=? AND status='NeedsReconciliation'""",
            (now, row["id"]),
        )


def register_messaging(app):
    app.extensions["channels"] = app.config.get("CHANNEL_ADAPTERS")
    if app.extensions["channels"] is None:
        app.extensions["channels"] = configured_channels()
    app.config.setdefault("MESSAGING_WEBHOOK_SECRET", os.getenv("ESTATEIQ_WEBHOOK_SECRET", ""))

    @app.post("/api/communications/<message_id>/send")
    @require_auth
    def send_communication(message_id):
        review = parse_json_object() if request.get_data() else {}
        if (request.headers.get("Origin") and not request.headers.get("X-EstateIQ-Token")
                and not request.headers.get("Authorization")):
            raise ApiError("An authenticated request header is required.", 403)
        with transaction() as conn:
            message, adapter = claim_draft(conn, message_id, review)
        # Commit the claim before network I/O. A timeout must never trigger an automatic resend.
        try:
            provider_id = clean_text(adapter.send(message), "Provider ID", required=True)
        except Exception:
            with transaction() as conn:
                row = communication(conn, message_id)
                if row["status"] == "Draft":
                    set_status(conn, row, "Failed", "")
                else:
                    return jsonify(serialize_communication(row))
            raise ApiError("Provider could not confirm sending. Check delivery before trying again.", 502) from None
        with transaction() as conn:
            set_status(conn, communication(conn, message_id), "Sent", provider_id)
            return jsonify(serialize_communication(communication(conn, message_id)))

    @app.post("/api/webhooks/provider")
    def provider_webhook():
        twilio = request.mimetype == "application/x-www-form-urlencoded"
        event = twilio_event() if twilio else signed_event()
        if twilio and not event["status"]:
            return "", 204
        with transaction() as conn:
            apply_event(conn, event)
        if twilio:
            return "<Response/>", 200, {"Content-Type": "application/xml"}
        return jsonify({"ok": True})
