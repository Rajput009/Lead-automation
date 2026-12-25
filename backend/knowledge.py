"""Approved, source-attributed property excerpts for current inventory."""
from flask import jsonify, request

from .app import ApiError, clean_text, iso_datetime, make_id, record_activity, parse_json_object
from .auth_routes import current_user, require_admin, require_auth
from .db import get_db
from .messaging import transaction


def excerpts(conn, property_id, query=""):
    rows = conn.execute("""SELECT e.*,u.name FROM property_excerpts e LEFT JOIN users u ON u.id=e.approved_by
                           WHERE e.property_id=? ORDER BY e.approved_at DESC,e.id""", (property_id,))
    terms = query.casefold().split()
    return [dict(id=r["id"], source=r["source"], text=r["excerpt"], approvedAt=r["approved_at"],
                 approvedBy=r["name"]) for r in rows
            if all(t in (r["source"] + " " + r["excerpt"]).casefold() for t in terms)]


def register_knowledge(app):
    @app.get("/api/properties/<property_id>/excerpts")
    @require_auth
    def read_excerpts(property_id):
        conn = get_db()
        prop = conn.execute("SELECT status FROM properties WHERE id=?", (property_id,)).fetchone()
        if not prop or (prop["status"] != "Available" and current_user()["role"] != "admin"):
            raise ApiError("Property unavailable.", 404)
        return jsonify(excerpts(conn, property_id, request.args.get("q", "")))

    @app.post("/api/properties/<property_id>/excerpts")
    @app.delete("/api/properties/<property_id>/excerpts/<excerpt_id>")
    @require_auth
    def approve_excerpt(property_id, excerpt_id=None):
        require_admin()
        with transaction() as conn:
            actor = current_user()["id"]
            if excerpt_id:
                removed = conn.execute("DELETE FROM property_excerpts WHERE id=? AND property_id=?",
                                       (excerpt_id, property_id))
                if not removed.rowcount:
                    raise ApiError("Excerpt not found.", 404)
                action = "withdrawn"
            else:
                data = parse_json_object()
                source = clean_text(data.get("source"), "Document and page", required=True, max_length=250)
                text = clean_text(data.get("text"), "Excerpt", required=True, max_length=2000)
                if not conn.execute("SELECT 1 FROM properties WHERE id=?", (property_id,)).fetchone():
                    raise ApiError("Property not found.", 404)
                conn.execute("INSERT INTO property_excerpts VALUES (?,?,?,?,?,?)",
                             (make_id("excerpt"), property_id, source, text, actor, iso_datetime()))
                action = "approved"
            record_activity(conn, None, actor, "property_knowledge", f"Excerpt {action} for {property_id}")
            return jsonify(excerpts(conn, property_id))
