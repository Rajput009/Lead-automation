"""Phase 2 sending routes: gated manual send, provider webhooks, status.

Endpoints registered on the app:

- ``POST /api/communications/<comm_id>/send`` — re-checks the Phase 1 DNC and
  consent gates, then drives the state machine ``Draft → Queued → Sent``
  (or ``Draft → Queued → Failed`` when the provider rejects the send). The
  adapter runs between two short transactions so no network I/O happens
  under ``BEGIN IMMEDIATE``.
- ``POST /api/webhooks/provider`` — unauthenticated but signature-verified
  (HMAC-SHA256 over the raw body, secret from ``ESTATEIQ_WEBHOOK_SECRET``);
  handles ``delivered`` / ``failed`` status callbacks and ``inbound``
  messages (including STOP/UNSUBSCRIBE opt-out keywords).
- ``GET /api/channels/status`` — read-only provider indicator for pipeline
  settings; never exposes credentials.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import sqlite3

from flask import current_app, jsonify, request

from ..app import (
    ApiError,
    CONSENT_CHANNELS,
    clean_text,
    enum_value,
    get_db,
    iso_datetime,
    make_id,
    parse_json_object,
    parse_timestamp,
    record_activity,
    serialize_communication,
)
from ..auth_routes import current_user, require_auth
from ..crm_routes import sync_lead_contact_clocks
from . import (
    NotConfiguredError,
    OutboundMessage,
    ProviderError,
    adapter_status,
    resolve_adapter,
)

SENDABLE_CHANNELS = {"WhatsApp", "SMS", "Email"}
OPT_OUT_KEYWORDS = {"STOP", "UNSUBSCRIBE"}

# Normalization applied to leads.phone in SQL so inbound webhook numbers match
# regardless of spacing, dashes, dots or a leading '+'.
_PHONE_COLUMN_EXPR = (
    "replace(replace(replace(replace(replace(replace(lower(phone),' ',''),'-',''),'+','')"
    ",'(',''),')',''),'.','')"
)


def _normalize_phone(value: str) -> str:
    text = (value or "").strip().lower()
    for char in (" ", "-", "+", "(", ")", "."):
        text = text.replace(char, "")
    return text


def _opt_out_keyword(body: str) -> str | None:
    """Return the matched opt-out keyword, if the inbound body is one."""
    normalized = (body or "").strip().upper().rstrip("!.,;:")
    return normalized if normalized in OPT_OUT_KEYWORDS else None


def register_channel_routes(app) -> None:
    """Register Phase 2 sending endpoints on the app."""

    @app.post("/api/communications/<comm_id>/send")
    @require_auth
    def send_communication(comm_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """SELECT c.*, l.agent_id AS lead_agent_id, l.do_not_contact AS lead_dnc,
                          l.phone AS lead_phone, l.email AS lead_email
                   FROM communications c JOIN leads l ON l.id=c.lead_id WHERE c.id=?""",
                (comm_id,),
            ).fetchone()
            user = current_user()
            if row is None or (user["role"] != "admin" and row["lead_agent_id"] != user["id"]):
                raise ApiError("Communication not found.", 404)
            if row["direction"] != "Outbound":
                raise ApiError("Only outbound communications can be sent.", 400)
            if row["channel"] not in SENDABLE_CHANNELS:
                raise ApiError("Only WhatsApp, SMS and Email communications can be sent. Call sending arrives in Phase 4.", 400)
            if row["status"] != "Draft":
                raise ApiError("Only draft communications can be sent.", 409)
            # Phase 1 gates re-checked at the send site: DNC blocks everything.
            if row["lead_dnc"]:
                raise ApiError("This lead is set to Do Not Contact. Sending is blocked.", 403)
            # ...and the latest per-channel consent must be Granted.
            consent = conn.execute(
                """SELECT status FROM contact_consents WHERE lead_id=? AND channel=?
                   ORDER BY recorded_at DESC,rowid DESC LIMIT 1""",
                (row["lead_id"], row["channel"]),
            ).fetchone()
            if consent is None or consent["status"] != "Granted":
                raise ApiError(f"Recorded consent for {row['channel']} is required before sending.", 403)
            destination = row["lead_email"] if row["channel"] == "Email" else row["lead_phone"]
            if not (destination or "").strip():
                field = "email address" if row["channel"] == "Email" else "phone number"
                raise ApiError(f"This lead has no {field} on file.", 400)
            now = iso_datetime()
            adapter = resolve_adapter(row["channel"])
            # Draft → Queued: gates passed; queued_at records the queue entry.
            # If the process dies before the provider call, the record stays
            # Queued (visible, unsent) — the honest mid-state of the machine.
            conn.execute(
                "UPDATE communications SET status='Queued', queued_at=?, updated_at=? WHERE id=?",
                (now, now, comm_id),
            )
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The send could not be queued because it conflicts with existing data.", 409) from None

        message = OutboundMessage(
            communication_id=row["id"],
            lead_id=row["lead_id"],
            channel=row["channel"],
            to=destination.strip(),
            subject=row["subject"],
            body=row["body"],
        )
        try:
            provider_message_id = adapter.send(message)
        except (ProviderError, NotConfiguredError) as exc:
            # Persist the failure (audit-complete) and report it to the caller.
            failed_at = iso_datetime()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "UPDATE communications SET status='Failed', provider=?, updated_at=? WHERE id=?",
                    (adapter.name, failed_at, comm_id),
                )
                record_activity(
                    conn, row["lead_id"], user["id"], "communication_send_failed",
                    f"Outbound {row['channel']} send failed via {adapter.name}: {row['subject'] or row['channel'] + ' outbound'}",
                    at=failed_at,
                )
                sync_lead_contact_clocks(conn, row["lead_id"])
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            raise ApiError(f"The provider could not accept this message: {exc}", 502)

        sent_at = iso_datetime()
        try:
            conn.execute("BEGIN IMMEDIATE")
            # Queued → Sent; occurred_at moves to the real contact moment so
            # the SLA clock reflects when the message actually went out.
            conn.execute(
                """UPDATE communications SET status='Sent', provider=?, provider_message_id=?,
                   occurred_at=?, updated_at=? WHERE id=?""",
                (adapter.name, provider_message_id, sent_at, sent_at, comm_id),
            )
            label = row["subject"] or f"{row['channel']} outbound"
            record_activity(
                conn, row["lead_id"], user["id"], "communication_sent",
                f"Outbound {row['channel']} (Sent) via {adapter.name}: {label}", at=sent_at,
            )
            sync_lead_contact_clocks(conn, row["lead_id"])
            saved = conn.execute("SELECT * FROM communications WHERE id=?", (comm_id,)).fetchone()
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        return jsonify(serialize_communication(saved))

    @app.post("/api/webhooks/provider")
    def provider_webhook():
        secret = str(current_app.config.get("PROVIDER_WEBHOOK_SECRET") or "")
        if not secret:
            # Fail closed: without a configured secret nobody can talk to us.
            raise ApiError("Provider webhook secret is not configured.", 503)
        raw = request.get_data() or b""
        signature = (request.headers.get("X-EstateIQ-Signature") or "").strip()
        expected = "sha256=" + hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise ApiError("Invalid webhook signature.", 401)
        data = parse_json_object()
        event = str(data.get("event") or "").strip().lower()
        conn = get_db()

        if event in {"delivered", "failed"}:
            provider_message_id = clean_text(
                data.get("providerMessageId"), "providerMessageId", required=True, max_length=200
            )
            new_status = "Delivered" if event == "delivered" else "Failed"
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT * FROM communications WHERE provider_message_id=?", (provider_message_id,)
                ).fetchone()
                if row is None:
                    conn.rollback()
                    raise ApiError("Unknown providerMessageId.", 404)
                # Idempotent: only a message we handed to a provider can move,
                # and each transition is applied at most once.
                if row["status"] in {"Queued", "Sent"}:
                    now = iso_datetime()
                    conn.execute(
                        "UPDATE communications SET status=?, updated_at=? WHERE id=?",
                        (new_status, now, row["id"]),
                    )
                    record_activity(
                        conn, row["lead_id"], None, f"communication_{event}",
                        f"Provider {event} callback for {row['channel']} message {provider_message_id}", at=now,
                    )
                    sync_lead_contact_clocks(conn, row["lead_id"])
                conn.commit()
            except ApiError:
                raise
            except Exception:
                conn.rollback()
                raise
            return jsonify({"processed": True, "status": new_status})

        if event == "inbound":
            channel = enum_value(data.get("channel"), "Channel", CONSENT_CHANNELS)
            body = clean_text(data.get("body"), "Body", max_length=4000)
            subject = clean_text(data.get("subject"), "Subject", max_length=200)
            provider = clean_text(data.get("provider"), "Provider", max_length=50)
            provider_message_id = clean_text(data.get("providerMessageId"), "providerMessageId", max_length=200)
            from_address = clean_text(data.get("from"), "from", max_length=254)
            explicit_lead_id = clean_text(data.get("leadId"), "leadId", max_length=100)

            lead = None
            if explicit_lead_id:
                lead = conn.execute("SELECT * FROM leads WHERE id=?", (explicit_lead_id,)).fetchone()
            if lead is None and from_address:
                if "@" in from_address:
                    lead = conn.execute(
                        "SELECT * FROM leads WHERE email<>'' AND email=? COLLATE NOCASE",
                        (from_address,),
                    ).fetchone()
                else:
                    digits = _normalize_phone(from_address)
                    if len(digits) >= 7:
                        lead = conn.execute(
                            f"SELECT * FROM leads WHERE phone<>'' AND {_PHONE_COLUMN_EXPR}=?",
                            (digits,),
                        ).fetchone()
            if lead is None:
                # Do not confirm existence to the provider; just accept.
                return jsonify({"processed": False, "reason": "no matching lead"}), 202

            now = iso_datetime()
            occurred_at = (
                parse_timestamp(data.get("occurredAt"), "Occurred at") if data.get("occurredAt") else now
            )
            keyword = _opt_out_keyword(body)
            try:
                conn.execute("BEGIN IMMEDIATE")
                comm_id = make_id("comm")
                conn.execute(
                    """INSERT INTO communications
                       (id,lead_id,agent_id,channel,direction,status,subject,body,outcome,
                        occurred_at,created_at,updated_at,provider,provider_message_id,queued_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        comm_id, lead["id"], None, channel, "Inbound", "Received",
                        subject, body, "", occurred_at, now, now, provider, provider_message_id, None,
                    ),
                )
                sync_lead_contact_clocks(conn, lead["id"])
                label = subject or f"{channel} inbound"
                record_activity(
                    conn, lead["id"], None, "communication_logged",
                    f"Inbound {channel} (Received): {label}", at=occurred_at,
                )
                opted_out = False
                if keyword:
                    # Same semantics as record_consent(OptedOut): flip DNC,
                    # write the consent row and the audit activity.
                    conn.execute(
                        """INSERT INTO contact_consents
                           (id,lead_id,channel,status,source,recorded_by,recorded_at,notes)
                           VALUES (?,?,?,?,?,?,?,?)""",
                        (
                            make_id("consent"), lead["id"], channel, "OptedOut",
                            "Provider webhook", None, now, f"Opt-out keyword '{keyword}' received via provider webhook",
                        ),
                    )
                    if not lead["do_not_contact"]:
                        conn.execute(
                            "UPDATE leads SET do_not_contact=1,updated_at=? WHERE id=?", (now, lead["id"])
                        )
                        record_activity(
                            conn, lead["id"], None, "consent_changed",
                            f"{channel} consent: OptedOut — do-not-contact enabled", at=now,
                        )
                    else:
                        record_activity(
                            conn, lead["id"], None, "consent_changed",
                            f"{channel} consent: OptedOut recorded", at=now,
                        )
                    opted_out = True
                conn.commit()
            except ApiError:
                conn.rollback()
                raise
            except sqlite3.IntegrityError:
                conn.rollback()
                raise ApiError("The inbound message could not be saved.", 409) from None
            return jsonify(
                {"processed": True, "communicationId": comm_id, "leadId": lead["id"], "optedOut": opted_out}
            ), 201

        raise ApiError("event must be one of: delivered, failed, inbound.", 400)

    @app.get("/api/channels/status")
    @require_auth
    def get_channels_status():
        webhook_configured = bool(str(current_app.config.get("PROVIDER_WEBHOOK_SECRET") or "").strip())
        return jsonify(adapter_status(webhook_configured))
