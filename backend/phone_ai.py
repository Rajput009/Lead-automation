"""Staff-initiated Twilio AI pilot. Only the carrier can supply call progress."""
import json
import os
import re
import secrets
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

from flask import Response, jsonify, request

from .app import ApiError, clean_text, get_visible_lead, iso_datetime, utc_now
from .auth_routes import current_user, require_auth
from .crm_routes import save_consent
from .db import get_db
from .messaging import transaction
from .web_voice import CONFIG, settings


def available():
    enabled = os.getenv("ESTATEIQ_AI_PHONE", "").split(",")
    return [p for p in CONFIG if p in enabled and all(settings(p))]


def reserve(conn, cid, provider, data, target, comm):
    if provider not in available():
        raise ApiError("AI phone provider is disabled.", 403)
    if target not in os.getenv("ESTATEIQ_AI_DESTINATIONS", "").split(","):
        raise ApiError("This number is outside the AI pilot.", 403)
    now = utc_now()
    if not (int(os.getenv("AI_START_UTC", "4")) <= now.hour < int(os.getenv("AI_END_UTC", "15"))):
        raise ApiError("Outside configured calling hours.", 403)
    count = conn.execute("""SELECT count(*) FROM phone_ai JOIN voice_calls ON id=call_id
                            WHERE substr(started_at,1,10)=?""", (now.date().isoformat(),)).fetchone()[0]
    if count >= int(os.getenv("AI_DAILY_LIMIT", "10")):
        raise ApiError("Daily AI call limit reached.", 429)
    evidence = clean_text(data.get("evidence"), "AI callback permission", required=True, max_length=300)
    conn.execute("INSERT INTO phone_ai(call_id,provider,evidence,capability) VALUES (?,?,?,?)",
                 (cid, provider, evidence, secrets.token_urlsafe(32)))
    conn.execute("UPDATE communications SET subject=? WHERE id=?", (provider + " AI viewing callback", comm))


def detail(conn, cid):
    return conn.execute("SELECT * FROM voice_calls JOIN phone_ai ON id=call_id WHERE id=?", (cid,)).fetchone()


def valid(conn, row):
    from .voice import numbers
    lead = conn.execute("SELECT * FROM leads WHERE id=?", (row["lead_id"],)).fetchone()
    try:
        return (row["provider"] in available()
                and row["lead_phone"] in os.getenv("ESTATEIQ_AI_DESTINATIONS", "").split(",")
                and numbers(conn, lead, row["agent_id"]) ==
                (row["consent_id"], row["agent_phone"], row["lead_phone"]))
    except ApiError:
        return False


def update(conn, row, status):
    conn.execute("UPDATE voice_calls SET state=? WHERE id=?", (status, row["id"]))


def opt_out(conn, row):
    lead = conn.execute("SELECT * FROM leads WHERE id=?", (row["lead_id"],)).fetchone()
    save_consent(conn, lead, "Call", "OptedOut", "AI phone", "Requested during call",
                 row["agent_id"], iso_datetime())
    update(conn, row, "Opted out")


def callback(conn, row, voice, event, form, xml):
    from .voice import TERMINAL, finish
    cid, state = row["id"], row["state"]
    if event == "status":
        status = form.get("CallStatus")
        if status in TERMINAL:
            duration = form.get("CallDuration", "")
            outcome = "Lead " + status if status != "completed" else state
            if outcome == "AI session":
                outcome = "Connected"
            elif outcome in ("Starting", "Lead queued", "Lead ringing", "Awaiting choice", "Unconfirmed"):
                outcome = "No confirmation"
            finish(conn, row, outcome, int(duration) if duration.isdigit() else None)
        elif status == "ringing" and state in ("Starting", "Lead queued", "Unconfirmed"):
            update(conn, row, "Lead ringing")
        return
    if event in ("transfer_result", "result"):
        if (event, state) not in (("transfer_result", "Transferring"), ("result", "AI session")):
            return
        success = form.get("DialCallStatus") == "completed"
        if state == "Transferring":
            update(conn, row, "Transferred" if success else "Transfer unavailable")
            if not success:
                ET.SubElement(xml, "Say").text = "Your agent is unavailable. Goodbye."
        elif not success:
            update(conn, row, "AI connection failed")
        return
    if event in ("stop", "child"):
        return
    if not valid(conn, row):
        update(conn, row, "Permission or details changed")
        return
    if event == "answer" and state in ("Starting", "Lead queued", "Lead ringing", "Unconfirmed"):
        update(conn, row, "Awaiting choice")
        gather = ET.SubElement(xml, "Gather", input="dtmf", numDigits="1", timeout="8",
                               action=voice.url(cid, "confirm"), actionOnEmptyResult="true")
        ET.SubElement(gather, "Say").text = (
            "Estate IQ calling about a requested callback. If you requested this call, "
            "press 1 to speak with an AI assistant, or 2 for a person. "
            "Press 9 to opt out of further contact. Otherwise hang up.")
    elif event == "confirm" and state == "Awaiting choice":
        digit = form.get("Digits")
        if digit == "1":
            update(conn, row, "AI session")
            return dict(row)
        if digit == "9":
            opt_out(conn, row)
            ET.SubElement(xml, "Say").text = "You have been opted out."
        elif digit == "2":
            handoff(conn, row, voice, xml)
        else:
            update(conn, row, "No confirmation")
    elif event == "handoff" and state == "Transfer requested":
        handoff(conn, row, voice, xml)


