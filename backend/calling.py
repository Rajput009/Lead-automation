"""Interactive, text-only outbound call simulation."""
import json
import re
from datetime import datetime, timedelta

from flask import jsonify

from .app import (ApiError, clean_text, enum_value, get_visible_lead, iso_datetime,
                  make_id, parse_json_object, record_activity, utc_now)
from .auth_routes import current_user, require_auth
from .channels.base import destination
from .db import get_db
from .messaging import transaction

PROMPTS = {
    "English": ("Hello, I’m EstateIQ’s AI assistant. Am I speaking with the person who requested a callback? May we continue?",
                "What day and time would suit you for a viewing?",
                "What property type, location and budget would you prefer?",
                "What would you like the agent to follow up on?",
                "Thank you. I’ll pass your request to the agent for review."),
    "Urdu": ("السلام علیکم، میں EstateIQ کا اے آئی معاون ہوں۔ کیا آپ نے رابطے کی درخواست کی تھی اور کیا ہم بات جاری رکھ سکتے ہیں؟",
             "آپ کس دن اور وقت پراپرٹی دیکھنا چاہیں گے؟",
             "آپ کس قسم کی پراپرٹی، علاقے اور بجٹ میں دلچسپی رکھتے ہیں؟",
             "آپ کس بارے میں ایجنٹ سے بات کرنا چاہیں گے؟",
             "شکریہ، میں آپ کی درخواست ایجنٹ کو بھیج دوں گا۔"),
    "Roman Urdu": ("Assalam-o-Alaikum, main EstateIQ ka AI assistant hoon. Kya aap ne callback ki darkhwast ki thi? Kya hum baat kar sakte hain?",
                   "Aap kis din aur waqt property dekhna chahenge?",
                   "Aap kis qisam ki property, ilaqa aur budget pasand karenge?",
                   "Aap agent se kis bare mein baat karna chahenge?",
                   "Shukriya. Main aap ki darkhwast agent tak pohancha doon ga."),
}
PURPOSES = {"Viewing": 1, "Qualification": 2, "Follow-up": 3}
OUTCOMES = {"Viewing": "Viewing requested", "Qualification": "Requirements collected", "Follow-up": "Follow-up requested"}
TERMINAL = {"busy": "Busy", "no_answer": "No answer", "voicemail": "Voicemail",
            "wrong_person": "Wrong recipient", "decline": "Declined", "stop": "Opted out",
            "human": "Human requested", "callback": "Callback requested", "end": "Ended by agent"}


def gate(conn, lead):
    if lead["do_not_contact"]:
        raise ApiError("This lead is marked Do Not Contact.", 403)
    if conn.execute("SELECT 1 FROM pipeline_stages WHERE name=? AND (is_won OR is_lost)",
                    (lead["status"],)).fetchone():
        raise ApiError("This lead is closed.", 403)
    consent = conn.execute("""SELECT id,status FROM contact_consents WHERE lead_id=? AND channel='Call'
                              ORDER BY recorded_at DESC,rowid DESC LIMIT 1""", (lead["id"],)).fetchone()
    if not consent or consent["status"] != "Granted":
        raise ApiError("Record Call consent before calling.", 403)
    try:
        destination("Call", lead["phone"])
    except ValueError as error:
        raise ApiError(str(error)) from None
    return consent["id"]


def serialize(row):
    start = datetime.fromisoformat(row["started_at"])
    end = datetime.fromisoformat(row["ended_at"]) if row["ended_at"] else utc_now()
    return dict(id=row["id"], state=row["state"], revision=row["revision"], purpose=row["purpose"],
                language=row["language"], evidence=row["evidence"], transcript=json.loads(row["transcript"]),
                summary=row["summary"], outcome=row["outcome"], startedAt=row["started_at"],
                seconds=max(0, int((end - start).total_seconds())), taskId=row["task_id"])


def session(conn, lead_id, call_id):
    row = conn.execute("SELECT * FROM call_sessions WHERE lead_id=? AND id=?", (lead_id, call_id)).fetchone()
    if not row:
        raise ApiError("Call not found.", 404)
    return row


