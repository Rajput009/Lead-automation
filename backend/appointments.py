"""Agent calendars use UTC half-open intervals and serialized writes."""
from datetime import datetime, timedelta

from flask import jsonify, request

from .app import (ApiError, clean_text, get_visible_lead, iso_datetime, make_id,
                  parse_integer, parse_json_object, parse_timestamp, record_activity)
from .auth_routes import current_user, require_auth
from .db import get_db
from .messaging import transaction


def slot(data):
    start = parse_timestamp(data.get("startsAt"), "Start")
    minutes = parse_integer(data.get("minutes", 60), "Duration", minimum=15, maximum=480)
    if start <= iso_datetime():
        raise ApiError("Choose a future time.")
    try:
        end = iso_datetime(datetime.fromisoformat(start) + timedelta(minutes=minutes))
    except OverflowError:
        raise ApiError("Choose a valid end time.") from None
    return start, end


def conflict(conn, agent, start, end, exclude=""):
    busy = conn.execute("""SELECT 1 FROM appointments a JOIN leads l ON l.id=a.lead_id
        WHERE l.agent_id=? AND a.status='Scheduled' AND a.id<>? AND a.starts_at<? AND a.ends_at>?
        UNION ALL SELECT 1 FROM agent_blocks WHERE agent_id=? AND starts_at<? AND ends_at>?
        UNION ALL SELECT 1 FROM followups WHERE agent_id=? AND status='Pending'
            AND type IN ('Meeting','Site Visit') AND due_at>=? AND due_at<?""",
        (agent, exclude, end, start, agent, end, start, agent, start, end)).fetchone()
    return bool(busy)


def property_conflict(conn, property_id, start, end, exclude=""):
    if not property_id:
        return False
    busy = conn.execute(
        """SELECT 1 FROM appointments
           WHERE property_id=? AND status='Scheduled' AND id<>? AND starts_at<? AND ends_at>?""",
        (property_id, exclude, end, start),
    ).fetchone()
    return bool(busy)


def check_followup(conn, agent, kind, due):
    if kind not in ("Meeting", "Site Visit"):
        return
    busy = conn.execute("""SELECT 1 FROM appointments a JOIN leads l ON l.id=a.lead_id
        WHERE l.agent_id=? AND a.status='Scheduled' AND a.starts_at<=? AND a.ends_at>?
        UNION ALL SELECT 1 FROM agent_blocks WHERE agent_id=? AND starts_at<=? AND ends_at>?""",
        (agent, due, due, agent, due, due)).fetchone()
    if busy:
        raise ApiError("The agent is busy at this time.", 409)


def check_transfer(conn, lead_id, agent):
    for visit in conn.execute("SELECT * FROM appointments WHERE lead_id=? AND status='Scheduled'", (lead_id,)):
        if conflict(conn, agent, visit["starts_at"], visit["ends_at"], visit["id"]):
            raise ApiError("The new agent has a conflicting appointment.", 409)
    for followup in conn.execute("SELECT * FROM followups WHERE lead_id=? AND status='Pending'", (lead_id,)):
        check_followup(conn, agent, followup["type"], followup["due_at"])


def calendar(conn, lead):
    visits = conn.execute("""SELECT a.*,p.title FROM appointments a LEFT JOIN properties p
        ON p.id=a.property_id WHERE a.lead_id=? ORDER BY starts_at DESC""", (lead["id"],))
    return [dict(id=r["id"], startsAt=r["starts_at"], endsAt=r["ends_at"], status=r["status"],
                 revision=r["revision"], outcome=r["outcome"], propertyId=r["property_id"],
                 title=r["title"], timezone=r["timezone"], source=r["source"],
                 calendarStatus=r["calendar_status"], noShowAt=r["no_show_at"]) for r in visits]


