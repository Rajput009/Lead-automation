"""Keep confirmed customer preferences separate from inferred message content."""
from flask import jsonify

from .app import ApiError, clean_text, get_visible_lead, iso_datetime, make_id, parse_json_object, record_activity
from .auth_routes import current_user, require_auth
from .db import get_db
from .messaging import transaction

FIELDS = ("Budget", "Location", "Property", "Language", "Contact time", "Timeline",
          "Motivation", "Objection", "Commitment")


def facts(conn, lead_id):
    rows = conn.execute("""SELECT f.*, c.channel, c.occurred_at, u.name FROM customer_facts f
                           LEFT JOIN communications c ON c.id=f.source_id
                           LEFT JOIN users u ON u.id=f.agent_id
                           WHERE f.lead_id=? ORDER BY f.rowid DESC""", (lead_id,))
    return [dict(id=r["id"], field=r["field"], value=r["value"], source=r["source_id"],
                 channel=r["channel"], at=r["confirmed_at"], agent=r["name"],
                 active=r["superseded_at"] is None) for r in rows]


def register_memory(app):
    @app.get("/api/leads/<lead_id>/facts")
    @require_auth
    def get_facts(lead_id):
        conn = get_db()
        get_visible_lead(conn, lead_id)
        return jsonify(facts(conn, lead_id))

    @app.post("/api/leads/<lead_id>/facts")
    @require_auth
    def confirm_fact(lead_id):
        data = parse_json_object()
        field = data.get("field")
        if field not in FIELDS:
            raise ApiError("Choose a customer detail.")
        value = clean_text(data.get("value"), "Value", max_length=500)
        source = clean_text(data.get("source"), "Source", max_length=100) or None
        with transaction() as conn:
            get_visible_lead(conn, lead_id)
            current = conn.execute("""SELECT id FROM customer_facts WHERE lead_id=? AND field=?
                                      AND superseded_at IS NULL""", (lead_id, field)).fetchone()
            if data.get("previous") != (current["id"] if current else None):
                raise ApiError("A colleague updated this detail. Refresh before saving.", 409)
            revision = None
            if source:
                row = conn.execute("""SELECT r.revision FROM message_reviews r JOIN communications c
                                      ON c.id=r.message_id WHERE c.id=? AND c.lead_id=? AND c.direction='Inbound'""",
                                   (source, lead_id)).fetchone()
                if not row or row["revision"] != data.get("revision"):
                    raise ApiError("The source message changed. Refresh the lead.", 409)
                revision = row["revision"]
            now = iso_datetime()
            actor = current_user()["id"]
            if current:
                conn.execute("UPDATE customer_facts SET superseded_at=? WHERE id=?", (now, current["id"]))
            if value:
                conn.execute("""INSERT INTO customer_facts
                    (id,lead_id,field,value,source_id,source_revision,agent_id,confirmed_at)
                    VALUES (?,?,?,?,?,?,?,?)""", (make_id("fact"), lead_id, field, value, source, revision, actor, now))
            record_activity(conn, lead_id, actor, "customer_fact", f"{field} " + ("confirmed" if value else "retired"))
            return jsonify(facts(conn, lead_id))