def finish(conn, row, outcome, summary, transcript):
    now = iso_datetime()
    elapsed = int((utc_now() - datetime.fromisoformat(row["started_at"])).total_seconds())
    conn.execute("""UPDATE call_sessions SET state='ended',ended_at=?,outcome=?,summary=?,
                    transcript=?,revision=revision+1 WHERE id=?""",
                 (now, outcome, summary, json.dumps(transcript, ensure_ascii=False), row["id"]))
    conn.execute("UPDATE communications SET body=?,outcome=?,updated_at=? WHERE id=?",
                 (summary, outcome, now, row["communication_id"]))
    record_activity(conn, row["lead_id"], current_user()["id"], "call_simulated",
                    f"Simulated call · {outcome} · {elapsed}s", at=now)


def advance(conn, row, data):
    action = data.get("action")
    text = clean_text(data.get("text"), "Customer response", max_length=1000)
    transcript = json.loads(row["transcript"])
    prompts = PROMPTS[row["language"]]
    greeting = row["state"] == "greeting"
    if action == "answer" and greeting:
        transcript.extend([dict(speaker="Customer", text="Identity confirmed. Agreed to continue."),
                           dict(speaker="AI", text=prompts[PURPOSES[row["purpose"]]])])
        conn.execute("UPDATE call_sessions SET state='conversation',transcript=?,revision=revision+1 WHERE id=?",
                     (json.dumps(transcript, ensure_ascii=False), row["id"]))
        return
    if action == "reply" and not greeting and text:
        transcript.append(dict(speaker="Customer", text=text))
        if re.search(r"\b(stop|unsubscribe|do not call|don.t call|call mat)\b|کال نہ|رابطہ نہ", text, re.I):
            action = "stop"
        elif re.search(r"\b(human|agent|manager|complaint|negotiate)\b|ایجنٹ|شکایت", text, re.I):
            action = "human"
        elif re.search(r"\b(call back|callback|call later|call me later)\b|بعد میں کال", text, re.I):
            action = "callback"
        elif re.search(r"\b(no thanks|not interested|no thank you|nahi chahiye)\b|دلچسپی نہیں", text, re.I):
            action = "decline"
        elif len(transcript) == 4 and re.search(r"\b(price|available|availability|qeemat|cost)\b|قیمت", text, re.I):
            transcript.append(dict(speaker="AI", text={
                "English": "The agent can verify the current price and availability. Which property should they check?",
                "Urdu": "ایجنٹ قیمت اور دستیابی کی تصدیق کر سکتا ہے۔ کس پراپرٹی کے بارے میں جاننا چاہیں گے؟",
                "Roman Urdu": "Agent qeemat aur availability check kar sakta hai. Kis property ke bare mein poochna hai?",
            }[row["language"]]))
            conn.execute("UPDATE call_sessions SET transcript=?,revision=revision+1 WHERE id=?",
                         (json.dumps(transcript, ensure_ascii=False), row["id"]))
            return
        else:
            transcript.append(dict(speaker="AI", text=prompts[4]))
            outcome = "Property question" if len(transcript) > 5 else OUTCOMES[row["purpose"]]
            details = " · ".join(t["text"] for t in transcript[3:] if t["speaker"] == "Customer")
            finish(conn, row, outcome, f"{outcome} · {details}"[:1500], transcript)
            return
    if action not in TERMINAL or (not greeting and action in ("busy", "no_answer", "voicemail", "wrong_person")):
        raise ApiError("Choose a valid response for this stage.")
    outcome = TERMINAL[action]
    if action in ("busy", "voicemail", "no_answer"):
        transcript = []
    elif not text:
        transcript.append(dict(speaker="Scenario", text=outcome))
    summary = outcome + (" · " + text if text else "")
    finish(conn, row, outcome, summary, transcript)


