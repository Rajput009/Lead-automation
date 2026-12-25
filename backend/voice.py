"""Agent-first Twilio bridge with signed callbacks and consent checks."""
import re
from urllib.error import HTTPError
from xml.etree.ElementTree import Element, SubElement, tostring

from flask import Response, jsonify, request

from .app import ApiError, clean_text, get_visible_lead, iso_datetime, make_id, parse_json_object, record_activity
from .auth_routes import current_user, require_auth
from .calling import gate
from .channels.base import destination
from .channels.voice import configured_voice
from .crm_routes import sync_lead_contact_clocks
from .db import get_db
from .messaging import transaction
from . import phone_ai as ai, phone_reviews, voice_ops

TERMINAL = {"busy", "failed", "no-answer", "canceled", "completed"}
SID = r"CA[0-9a-fA-F]{32}"


def numbers(conn, lead, caller):
    if caller != lead["agent_id"]:
        raise ApiError("Only the assigned agent can place this call.", 403)
    agent = conn.execute("SELECT * FROM users WHERE id=? AND active=1 AND role='agent'", (caller,)).fetchone()
    if not agent:
        raise ApiError("The assigned agent is unavailable.", 403)
    consent = gate(conn, lead)
    try:
        source = destination("Call", agent["phone"])
        target = destination("Call", lead["phone"])
    except ValueError:
        raise ApiError("Check the agent and lead phone numbers.") from None
    if source == target:
        raise ApiError("The agent and lead need different phone numbers.")
    return consent, source, target


def state(conn, call_id):
    return conn.execute("SELECT * FROM voice_calls WHERE id=?", (call_id,)).fetchone()


def public(row):
    return dict(id=row["id"], provider=row["provider"] if "provider" in row.keys() else None, status=row["state"], startedAt=row["started_at"],
                finishedAt=row["finished_at"], duration=row["duration"])


def finish(conn, row, outcome, duration=None):
    now = row["finished_at"] or iso_datetime()
    connected = outcome in ("Connected", "Transferred", "Opted out", "Transfer unavailable", "Ended")
    conn.execute("UPDATE voice_calls SET state=?,finished_at=?,duration=? WHERE id=?",
                 (outcome, now, duration, row["id"]))
    summary = outcome + (f" · {duration}s" if duration is not None else "")
    conn.execute("UPDATE communications SET body=?,outcome=?,status=?,updated_at=? WHERE id=?",
                 (summary, outcome, "Logged" if connected else "Failed", now, row["communication_id"]))
    phone_reviews.prepare(conn, row, outcome, summary)
    if connected:
        sync_lead_contact_clocks(conn, row["lead_id"])
    if not row["finished_at"]:
        record_activity(conn, row["lead_id"], row["agent_id"], "voice_call", "Twilio call · " + summary, at=now)


def connect(conn, row, voice, form, xml):
    if row["state"] != "Awaiting confirmation":
        return
    if form.get("Digits") != "1":
        finish(conn, row, "Agent did not confirm")
        return
    lead = conn.execute("SELECT * FROM leads WHERE id=?", (row["lead_id"],)).fetchone()
    try:
        checked = numbers(conn, lead, row["agent_id"])
    except ApiError:
        checked = None
    if checked != (row["consent_id"], row["agent_phone"], row["lead_phone"]):
        finish(conn, row, "Contact details or consent changed")
        return
    conn.execute("UPDATE voice_calls SET state='Dialing lead' WHERE id=?", (row["id"],))
    dial = SubElement(xml, "Dial", callerId=voice.sender, timeout="25", answerOnBridge="true",
                      action=voice.url(row["id"], "result"), method="POST")
    number = SubElement(dial, "Number", statusCallback=voice.url(row["id"], "child"),
                        statusCallbackEvent="initiated ringing answered completed", statusCallbackMethod="POST")
    number.text = row["lead_phone"]


def child_outcome(conn, row, event, form, status):
    raw = form.get("DialCallDuration" if event == "result" else "CallDuration", "")
    duration = int(raw) if re.fullmatch(r"[0-9]{1,8}", raw) else None
    outcome = "Connected" if status == "completed" else "Lead " + status
    if row["finished_at"] and row["state"] == outcome and (row["duration"] is not None or duration is None):
        return
    finish(conn, row, outcome, duration)