def register_appointments(app):
    @app.get("/api/leads/<lead_id>/appointments")
    @require_auth
    def appointments(lead_id):
        conn = get_db()
        return jsonify(calendar(conn, get_visible_lead(conn, lead_id)))

    @app.get("/api/leads/<lead_id>/availability")
    @require_auth
    def availability(lead_id):
        conn = get_db()
        lead = get_visible_lead(conn, lead_id)
        start, end = slot(request.args)
        exclude = request.args.get("exclude", "")
        if exclude and not conn.execute("SELECT 1 FROM appointments WHERE id=? AND lead_id=?",
                                        (exclude, lead_id)).fetchone():
            raise ApiError("Appointment not found.", 404)
        prop = clean_text(request.args.get("propertyId"), "Property") or None
        busy = conflict(conn, lead["agent_id"], start, end, exclude) or property_conflict(conn, prop, start, end, exclude)
        return jsonify(available=not busy)

    @app.post("/api/leads/<lead_id>/appointments")
    @app.patch("/api/leads/<lead_id>/appointments/<visit_id>")
    @require_auth
    def save_visit(lead_id, visit_id=None):
        data = parse_json_object()
        with transaction() as conn:
            lead = get_visible_lead(conn, lead_id)
            now = iso_datetime()
            visit = None
            if visit_id:
                visit = conn.execute("SELECT * FROM appointments WHERE id=? AND lead_id=?",
                                     (visit_id, lead_id)).fetchone()
                if not visit:
                    raise ApiError("Appointment not found.", 404)
                if visit["status"] != "Scheduled" or visit["revision"] != data.get("revision"):
                    raise ApiError("This appointment changed. Refresh the calendar.", 409)
            status = data.get("status", "Scheduled")
            if status in ("Cancelled", "Completed") and visit:
                outcome = clean_text(data.get("outcome"), "Outcome", required=status == "Completed", max_length=500)
                conn.execute("UPDATE appointments SET status=?,outcome=?,revision=revision+1 WHERE id=?",
                             (status, outcome, visit_id))
                if status == "Cancelled":
                    from .scheduling import cancel_appointment_side_effects
                    cancel_appointment_side_effects(conn, visit, lead, reason=outcome or "manual_cancel")
            elif status == "Scheduled":
                if lead["do_not_contact"] or conn.execute(
                        "SELECT 1 FROM pipeline_stages WHERE name=? AND (is_won OR is_lost)", (lead["status"],)).fetchone():
                    raise ApiError("This lead is closed or marked Do Not Contact.", 403)
                start, end = slot(data)
                prop = visit["property_id"] if visit else clean_text(data.get("propertyId"), "Property") or None
                if prop and not conn.execute("SELECT 1 FROM properties WHERE id=? AND status='Available'", (prop,)).fetchone():
                    raise ApiError("This property is no longer available.", 409)
                if conflict(conn, lead["agent_id"], start, end, visit_id or ""):
                    raise ApiError("The agent is busy. Choose another time.", 409)
                if property_conflict(conn, prop, start, end, visit_id or ""):
                    raise ApiError("This property is already booked at this time.", 409)
                if visit:
                    conn.execute("UPDATE appointments SET starts_at=?,ends_at=?,revision=revision+1 WHERE id=?",
                                 (start, end, visit_id))
                    from .scheduling import reschedule_appointment_side_effects
                    reschedule_appointment_side_effects(conn, visit, lead, start, end)
                else:
                    conn.execute("""INSERT INTO appointments(id,lead_id,property_id,starts_at,ends_at,status,created_at)
                        VALUES (?,?,?,?,?,'Scheduled',?)""", (make_id("visit"), lead_id, prop, start, end, now))
            else:
                raise ApiError("Invalid appointment status.")
            label = "Rescheduled" if visit and status == "Scheduled" else status
            record_activity(conn, lead_id, current_user()["id"], "appointment", label + " site visit")
            return jsonify(calendar(conn, lead)), 200 if visit else 201

    @app.get("/api/agent-blocks")
    @app.post("/api/agent-blocks")
    @app.delete("/api/agent-blocks/<block_id>")
    @require_auth
    def blocks(block_id=None):
        agent = current_user()["id"]
        with transaction() as conn:
            if request.method == "POST":
                start, end = slot(parse_json_object())
                if conflict(conn, agent, start, end):
                    raise ApiError("This time is already occupied.", 409)
                conn.execute("INSERT INTO agent_blocks VALUES (?,?,?,?)", (make_id("block"), agent, start, end))
            if block_id:
                conn.execute("DELETE FROM agent_blocks WHERE id=? AND agent_id=?", (block_id, agent))
            rows = conn.execute("SELECT * FROM agent_blocks WHERE agent_id=? AND ends_at>? ORDER BY starts_at",
                                (agent, iso_datetime()))
            return jsonify([dict(id=r["id"], startsAt=r["starts_at"], endsAt=r["ends_at"]) for r in rows])
