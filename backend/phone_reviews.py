"""Create one editable review per completed phone call. No automatic outreach."""
from flask import jsonify

from .app import (ApiError, clean_text, get_visible_lead, iso_datetime, make_id,
                  parse_json_object, parse_timestamp, record_activity)
from .auth_routes import current_user, require_auth
from .calling import gate
from .channels.base import destination
from .db import get_db
from .messaging import transaction

MISSED = {"Lead busy", "Lead no-answer", "Lead failed", "Lead canceled", "No confirmation",
          "Transfer unavailable", "AI connection failed", "Call ended"}
KINDS = ("Call", "Site Visit", "General", "Escalation")


def recap(cid, token, data):
    """Accept structured notes only from the active session's capability."""
    summary = clean_text(data.get("summary"), "Summary", required=True, max_length=1500)
    title = clean_text(data.get("title"), "Next step", max_length=200)
    kind = data.get("kind", "General")
    if kind not in KINDS:
        raise ApiError("Invalid task type.")
    with transaction() as conn:
        row = conn.execute("""SELECT v.id FROM voice_calls v JOIN phone_ai a ON v.id=a.call_id
            WHERE v.id=? AND a.capability=? AND v.state='AI session' AND v.finished_at IS NULL""",
            (cid, token)).fetchone()
        if not row:
            raise ApiError("Inactive voice session.", 409)
        conn.execute("""INSERT INTO phone_reviews(call_id,summary,title,kind,source) VALUES (?,?,?,?,'AI')
            ON CONFLICT(call_id) DO UPDATE SET summary=excluded.summary,title=excluded.title,
            kind=excluded.kind,revision=revision+1 WHERE reviewed_at IS NULL""", (cid, summary, title, kind))


def prepare(conn, row, outcome, technical):
    cid = row["id"]
    old = conn.execute("SELECT * FROM phone_reviews WHERE call_id=?", (cid,)).fetchone()
    if old and old["reviewed_at"]:
        conn.execute("UPDATE communications SET body=? WHERE id=?", (old["summary"], row["communication_id"]))
        return
    if outcome == "Opted out":
        conn.execute("DELETE FROM phone_reviews WHERE call_id=?", (cid,))
        return
    if old and old["source"] == "AI":
        if outcome == "Transfer unavailable":
            conn.execute("""UPDATE phone_reviews SET title='Review failed handoff and arrange a callback',
                         kind='Call',revision=revision+1 WHERE call_id=?""", (cid,))
        return
    missed = outcome in MISSED
    title = ""
    if missed:
        title = "Check callback permission and retry the missed call"
        if outcome == "Transfer unavailable":
            title = "Review failed handoff and arrange a callback"
    elif outcome not in ("Connected", "Ended", "Transferred"):
        return
    summary = technical + ". No conversation notes were received."
    conn.execute("""INSERT INTO phone_reviews(call_id,summary,title,kind,source) VALUES (?,?,?,?,'Carrier')
        ON CONFLICT(call_id) DO UPDATE SET summary=excluded.summary,title=excluded.title,
        kind=excluded.kind,revision=revision+1""", (cid, summary, title, "Call" if missed else "General"))


QUERY = """SELECT r.*,v.lead_id,v.lead_phone,v.communication_id,v.state,v.finished_at,v.duration,
                  l.name,a.provider FROM phone_reviews r JOIN voice_calls v ON v.id=r.call_id
           JOIN leads l ON l.id=v.lead_id LEFT JOIN phone_ai a ON a.call_id=v.id
           WHERE v.finished_at IS NOT NULL"""


def register(app):
    @app.get("/api/phone-reviews")
    @require_auth
    def inbox():
        user = current_user()
        rows = get_db().execute(QUERY + """ AND r.reviewed_at IS NULL AND (?='admin' OR l.agent_id=?)
            ORDER BY v.finished_at""", (user["role"], user["id"]))
        return jsonify([dict(id=r["call_id"], leadId=r["lead_id"], name=r["name"], status=r["state"],
                             missed=r["state"] in MISSED, finishedAt=r["finished_at"]) for r in rows])

    @app.get("/api/leads/<lead_id>/phone-reviews")
    @require_auth
    def history(lead_id):
        conn = get_db()
        get_visible_lead(conn, lead_id)
        rows = conn.execute(QUERY + " AND v.lead_id=? ORDER BY v.finished_at DESC", (lead_id,))
        return jsonify([dict(id=r["call_id"], summary=r["summary"], title=r["title"], kind=r["kind"],
                             source=r["source"], status=r["state"], revision=r["revision"],
                             missed=r["state"] in MISSED, finishedAt=r["finished_at"], duration=r["duration"],
                             reviewedAt=r["reviewed_at"], taskId=r["task_id"], provider=r["provider"])
                        for r in rows])

    @app.post("/api/leads/<lead_id>/phone-reviews/<cid>")
    @require_auth
    def approve(lead_id, cid):
        data = parse_json_object()
        summary = clean_text(data.get("summary"), "Summary", required=True, max_length=1500)
        with transaction() as conn:
            lead = get_visible_lead(conn, lead_id)
            row = conn.execute(QUERY + " AND v.lead_id=? AND v.id=?", (lead_id, cid)).fetchone()
            if not row or row["reviewed_at"] or data.get("revision") != row["revision"]:
                raise ApiError("Review changed. Refresh before continuing.", 409)
            now, actor = iso_datetime(), current_user()["id"]
            task_id, kind, title = None, row["kind"], ""
            if data.get("createTask") is True:
                gate(conn, lead)
                if destination("Call", lead["phone"]) != row["lead_phone"]:
                    raise ApiError("The phone number has changed.", 409)
                kind = data.get("kind")
                if kind not in KINDS:
                    raise ApiError("Invalid task type.")
                title = clean_text(data.get("title"), "Task", required=True, max_length=200)
                due = parse_timestamp(data.get("dueAt"), "Due date")
                if due <= now:
                    raise ApiError("Choose a future due date.")
                task_id = make_id("task")
                conn.execute("""INSERT INTO tasks(id,lead_id,agent_id,title,type,priority,due_at,notes,created_at,updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?)""", (task_id, lead_id, lead["agent_id"], title, kind,
                    "High" if row["state"] in MISSED else lead["priority"], due, summary, now, now))
            conn.execute("""UPDATE phone_reviews SET summary=?,title=?,kind=?,reviewed_at=?,reviewed_by=?,
                         task_id=?,revision=revision+1 WHERE call_id=?""", (summary,title,kind,now,actor,task_id,cid))
            conn.execute("UPDATE communications SET body=?,updated_at=? WHERE id=?",
                         (summary, now, row["communication_id"]))
            record_activity(conn, lead_id, actor, "call_reviewed", "Phone call reviewed" +
                            (" · Task created: " + title if task_id else ""))
            return jsonify(taskId=task_id)