def handoff(conn, row, voice, xml):
    update(conn, row, "Transferring")
    dial = ET.SubElement(xml, "Dial", callerId=voice.sender, timeout="25", timeLimit="300",
                         action=voice.url(row["id"], "transfer_result"))
    ET.SubElement(dial, "Number").text = row["agent_phone"]


def provider_xml(voice, row):
    provider, cid = row["provider"], row["id"]
    xml = ET.Element("Response")
    token = row["capability"]
    if provider == "openai":
        url = voice.url(cid, "media").replace("https://", "wss://")
        stream = ET.SubElement(ET.SubElement(xml, "Connect"), "Stream", url=url)
        ET.SubElement(stream, "Parameter", name="session", value=token)
        return xml
    key, agent = settings(provider)
    data = dict(agent_id=agent, from_number=voice.sender, to_number=row["lead_phone"], direction="outbound")
    headers = {"Content-Type": "application/json"}
    variables = {"session_ref": token}
    if provider == "retell":
        url = "https://api.retellai.com/v2/register-phone-call"
        headers["Authorization"] = "Bearer " + key
        data["retell_llm_dynamic_variables"] = variables
    else:
        url = "https://api.elevenlabs.io/v1/convai/twilio/register-call"
        headers["xi-api-key"] = key
        data["conversation_initiation_client_data"] = {"dynamic_variables": variables}
    with urlopen(Request(url, json.dumps(data).encode(), headers), timeout=7) as response:
        if provider == "retell":
            call = json.load(response)["call_id"]
            if not re.fullmatch(r"[a-zA-Z0-9_-]+", call):
                raise ValueError()
            dial = ET.SubElement(xml, "Dial", action=voice.url(cid, "result"), timeLimit="300")
            ET.SubElement(dial, "Sip").text = f"sip:{call}@sip.retellai.com;transport=tls"
        else:
            stream = ET.fromstring(response.read()).find("./Connect/Stream")
            if stream is None or not stream.get("url", "").startswith("wss://"):
                raise ValueError()
            ET.SubElement(xml, "Connect").append(stream)
    return xml


def bridge(voice, row):
    try:
        xml = provider_xml(voice, row)
    except (OSError, ValueError, TypeError, KeyError, ET.ParseError):
        xml = ET.Element("Response")
        with transaction() as conn:
            current = detail(conn, row["id"])
            if current and current["state"] == "AI session" and not current["finished_at"]:
                if valid(conn, current):
                    handoff(conn, current, voice, xml)
                else:
                    update(conn, current, "AI unavailable")
    ET.SubElement(xml, "Hangup")
    return Response(ET.tostring(xml), mimetype="application/xml")


def control(voice, cid, action, lead_id=None, token=None):
    with transaction() as conn:
        row = detail(conn, cid)
        if not row or not voice or row["finished_at"] or row["state"] != "AI session":
            raise ApiError("No active AI session.", 409)
        if lead_id:
            get_visible_lead(conn, lead_id)
            if row["lead_id"] != lead_id or row["agent_id"] != current_user()["id"]:
                raise ApiError("Assigned agent only.", 403)
        elif not token or not secrets.compare_digest(row["capability"], token):
            raise ApiError("Invalid session.", 403)
        if action == "transfer" and valid(conn, row):
            update(conn, row, "Transfer requested")
        elif action == "opt_out":
            opt_out(conn, row)
        elif action == "end":
            update(conn, row, "Ended")
        else:
            raise ApiError("Action unavailable.", 409)
    try:
        voice.redirect(row["parent_sid"], voice.url(cid, "handoff" if action == "transfer" else "stop"))
    except (OSError, ValueError, KeyError, TypeError):
        with transaction() as conn:
            if action == "transfer":
                conn.execute("""UPDATE voice_calls SET state='AI session'
                                WHERE id=? AND state='Transfer requested' AND finished_at IS NULL""", (cid,))
        raise ApiError("Twilio did not confirm the change. Check call status.", 502) from None


def register(app, voice):
    @app.post("/api/leads/<lead_id>/voice/<cid>/<action>")
    @require_auth
    def phone_control(lead_id, cid, action):
        if not (request.headers.get("Authorization") or request.headers.get("X-EstateIQ-Token")):
            raise ApiError("Authenticated header required.", 403)
        control(voice, cid, action, lead_id=lead_id)
        return jsonify(ok=True)

    @app.post("/api/webhooks/voice/tool/<action>")
    def phone_tool(action):
        token = request.headers.get("X-Session-Ref", "")
        item = get_db().execute("SELECT call_id FROM phone_ai WHERE capability=?", (token,)).fetchone()
        if not item:
            raise ApiError("Unknown session.", 403)
        if action == "recap":
            from .app import parse_json_object
            from .phone_reviews import recap
            data = parse_json_object()
            args = data.get("args", data)
            if not isinstance(args, dict):
                raise ApiError("Expected recap fields.")
            recap(item[0], token, args)
        else:
            control(voice, item[0], action, token=token)
        return jsonify(ok=True)

    if voice and "openai" in available():
        from .phone_stream import register_stream
        register_stream(app, voice)