def progress(conn, row, event, form):
    status = form.get("DialCallStatus" if event == "result" else "CallStatus", "")
    if event == "status":
        if status in TERMINAL:
            if row["state"] == "In conversation":
                finish(conn, row, "Connected")
            elif row["state"] in ("Dialing lead", "Lead ringing"):
                finish(conn, row, "Call ended")
            else:
                finish(conn, row, "Agent " + ("did not confirm" if status == "completed" else status))
        elif status == "ringing" and row["state"] in ("Starting", "Agent queued", "Unconfirmed"):
            conn.execute("UPDATE voice_calls SET state='Agent ringing' WHERE id=?", (row["id"],))
        return
    if row["state"] not in ("Dialing lead", "Lead ringing", "In conversation"):
        raise ApiError("Unexpected call stage.", 409)
    if status in TERMINAL:
        child_outcome(conn, row, event, form, status)
    elif status == "in-progress":
        conn.execute("UPDATE voice_calls SET state='In conversation' WHERE id=?", (row["id"],))
    elif status == "ringing" and row["state"] == "Dialing lead":
        conn.execute("UPDATE voice_calls SET state='Lead ringing' WHERE id=?", (row["id"],))


def register_voice(app):
    voice = app.config["VOICE_ADAPTER"] if "VOICE_ADAPTER" in app.config else configured_voice()

    ai.register(app, voice)
    phone_reviews.register(app)
    voice_ops.register(app, voice)

    @app.get("/api/leads/<lead_id>/voice")
    @require_auth
    def voice_history(lead_id):
        conn = get_db()
        lead = get_visible_lead(conn, lead_id)
        rows = conn.execute("""SELECT v.*,a.provider,c.checked_at,c.result,c.staff_test,c.verdict
            FROM voice_calls v LEFT JOIN phone_ai a ON a.call_id=v.id
            LEFT JOIN voice_checks c ON c.call_id=v.id WHERE lead_id=? ORDER BY v.rowid DESC""", (lead_id,))
        reason = ""
        if not voice:
            reason = "Twilio Voice is unavailable."
        else:
            try:
                _, source, target = numbers(conn, lead, current_user()["id"])
            except ApiError as error:
                reason = error.message
        return jsonify(providers=ai.available(), reason=reason, agentPhone=current_user()["phone"],
                       testAllowed=not reason and voice_ops.staff_numbers(source, target),
                       calls=[dict(public(row), checkedAt=row["checked_at"], check=row["result"],
                                   test=bool(row["staff_test"]), verdict=row["verdict"]) for row in rows])

    @app.post("/api/leads/<lead_id>/voice")
    @require_auth
    def voice_start(lead_id):
        if not voice:
            raise ApiError("Twilio Voice is unavailable.", 503)
        if request.headers.get("Origin") and not (request.headers.get("Authorization") or request.headers.get("X-EstateIQ-Token")):
            raise ApiError("An authenticated request header is required.", 403)
        data = parse_json_object()
        key = clean_text(data.get("requestId"), "Request ID", required=True, max_length=100)
        provider = data.get("provider")
        staff_test = data.get("staffTest") is True
        if staff_test and (provider not in ai.available() or not voice_ops.ready(voice, provider)):
            raise ApiError("Run successful Twilio and provider checks before testing.", 409)
        actor = current_user()["id"]
        with transaction() as conn:
            lead = get_visible_lead(conn, lead_id)
            consent, source, target = numbers(conn, lead, actor)
            if data.get("agentPhone") != current_user()["phone"] or data.get("leadPhone") != lead["phone"]:
                raise ApiError("Phone details changed. Review the numbers again.", 409)
            previous = conn.execute("SELECT * FROM voice_calls WHERE lead_id=? AND request_id=?",
                                    (lead_id, key)).fetchone()
            if previous:
                return jsonify(public(previous))
            if conn.execute("SELECT 1 FROM voice_calls WHERE finished_at IS NULL AND (agent_id=? OR lead_id=?)",
                            (actor, lead_id)).fetchone():
                raise ApiError("An active call already exists.", 409)
            now = iso_datetime()
            call_id, comm_id = make_id("voice"), make_id("comm")
            conn.execute("""INSERT INTO communications
                (id,lead_id,agent_id,channel,direction,status,provider,subject,body,occurred_at,created_at,updated_at)
                VALUES (?,?,?,'Call','Outbound','Draft','twilio','Agent call','Waiting for Twilio',?,?,?)""",
                (comm_id, lead_id, actor, now, now, now))
            conn.execute("""INSERT INTO voice_calls
                (id,lead_id,agent_id,communication_id,request_id,consent_id,agent_phone,lead_phone,state,started_at)
                VALUES (?,?,?,?,?,?,?,?,'Starting',?)""", (call_id, lead_id, actor, comm_id, key, consent, source, target, now))
            if provider is not None:
                ai.reserve(conn, call_id, provider, data, target, comm_id)
                if staff_test:
                    if not voice_ops.staff_numbers(source, target):
                        raise ApiError("Both numbers must be approved staff test numbers.", 403)
                    conn.execute("INSERT INTO voice_checks(call_id,staff_test) VALUES (?,1)", (call_id,))
                    conn.execute("UPDATE communications SET subject=? WHERE id=?",
                                 ("Staff test · " + provider, comm_id))
        try:
            sid = voice.dial_agent(call_id, target, ai=True) if provider is not None else voice.dial_agent(call_id, source)
        except (OSError, ValueError, KeyError, TypeError) as error:
            with transaction() as conn:
                row = state(conn, call_id)
                if row["state"] == "Starting":
                    if isinstance(error, HTTPError) and 400 <= error.code < 500 and error.code != 408:
                        finish(conn, row, "Twilio rejected call")
                    else:
                        conn.execute("UPDATE voice_calls SET state='Unconfirmed' WHERE id=?", (call_id,))
                return jsonify(public(state(conn, call_id))), 202
        with transaction() as conn:
            row = state(conn, call_id)
            if row["parent_sid"] and row["parent_sid"] != sid:
                raise ApiError("Twilio call identifier conflict.", 409)
            conn.execute("""UPDATE voice_calls SET parent_sid=?,state=CASE WHEN state='Starting'
                THEN ? ELSE state END WHERE id=?""", (sid, "Lead queued" if provider else "Agent queued", call_id))
            return jsonify(public(state(conn, call_id))), 201

    @app.post("/api/webhooks/voice/<call_id>/<event>")
    def voice_callback(call_id, event):
        form = request.form
        if (not voice or event not in ("answer", "confirm", "status", "child", "result", "handoff", "stop", "transfer_result")
                or request.query_string or any(len(form.getlist(k)) != 1 for k in form)
                or not voice.verify(voice.url(call_id, event), form, request.headers.get("X-Twilio-Signature", ""))
                or form.get("AccountSid") != voice.account):
            raise ApiError("Invalid voice callback.", 403)
        parent = form.get("ParentCallSid" if event == "child" else "CallSid", "")
        child = form.get("CallSid" if event == "child" else "DialCallSid", "")
        if not re.fullmatch(SID, parent) or (child and not re.fullmatch(SID, child)):
            raise ApiError("Invalid call identifier.", 403)
        bridge = None
        xml = Element("Response")
        with transaction() as conn:
            row = state(conn, call_id)
            if (not row or row["parent_sid"] not in (None, parent)
                    or (child and row["child_sid"] not in (None, child))):
                raise ApiError("Unknown voice call.", 403)
            if row["finished_at"] and event in ("result", "child") and row["state"] in ("Call ended", "Connected"):
                # Parent completion can arrive before the child outcome or duration.
                status = form.get("DialCallStatus" if event == "result" else "CallStatus")
                if status in TERMINAL and (row["state"] == "Call ended" or status == "completed"):
                    child_outcome(conn, row, event, form, status)
            if not row["finished_at"]:
                conn.execute("UPDATE voice_calls SET parent_sid=?,child_sid=coalesce(child_sid,?) WHERE id=?",
                             (parent, child or None, call_id))
                detail = ai.detail(conn, call_id)
                if detail:
                    bridge = ai.callback(conn, detail, voice, event, form, xml)
                elif event in ("stop", "handoff", "transfer_result"):
                    raise ApiError("Unexpected call type.", 403)
                elif event == "answer" and row["state"] in ("Starting", "Agent queued", "Agent ringing", "Unconfirmed"):
                    conn.execute("UPDATE voice_calls SET state='Awaiting confirmation' WHERE id=?", (call_id,))
                    gather = SubElement(xml, "Gather", input="dtmf", numDigits="1", timeout="8",
                                        actionOnEmptyResult="true", action=voice.url(call_id, "confirm"), method="POST")
                    SubElement(gather, "Say").text = "Estate IQ. Press 1 to connect to your lead."
                elif event == "confirm":
                    connect(conn, row, voice, form, xml)
                elif event in ("status", "result", "child"):
                    progress(conn, row, event, form)
        if bridge:
            return ai.bridge(voice, bridge)
        if event in ("status", "child"):
            return "", 204
        SubElement(xml, "Hangup")
        return Response(tostring(xml, encoding="utf-8"), mimetype="application/xml")