def register_calls(app):
    @app.get("/api/leads/<lead_id>/calls")
    @require_auth
    def calls(lead_id):
        conn = get_db()
        get_visible_lead(conn, lead_id)
        rows = conn.execute("SELECT * FROM call_sessions WHERE lead_id=? ORDER BY rowid DESC", (lead_id,))
        return jsonify([serialize(row) for row in rows])

    @app.post("/api/leads/<lead_id>/calls")
    @require_auth
    def start(lead_id):
        data = parse_json_object()
        if data.get("mode") != "simulation":
            raise ApiError("Choose simulation mode.")
        purpose = enum_value(data.get("purpose"), "Purpose", set(PURPOSES))
        language = enum_value(data.get("language"), "Language", set(PROMPTS))
        evidence = clean_text(data.get("evidence"), "Callback request", required=True, max_length=500)
        key = clean_text(data.get("requestId"), "Request ID", required=True, max_length=100)
        with transaction() as conn:
            lead = get_visible_lead(conn, lead_id)
            previous = conn.execute("SELECT * FROM call_sessions WHERE lead_id=? AND request_id=?",
                                    (lead_id, key)).fetchone()
            if previous:
                if (previous["purpose"], previous["language"], previous["evidence"]) != (purpose, language, evidence):
                    raise ApiError("This request ID was used for a different simulation.", 409)
                return jsonify(serialize(previous))
            consent = gate(conn, lead)
            if conn.execute("""SELECT 1 FROM call_sessions WHERE lead_id=?
                               AND state IN ('greeting','conversation')""", (lead_id,)).fetchone():
                raise ApiError("Resume the active simulation first.", 409)
            now = iso_datetime()
            call_id, comm_id = make_id("call"), make_id("comm")
            actor = current_user()["id"]
            conn.execute("""INSERT INTO communications
                (id,lead_id,agent_id,channel,direction,status,provider,subject,body,occurred_at,created_at,updated_at)
                VALUES (?,?,?,'Call','Outbound','Logged','simulation',?,'Simulation in progress',?,?,?)""",
                (comm_id, lead_id, actor, "Simulated AI call · " + purpose, now, now, now))
            transcript = json.dumps([dict(speaker="AI", text=PROMPTS[language][0])], ensure_ascii=False)
            conn.execute("""INSERT INTO call_sessions
                (id,lead_id,communication_id,agent_id,request_id,consent_id,purpose,language,evidence,state,transcript,started_at)
                VALUES (?,?,?,?,?,?,?,?,?,'greeting',?,?)""",
                (call_id, lead_id, comm_id, actor, key, consent, purpose, language, evidence, transcript, now))
            return jsonify(serialize(session(conn, lead_id, call_id))), 201

    @app.post("/api/leads/<lead_id>/calls/<call_id>/turn")
    @require_auth
    def turn(lead_id, call_id):
        data = parse_json_object()
        with transaction() as conn:
            lead = get_visible_lead(conn, lead_id)
            row = session(conn, lead_id, call_id)
            if row["state"] not in ("greeting", "conversation") or row["revision"] != data.get("revision"):
                raise ApiError("This simulation changed. Reload the lead.", 409)
            try:
                if gate(conn, lead) != row["consent_id"]:
                    raise ApiError("Consent changed.", 403)
            except ApiError:
                finish(conn, row, "Contact blocked", "Simulation stopped after a contact permission change.",
                       json.loads(row["transcript"]))
            else:
                advance(conn, row, data)
            return jsonify(serialize(session(conn, lead_id, call_id)))

    @app.post("/api/leads/<lead_id>/calls/<call_id>/review")
    @require_auth
    def review(lead_id, call_id):
        data = parse_json_object()
        summary = clean_text(data.get("summary"), "Summary", required=True, max_length=1500)
        with transaction() as conn:
            lead = get_visible_lead(conn, lead_id)
            row = session(conn, lead_id, call_id)
            if row["state"] != "ended" or row["revision"] != data.get("revision"):
                raise ApiError("This call has already been reviewed or changed.", 409)
            task_id = None
            now = iso_datetime()
            if data.get("createTask") is True:
                if row["outcome"] in ("Opted out", "Wrong recipient", "Declined", "Contact blocked"):
                    raise ApiError("Follow-up is blocked for this outcome.", 403)
                gate(conn, lead)
                task_id = make_id("task")
                conn.execute("""INSERT INTO tasks
                    (id,lead_id,agent_id,title,type,priority,due_at,notes,created_at,updated_at)
                    VALUES (?,?,?,?,'General',?,?,?,?,?)""",
                    (task_id, lead_id, lead["agent_id"], "Review simulated call · " + row["outcome"],
                     lead["priority"], iso_datetime(utc_now() + timedelta(hours=24)), summary, now, now))
            conn.execute("UPDATE call_sessions SET summary=?,task_id=?,state='reviewed',revision=revision+1 WHERE id=?",
                         (summary, task_id, call_id))
            conn.execute("UPDATE communications SET body=?,updated_at=? WHERE id=?",
                         (summary, now, row["communication_id"]))
            record_activity(conn, lead_id, current_user()["id"], "call_reviewed",
                            "Simulated call reviewed" + (" · Task created" if task_id else ""))
            return jsonify(serialize(session(conn, lead_id, call_id)))
