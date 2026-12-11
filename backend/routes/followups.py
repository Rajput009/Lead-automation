"""Follow-up scheduling, completion, and the lead activity timeline."""
from __future__ import annotations

import sqlite3
from typing import Any

from flask import Flask, current_app, jsonify, request

from ..scoring import ModelUnavailableError
from ..support.constants import FOLLOWUP_RESPONSE_TO_LEAD_OUTCOME, FOLLOWUP_RESPONSES, FOLLOWUP_TYPES
from ..support.core import (
    ApiError,
    active_agent,
    clean_text,
    current_user,
    enum_value,
    get_db,
    get_visible_lead,
    iso_datetime,
    list_response,
    local_today,
    make_id,
    parse_integer,
    parse_json_object,
    parse_pagination,
    parse_timestamp,
    record_activity,
    require_auth,
    save_prediction,
    serialize_activity,
    serialize_followup,
)

def register_followup_routes(app: Flask) -> None:
    @app.get("/api/followups")
    @require_auth
    def get_followups():
        conn = get_db()
        clauses: list[str] = []
        args: list[Any] = []
        user = current_user()
        if user["role"] != "admin":
            clauses.append("f.agent_id=?")
            args.append(user["id"])
            clauses.append("EXISTS (SELECT 1 FROM leads owned WHERE owned.id=f.lead_id AND owned.agent_id=?)")
            args.append(user["id"])
        elif request.args.get("agentId"):
            clauses.append("f.agent_id=?")
            args.append(request.args["agentId"])
        lead_id = request.args.get("leadId", "").strip()
        if lead_id:
            clauses.append("f.lead_id=?")
            args.append(lead_id)
        status = request.args.get("status", "").strip()
        today = local_today().isoformat()
        if status == "Completed":
            clauses.append("f.status='Completed'")
        elif status == "Overdue":
            clauses.extend(["f.status='Pending'", "date(f.due_at,'+5 hours')<?"])
            args.append(today)
        elif status == "Pending":
            clauses.append("f.status='Pending'")
        elif status:
            raise ApiError("status must be Pending, Overdue or Completed.")
        bucket = request.args.get("bucket", "").strip().lower()
        if bucket == "overdue":
            clauses.extend(["f.status='Pending'", "date(f.due_at,'+5 hours')<?"])
            args.append(today)
        elif bucket == "today":
            clauses.extend(["f.status='Pending'", "date(f.due_at,'+5 hours')=?"])
            args.append(today)
        elif bucket == "upcoming":
            clauses.extend(["f.status='Pending'", "date(f.due_at,'+5 hours')>?"])
            args.append(today)
        elif bucket == "completed":
            clauses.append("f.status='Completed'")
        elif bucket and bucket not in {"all"}:
            raise ApiError("bucket must be overdue, today, upcoming, completed or all.")
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        # 'Pending' sorts above 'Completed' lexicographically, so ordering by the
        # bare column keeps the pending-first promise while staying sargable:
        # SQLite can walk idx_followups_status_due and stop at the page limit
        # instead of sorting every follow-up in the table.
        select_sql = f"SELECT f.* FROM followups f{where} ORDER BY f.status DESC,f.due_at,f.id"
        return list_response(
            conn,
            select_sql,
            f"SELECT COUNT(*) FROM followups f{where}",
            args,
            serialize_followup,
            parse_pagination(default_page_size=50),
            max_rows=int(current_app.config["MAX_UNBOUNDED_ROWS"]),
        )

    @app.post("/api/followups")
    @require_auth
    def create_followup():
        data = parse_json_object()
        lead_id = clean_text(data.get("leadId"), "Lead", required=True, max_length=100)
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            # Re-check current ownership under the write lock before creating a child record.
            lead = get_visible_lead(conn, lead_id)
            touch_type = enum_value(data.get("type", "Call"), "Touchpoint type", FOLLOWUP_TYPES)
            due_at = parse_timestamp(data.get("dueAt"), "Due date")
            note = clean_text(data.get("notes"), "Notes", max_length=2000)
            if current_user()["role"] == "admin":
                agent_id = clean_text(data.get("agentId") or lead["agent_id"], "Assigned agent", max_length=100)
                active_agent(conn, agent_id)
                if agent_id != lead["agent_id"]:
                    raise ApiError("Follow-ups must be assigned to the lead's current owner.", 409)
            else:
                agent_id = current_user()["id"]
            followup_id = make_id("fu")
            now = iso_datetime()
            conn.execute(
                """INSERT INTO followups (id,lead_id,agent_id,type,due_at,status,completed_at,outcome,notes,created_at)
                   VALUES (?,?,?,?,?,'Pending',NULL,'',?,?)""",
                (followup_id, lead_id, agent_id, touch_type, due_at, note, now),
            )
            record_activity(conn, lead_id, agent_id, "followup_scheduled", f"Scheduled a {touch_type} follow-up with {lead['name']}", at=now)
            row = conn.execute("SELECT * FROM followups WHERE id=?", (followup_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The follow-up could not be saved because it conflicts with existing data.", 409) from None
        return jsonify(serialize_followup(row)), 201

    @app.patch("/api/followups/<followup_id>")
    @require_auth
    def update_followup(followup_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM followups WHERE id=?", (followup_id,)).fetchone()
            if row is None or (current_user()["role"] != "admin" and row["agent_id"] != current_user()["id"]):
                raise ApiError("Follow-up not found.", 404)
            get_visible_lead(conn, row["lead_id"])
            if row["status"] == "Completed":
                raise ApiError("A completed follow-up cannot be rescheduled.", 409)
            data = parse_json_object()
            requested_lead_id = clean_text(
                data.get("leadId", row["lead_id"]), "Lead", required=True, max_length=100
            )
            destination_lead = get_visible_lead(conn, requested_lead_id)
            touch_type = enum_value(data.get("type", row["type"]), "Touchpoint type", FOLLOWUP_TYPES)
            due_at = parse_timestamp(data["dueAt"], "Due date") if "dueAt" in data else row["due_at"]
            notes = clean_text(data.get("notes", row["notes"]), "Notes", max_length=2000)
            now = iso_datetime()
            conn.execute(
                "UPDATE followups SET lead_id=?,agent_id=?,type=?,due_at=?,notes=? WHERE id=?",
                (requested_lead_id, destination_lead["agent_id"], touch_type, due_at, notes, followup_id),
            )
            lead = conn.execute("SELECT name FROM leads WHERE id=?", (requested_lead_id,)).fetchone()
            record_activity(
                conn,
                requested_lead_id,
                current_user()["id"],
                "followup_scheduled",
                f"Updated the {touch_type} follow-up reminder for {lead['name'] if lead else 'lead'}",
                at=now,
            )
            saved = conn.execute("SELECT * FROM followups WHERE id=?", (followup_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The follow-up update conflicts with existing data.", 409) from None
        return jsonify(serialize_followup(saved))

    @app.patch("/api/followups/<followup_id>/complete")
    @require_auth
    def complete_followup(followup_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM followups WHERE id=?", (followup_id,)).fetchone()
            if row is None or (current_user()["role"] != "admin" and row["agent_id"] != current_user()["id"]):
                raise ApiError("Follow-up not found.", 404)
            get_visible_lead(conn, row["lead_id"])
            if row["status"] == "Completed":
                conn.commit()
                return jsonify(serialize_followup(row))
            data = parse_json_object()
            outcome = clean_text(data.get("outcome") or "Completed", "Outcome", required=True, max_length=500)
            notes = clean_text(data.get("notes", row["notes"]), "Notes", max_length=2000)
            customer_response = enum_value(data.get("customerResponse", ""), "Customer response", FOLLOWUP_RESPONSES, default="")
            now = iso_datetime()
            conn.execute(
                "UPDATE followups SET status='Completed',completed_at=?,outcome=?,notes=?,customer_response=? WHERE id=?",
                (now, outcome, notes, customer_response, followup_id),
            )
            if customer_response:
                lead_outcome = FOLLOWUP_RESPONSE_TO_LEAD_OUTCOME[customer_response]
                conn.execute(
                    "UPDATE leads SET last_contact_at=?,updated_at=?,followups_done=followups_done+1,outcome=? WHERE id=?",
                    (now, now, lead_outcome, row["lead_id"]),
                )
            else:
                conn.execute("UPDATE leads SET last_contact_at=?,updated_at=?,followups_done=followups_done+1 WHERE id=?", (now, now, row["lead_id"]))
            saved_lead = save_prediction(conn, row["lead_id"])
            record_activity(conn, row["lead_id"], current_user()["id"], "followup_completed", f"Completed a {row['type']} follow-up with {saved_lead['name']}: {outcome}", at=now)
            saved = conn.execute("SELECT * FROM followups WHERE id=?", (followup_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except ModelUnavailableError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The follow-up could not be completed because it conflicts with existing data.", 409) from None
        return jsonify(serialize_followup(saved))

    @app.get("/api/activities")
    @require_auth
    def get_activities():
        conn = get_db()
        clauses: list[str] = []
        args: list[Any] = []
        user = current_user()
        if user["role"] != "admin":
            clauses.append("(lead_id IN (SELECT id FROM leads WHERE agent_id=?) OR (lead_id IS NULL AND agent_id=?))")
            args.extend([user["id"], user["id"]])
        elif request.args.get("agentId"):
            clauses.append("agent_id=?")
            args.append(request.args["agentId"])
        lead_id = request.args.get("leadId", "").strip()
        if lead_id:
            clauses.append("lead_id=?")
            args.append(lead_id)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        select_sql = f"SELECT * FROM activities{where} ORDER BY at DESC,id"
        if "page" in request.args or "pageSize" in request.args:
            default_page_size = 100
            if "pageSize" not in request.args:
                default_page_size = parse_integer(request.args.get("limit", 100), "limit", minimum=1, maximum=1000, default=100)
            pagination = parse_pagination(default_page_size=default_page_size)
            return list_response(
                conn,
                select_sql,
                f"SELECT COUNT(*) FROM activities{where}",
                args,
                serialize_activity,
                pagination,
            )
        limit = parse_integer(request.args.get("limit", 100), "limit", minimum=1, maximum=1000, default=100)
        rows = conn.execute(f"{select_sql} LIMIT ?", [*args, limit]).fetchall()
        return jsonify([serialize_activity(row) for row in rows])
