"""Pipeline, tasks, communications, consents, tags, campaigns, automation, and SLA.

Business-rule invariants preserved from the original module:
- Contact clocks (first/recentContactedAt) move only on real C/U/D of
  non-Draft communications — Drafts never move clocks (edits re-sync).
- Tasks stamp completedAt when created Completed; dueAt is required.
- Pipeline stage rename migrates existing leads atomically; stage delete is
  refused while leads remain in it.
- Tag DELETE is admin-only; GET/POST require authentication.
- SLA policies compute due dates from the OLDEST active task per priority.
"""
from __future__ import annotations

import json
import re
import sqlite3

from typing import Any

from flask import jsonify, request

from .app import (
    ApiError,
    CAMPAIGN_STATUSES,
    COMMUNICATION_CHANNELS,
    COMMUNICATION_DIRECTIONS,
    COMMUNICATION_STATUSES,
    CONSENT_CHANNELS,
    CONSENT_STATUSES,
    SOURCES,
    TASK_PRIORITIES,
    TASK_STATUSES,
    TASK_TYPES,
    clean_text,
    enum_value,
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
    serialize_automation_rule,
    serialize_automation_run,
    serialize_campaign,
    serialize_communication,
    serialize_consent,
    serialize_pipeline_stage,
    serialize_sla_policy,
    serialize_tag,
    serialize_task,
)
from .auth_routes import current_user, require_admin, require_auth

from .db import get_db


def sync_lead_contact_clocks(conn: sqlite3.Connection, lead_id: str) -> None:
    """Recompute a lead's last-inbound / last-outbound / last-contact clocks
    from history.

    Qualifying outbound = communications that represent an actual contact
    attempt (Logged/Sent/Delivered/Read — Draft and Failed never move the
    clock) plus Completed follow-ups, so a quick-log stamp survives later
    edits. Rebuilding from history means draft saves, record edits, status
    reverts and deletions can never corrupt the SLA first-response clock.
    Timestamps are canonical UTC ISO strings, so string comparison orders them.
    """

    def _latest(*values: str | None) -> str | None:
        best: str | None = None
        for value in values:
            if value and (best is None or value > best):
                best = value
        return best

    outbound = conn.execute(
        """SELECT MAX(occurred_at) FROM communications
           WHERE lead_id=? AND direction='Outbound'
             AND status IN ('Logged','Sent','Delivered','Read') AND provider<>'simulation'""",
        (lead_id,),
    ).fetchone()[0]
    followups = conn.execute(
        "SELECT MAX(completed_at) FROM followups WHERE lead_id=? AND status='Completed'",
        (lead_id,),
    ).fetchone()[0]
    inbound = conn.execute(
        "SELECT MAX(occurred_at) FROM communications WHERE lead_id=? AND direction='Inbound'",
        (lead_id,),
    ).fetchone()[0]
    last_outbound = _latest(outbound, followups)
    last_contact = _latest(last_outbound, inbound)
    conn.execute(
        "UPDATE leads SET last_outbound_at=?, last_inbound_at=?, last_contact_at=?, updated_at=? WHERE id=?",
        (last_outbound, inbound, last_contact, iso_datetime(), lead_id),
    )


def save_consent(conn, lead, channel, status, source, notes, actor_id, now):
    """Apply manual and inbound consent changes in the caller's transaction."""
    lead_id = lead["id"]
    consent_id = make_id("consent")
    conn.execute(
        """INSERT INTO contact_consents (id,lead_id,channel,status,source,recorded_by,recorded_at,notes)
           VALUES (?,?,?,?,?,?,?,?)""",
        (consent_id, lead_id, channel, status, source, actor_id, now, notes),
    )
    # Opt-out or refusal flips the lead-level DNC flag; a fresh grant clears it.
    if status in {"OptedOut", "Denied"} and not lead["do_not_contact"]:
        conn.execute("UPDATE leads SET do_not_contact=1,updated_at=? WHERE id=?", (now, lead_id))
        record_activity(conn, lead_id, actor_id, "consent_changed", f"{channel} consent: {status} — do-not-contact enabled", at=now)
    elif status == "Granted" and lead["do_not_contact"]:
        conn.execute("UPDATE leads SET do_not_contact=0,updated_at=? WHERE id=?", (now, lead_id))
        record_activity(conn, lead_id, actor_id, "consent_changed", f"{channel} consent: {status} — do-not-contact cleared", at=now)
    else:
        record_activity(conn, lead_id, actor_id, "consent_changed", f"{channel} consent recorded: {status}", at=now)
    if status in {"Denied", "OptedOut"}:
        from .auto_messaging import cancel_pending_for_lead
        cancel_pending_for_lead(conn, lead_id, reason=f"Consent {status} on {channel}")
        from .nurturing import exit_for_lead
        exit_for_lead(conn, lead_id, status="Cancelled", reason=f"Opt-out / {status} on {channel}", at=now)
        from .automation import run
        run(conn, "opt_out", lead_id)
    row = conn.execute("SELECT * FROM contact_consents WHERE id=?", (consent_id,)).fetchone()
    return row


def require_consent(conn, lead_id, channel):
    consent = conn.execute(
        """SELECT status FROM contact_consents WHERE lead_id=? AND channel=?
           ORDER BY recorded_at DESC,rowid DESC LIMIT 1""", (lead_id, channel)
    ).fetchone()
    if not consent or consent["status"] != "Granted":
        raise ApiError(f"Recorded consent for {channel} is required before sending.", 403)


def register_crm_routes(app) -> None:
    """Register pipeline/task/communication/consent/tag/campaign/automation/SLA endpoints."""
    def _stage_payload(data: dict[str, Any], *, existing: sqlite3.Row | None = None) -> dict[str, Any]:
        name = clean_text(data.get("name") if "name" in data else (existing["name"] if existing else None), "Stage name", required=True, max_length=60)
        position_raw = data.get("position") if "position" in data else (existing["position"] if existing else None)
        position = parse_integer(position_raw, "Position", minimum=1, maximum=200, default=1)
        color = clean_text(data.get("color") if "color" in data else (existing["color"] if existing else ""), "Color", max_length=20)
        if color and not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ApiError("Color must be a hex value like #4d8de8.")
        is_won = 1 if bool(data.get("isWon", existing["is_won"] if existing else 0)) else 0
        is_lost = 1 if bool(data.get("isLost", existing["is_lost"] if existing else 0)) else 0
        if is_won and is_lost:
            raise ApiError("A stage cannot be both Won and Lost.")
        is_active = 1 if bool(data.get("isActive", existing["is_active"] if existing else 1)) else 0
        return {"name": name, "position": position, "color": color, "is_won": is_won, "is_lost": is_lost, "is_active": is_active}

    def _task_values(data: dict[str, Any], *, existing: sqlite3.Row | None = None) -> dict[str, Any]:
        merged: dict[str, Any] = dict(existing) if existing else {}
        merged.update(data)
        title = clean_text(merged.get("title"), "Title", required=True, max_length=200)
        task_type = enum_value(merged.get("type", "General"), "Task type", TASK_TYPES, default="General")
        priority = enum_value(merged.get("priority", "Normal"), "Priority", TASK_PRIORITIES, default="Normal")
        status = enum_value(merged.get("status", "Pending"), "Status", TASK_STATUSES, default="Pending")
        # Existing rows carry snake_case due_at; payloads use camelCase dueAt.
        # tasks.due_at is NOT NULL, so a due date is required on create; a partial
        # PATCH (no dueAt key) falls back to the stored row value. Explicit null or
        # an unparseable value is rejected by parse_timestamp.
        raw_due = merged.get("dueAt") if "dueAt" in merged else merged.get("due_at")
        due_at = parse_timestamp(raw_due, "Due date")
        notes = clean_text(merged.get("notes"), "Notes", max_length=2000)
        return {"title": title, "type": task_type, "priority": priority, "status": status, "due_at": due_at, "notes": notes}

    def _communication_values(data: dict[str, Any]) -> dict[str, Any]:
        channel = enum_value(data.get("channel"), "Channel", COMMUNICATION_CHANNELS)
        direction = enum_value(data.get("direction", "Outbound"), "Direction", COMMUNICATION_DIRECTIONS, default="Outbound")
        status = enum_value(data.get("status", "Logged"), "Status", COMMUNICATION_STATUSES, default="Logged")
        subject = clean_text(data.get("subject"), "Subject", max_length=200)
        body = clean_text(data.get("body"), "Message", max_length=4000)
        outcome = clean_text(data.get("outcome"), "Outcome", max_length=200)
        occurred_at = parse_timestamp(data.get("occurredAt"), "Occurred at") if data.get("occurredAt") else iso_datetime()
        if status == "Draft" and direction != "Outbound":
            raise ApiError("Only outbound communications can be drafts.")
        if status in {"Sent", "Delivered", "Read"} and direction != "Outbound":
            raise ApiError("Only outbound communications can be marked Sent, Delivered or Read.")
        if status == "Received" and direction != "Inbound":
            raise ApiError("Only inbound communications can be marked Received.")
        return {
            "channel": channel, "direction": direction, "status": status, "subject": subject,
            "body": body, "outcome": outcome, "occurred_at": occurred_at,
        }

    @app.get("/api/pipeline/stages")
    @require_auth
    def get_pipeline_stages():
        conn = get_db()
        include_inactive = request.args.get("includeInactive", "").lower() in {"1", "true", "yes"}
        sql = "SELECT * FROM pipeline_stages"
        if not include_inactive:
            sql += " WHERE is_active=1"
        sql += " ORDER BY position,name"
        return jsonify([serialize_pipeline_stage(row) for row in conn.execute(sql).fetchall()])

    @app.post("/api/pipeline/stages")
    @require_auth
    def create_pipeline_stage():
        require_admin()
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            values = _stage_payload(parse_json_object())
            now = iso_datetime()
            stage_id = make_id("stage")
            # Insert-into-list semantics keep positions unique: clamp to the end,
            # then shift every stage at/after the target position one slot up.
            total = conn.execute("SELECT COUNT(*) FROM pipeline_stages").fetchone()[0]
            position = min(values["position"], total + 1)
            conn.execute(
                "UPDATE pipeline_stages SET position=position+1, updated_at=? WHERE position>=?",
                (now, position),
            )
            conn.execute(
                """INSERT INTO pipeline_stages (id,name,position,color,is_won,is_lost,is_active,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (stage_id, values["name"], position, values["color"], values["is_won"], values["is_lost"], values["is_active"], now, now),
            )
            row = conn.execute("SELECT * FROM pipeline_stages WHERE id=?", (stage_id,)).fetchone()
            record_activity(conn, None, current_user()["id"], "pipeline_updated", f"Pipeline stage created: {values['name']}", at=now)
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("A stage with that name already exists.", 409) from None
        return jsonify(serialize_pipeline_stage(row)), 201

    @app.patch("/api/pipeline/stages/<stage_id>")
    @require_auth
    def update_pipeline_stage(stage_id: str):
        require_admin()
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute("SELECT * FROM pipeline_stages WHERE id=?", (stage_id,)).fetchone()
            if existing is None:
                raise ApiError("Stage not found.", 404)
            values = _stage_payload(parse_json_object(), existing=existing)
            if not values["is_active"] and existing["is_active"]:
                active_count = conn.execute(
                    "SELECT COUNT(*) FROM pipeline_stages WHERE is_active=1"
                ).fetchone()[0]
                if active_count <= 1:
                    raise ApiError("The pipeline must keep at least one active stage.", 409)
            if not values["is_active"]:
                in_use = conn.execute("SELECT COUNT(*) FROM leads WHERE status=?", (existing["name"],)).fetchone()[0]
                if in_use:
                    raise ApiError(f"Cannot deactivate '{existing['name']}': {in_use} lead(s) are in this stage.", 409)
            now = iso_datetime()
            old_name = existing["name"]
            # Moving a stage repositions its neighbours so positions stay unique:
            # everything strictly between the old and new slot shifts one step.
            total = conn.execute("SELECT COUNT(*) FROM pipeline_stages").fetchone()[0]
            new_position = min(values["position"], total)
            old_position = existing["position"]
            if new_position != old_position:
                if new_position < old_position:
                    conn.execute(
                        "UPDATE pipeline_stages SET position=position+1, updated_at=? WHERE id<>? AND position>=? AND position<?",
                        (now, stage_id, new_position, old_position),
                    )
                else:
                    conn.execute(
                        "UPDATE pipeline_stages SET position=position-1, updated_at=? WHERE id<>? AND position>? AND position<=?",
                        (now, stage_id, old_position, new_position),
                    )
            conn.execute(
                """UPDATE pipeline_stages SET name=?,position=?,color=?,is_won=?,is_lost=?,is_active=?,updated_at=? WHERE id=?""",
                (values["name"], new_position, values["color"], values["is_won"], values["is_lost"], values["is_active"], now, stage_id),
            )
            if values["name"] != old_name:
                # Keep existing leads on the renamed stage.
                conn.execute("UPDATE leads SET status=?,updated_at=? WHERE status=?", (values["name"], now, old_name))
            record_activity(conn, None, current_user()["id"], "pipeline_updated", f"Pipeline stage updated: {values['name']}", at=now)
            row = conn.execute("SELECT * FROM pipeline_stages WHERE id=?", (stage_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("A stage with that name already exists.", 409) from None
        return jsonify(serialize_pipeline_stage(row))

    @app.delete("/api/pipeline/stages/<stage_id>")
    @require_auth
    def delete_pipeline_stage(stage_id: str):
        require_admin()
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute("SELECT * FROM pipeline_stages WHERE id=?", (stage_id,)).fetchone()
            if existing is None:
                raise ApiError("Stage not found.", 404)
            if conn.execute("SELECT COUNT(*) FROM pipeline_stages").fetchone()[0] <= 1:
                raise ApiError("The pipeline must keep at least one stage.", 409)
            if existing["is_active"] and conn.execute(
                "SELECT COUNT(*) FROM pipeline_stages WHERE is_active=1"
            ).fetchone()[0] <= 1:
                raise ApiError("The pipeline must keep at least one active stage.", 409)
            in_use = conn.execute("SELECT COUNT(*) FROM leads WHERE status=?", (existing["name"],)).fetchone()[0]
            if in_use:
                raise ApiError(f"Cannot delete '{existing['name']}': {in_use} lead(s) are in this stage. Deactivate it instead.", 409)
            conn.execute("DELETE FROM pipeline_stages WHERE id=?", (stage_id,))
            record_activity(conn, None, current_user()["id"], "pipeline_updated", f"Pipeline stage deleted: {existing['name']}")
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        return jsonify({"deleted": True})

    @app.post("/api/pipeline/stages/reorder")
    @require_auth
    def reorder_pipeline_stages():
        require_admin()
        data = parse_json_object()
        order = data.get("order")
        if not isinstance(order, list) or not order:
            raise ApiError("Provide an order array of stage ids.")
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            now = iso_datetime()
            known = {row["id"] for row in conn.execute("SELECT id FROM pipeline_stages").fetchall()}
            given = [str(item) for item in order]
            if set(given) != known or len(given) != len(known):
                raise ApiError("order must contain every stage id exactly once.")
            for position, stage_id in enumerate(given, start=1):
                conn.execute("UPDATE pipeline_stages SET position=?,updated_at=? WHERE id=?", (position, now, stage_id))
            record_activity(conn, None, current_user()["id"], "pipeline_updated", "Pipeline stages reordered")
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        rows = conn.execute("SELECT * FROM pipeline_stages ORDER BY position,name").fetchall()
        return jsonify([serialize_pipeline_stage(row) for row in rows])

    @app.get("/api/tasks")
    @require_auth
    def get_tasks():
        conn = get_db()
        clauses: list[str] = []
        args: list[Any] = []
        user = current_user()
        if user["role"] != "admin":
            clauses.append("t.agent_id=?")
            args.append(user["id"])
            clauses.append("EXISTS (SELECT 1 FROM leads owned WHERE owned.id=t.lead_id AND owned.agent_id=?)")
            args.append(user["id"])
        elif request.args.get("agentId"):
            clauses.append("t.agent_id=?")
            args.append(request.args["agentId"])
        lead_id = request.args.get("leadId", "").strip()
        if lead_id:
            clauses.append("t.lead_id=?")
            args.append(lead_id)
        status = request.args.get("status", "").strip()
        today = local_today().isoformat()
        if status in TASK_STATUSES:
            clauses.append("t.status=?")
            args.append(status)
        elif status == "Overdue":
            clauses.extend(["t.status IN ('Pending','InProgress')", "date(t.due_at,'+5 hours')<?"])
            args.append(today)
        elif status:
            raise ApiError("status must be Pending, InProgress, Completed, Cancelled or Overdue.")
        priority = request.args.get("priority", "").strip()
        if priority:
            clauses.append("t.priority=?")
            args.append(enum_value(priority, "Priority", TASK_PRIORITIES))
        task_type = request.args.get("type", "").strip()
        if task_type:
            clauses.append("t.type=?")
            args.append(enum_value(task_type, "Type", TASK_TYPES))
        search = request.args.get("q", "").strip()
        if search:
            clauses.append("(t.title LIKE ? OR t.notes LIKE ?)")
            args.extend([f"%{search}%", f"%{search}%"])
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        select_sql = f"SELECT t.* FROM tasks t{where} ORDER BY CASE t.status WHEN 'Completed' THEN 1 WHEN 'Cancelled' THEN 2 ELSE 0 END,t.due_at,t.id"
        return list_response(
            conn,
            select_sql,
            f"SELECT COUNT(*) FROM tasks t{where}",
            args,
            serialize_task,
            parse_pagination(default_page_size=50),
        )

    @app.post("/api/tasks")
    @require_auth
    def create_task():
        data = parse_json_object()
        lead_id = clean_text(data.get("leadId"), "Lead", required=True, max_length=100)
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            lead = get_visible_lead(conn, lead_id)
            values = _task_values(data)
            now = iso_datetime()
            task_id = make_id("task")
            completed_at = now if values["status"] == "Completed" else None
            conn.execute(
                """INSERT INTO tasks (id,lead_id,agent_id,title,type,priority,status,due_at,completed_at,notes,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (task_id, lead_id, lead["agent_id"], values["title"], values["type"], values["priority"], values["status"], values["due_at"], completed_at, values["notes"], now, now),
            )
            record_activity(conn, lead_id, current_user()["id"], "task_created", f"Task created: {values['title']}", at=now)
            if completed_at is not None:
                record_activity(conn, lead_id, current_user()["id"], "task_completed", f"Task completed: {values['title']}", at=now)
            row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The task could not be saved because it conflicts with existing data.", 409) from None
        return jsonify(serialize_task(row)), 201

    @app.patch("/api/tasks/<task_id>")
    @require_auth
    def update_task(task_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT t.*,l.agent_id AS lead_agent_id FROM tasks t JOIN leads l ON l.id=t.lead_id WHERE t.id=?",
                (task_id,),
            ).fetchone()
            user = current_user()
            if row is None or (user["role"] != "admin" and (row["agent_id"] != user["id"] or row["lead_agent_id"] != user["id"])):
                raise ApiError("Task not found.", 404)
            data = parse_json_object()
            values = _task_values(data, existing=row)
            now = iso_datetime()
            completed_at = row["completed_at"]
            if values["status"] == "Completed" and not completed_at:
                completed_at = now
            elif values["status"] != "Completed":
                completed_at = None
            conn.execute(
                """UPDATE tasks SET title=?,type=?,priority=?,status=?,due_at=?,completed_at=?,notes=?,updated_at=? WHERE id=?""",
                (values["title"], values["type"], values["priority"], values["status"], values["due_at"], completed_at, values["notes"], now, task_id),
            )
            if values["status"] == "Completed" and row["status"] != "Completed":
                record_activity(conn, row["lead_id"], user["id"], "task_completed", f"Task completed: {values['title']}", at=now)
            elif values["status"] != row["status"]:
                record_activity(conn, row["lead_id"], user["id"], "task_updated", f"Task {values['status']}: {values['title']}", at=now)
            saved = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        return jsonify(serialize_task(saved))

    @app.patch("/api/tasks/<task_id>/complete")
    @require_auth
    def complete_task(task_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT t.*,l.agent_id AS lead_agent_id FROM tasks t JOIN leads l ON l.id=t.lead_id WHERE t.id=?",
                (task_id,),
            ).fetchone()
            user = current_user()
            if row is None or (user["role"] != "admin" and (row["agent_id"] != user["id"] or row["lead_agent_id"] != user["id"])):
                raise ApiError("Task not found.", 404)
            now = iso_datetime()
            conn.execute("UPDATE tasks SET status='Completed',completed_at=?,updated_at=? WHERE id=?", (now, now, task_id))
            record_activity(conn, row["lead_id"], user["id"], "task_completed", f"Task completed: {row['title']}", at=now)
            saved = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        return jsonify(serialize_task(saved))

    @app.delete("/api/tasks/<task_id>")
    @require_auth
    def delete_task(task_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT t.*,l.agent_id AS lead_agent_id FROM tasks t JOIN leads l ON l.id=t.lead_id WHERE t.id=?",
                (task_id,),
            ).fetchone()
            user = current_user()
            if row is None or (user["role"] != "admin" and (row["agent_id"] != user["id"] or row["lead_agent_id"] != user["id"])):
                raise ApiError("Task not found.", 404)
            conn.execute("DELETE FROM tasks WHERE id=?", (task_id,))
            record_activity(conn, row["lead_id"], user["id"], "task_deleted", f"Task deleted: {row['title']}")
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        return jsonify({"deleted": True})

    @app.get("/api/leads/<lead_id>/communications")
    @require_auth
    def get_lead_communications(lead_id: str):
        conn = get_db()
        get_visible_lead(conn, lead_id)
        rows = conn.execute(
            "SELECT * FROM communications WHERE lead_id=? ORDER BY occurred_at DESC,rowid DESC",
            (lead_id,),
        ).fetchall()
        return jsonify([serialize_communication(row) for row in rows])

    @app.post("/api/leads/<lead_id>/communications")
    @require_auth
    def create_communication(lead_id: str):
        data = parse_json_object()
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            lead = get_visible_lead(conn, lead_id)
            values = _communication_values(data)
            now = iso_datetime()
            # WP4 business rule: DNC blocks outbound contact records and drafts entirely.
            if lead["do_not_contact"] and values["direction"] == "Outbound" and values["channel"] in {"Call", "WhatsApp", "SMS", "Email"}:
                raise ApiError("This lead is set to Do Not Contact. Outbound messages and drafts are blocked.", 403)
            # WP4 business rule: consent must not be revoked for this channel before recording an outbound send.
            if values["direction"] == "Outbound" and values["channel"] in CONSENT_CHANNELS and values["status"] in {"Sent", "Delivered", "Read"}:
                require_consent(conn, lead_id, values["channel"])
            comm_id = make_id("comm")
            conn.execute(
                """INSERT INTO communications (id,lead_id,agent_id,channel,direction,status,subject,body,outcome,occurred_at,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (comm_id, lead_id, current_user()["id"], values["channel"], values["direction"], values["status"],
                 values["subject"], values["body"], values["outcome"], values["occurred_at"], now, now),
            )
            # Rebuild the lead's contact clocks from history: drafts and
            # Failed records never qualify, and a recompute (not a blind max)
            # keeps the SLA first-response clock honest.
            sync_lead_contact_clocks(conn, lead_id)
            if values["direction"] == "Inbound":
                from .nurturing import handle_customer_reply
                handle_customer_reply(conn, lead_id, at=now)
            label = values["subject"] or f"{values['channel']} {values['direction'].lower()}"
            record_activity(
                conn, lead_id, current_user()["id"], "communication_logged",
                f"{values['direction']} {values['channel']} ({values['status']}): {label}", at=values["occurred_at"],
            )
            row = conn.execute("SELECT * FROM communications WHERE id=?", (comm_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The communication could not be saved because it conflicts with existing data.", 409) from None
        return jsonify(serialize_communication(row)), 201

    @app.patch("/api/communications/<comm_id>")
    @require_auth
    def update_communication(comm_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT c.*,l.agent_id AS lead_agent_id,l.do_not_contact AS lead_dnc FROM communications c JOIN leads l ON l.id=c.lead_id WHERE c.id=?",
                (comm_id,),
            ).fetchone()
            user = current_user()
            if row is None or (user["role"] != "admin" and row["lead_agent_id"] != user["id"]):
                raise ApiError("Communication not found.", 404)
            if row["provider"]:
                raise ApiError("Provider records are read-only.", 409)
            data = parse_json_object()
            values = _communication_values({**serialize_communication(row), **{k: v for k, v in data.items() if k != "id"}})
            if row["lead_dnc"] and values["direction"] == "Outbound" and values["channel"] in {"Call", "WhatsApp", "SMS", "Email"}:
                raise ApiError("This lead is set to Do Not Contact. Outbound messages and drafts are blocked.", 403)
            if values["direction"] == "Outbound" and values["channel"] in CONSENT_CHANNELS and values["status"] in {"Sent", "Delivered", "Read"}:
                require_consent(conn, row["lead_id"], values["channel"])
            now = iso_datetime()
            conn.execute(
                """UPDATE communications SET channel=?,direction=?,status=?,subject=?,body=?,outcome=?,occurred_at=?,updated_at=? WHERE id=?""",
                (values["channel"], values["direction"], values["status"], values["subject"], values["body"],
                 values["outcome"], values["occurred_at"], now, comm_id),
            )
            saved = conn.execute("SELECT * FROM communications WHERE id=?", (comm_id,)).fetchone()
            sync_lead_contact_clocks(conn, row["lead_id"])
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        return jsonify(serialize_communication(saved))

    @app.delete("/api/communications/<comm_id>")
    @require_auth
    def delete_communication(comm_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT c.*,l.agent_id AS lead_agent_id FROM communications c JOIN leads l ON l.id=c.lead_id WHERE c.id=?",
                (comm_id,),
            ).fetchone()
            user = current_user()
            if row is None or (user["role"] != "admin" and row["lead_agent_id"] != user["id"]):
                raise ApiError("Communication not found.", 404)
            if row["provider"]:
                raise ApiError("Provider records are read-only.", 409)
            conn.execute("DELETE FROM communications WHERE id=?", (comm_id,))
            record_activity(conn, row["lead_id"], user["id"], "communication_deleted", f"{row['channel']} record deleted")
            sync_lead_contact_clocks(conn, row["lead_id"])
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        return jsonify({"deleted": True})

    @app.get("/api/leads/<lead_id>/consents")
    @require_auth
    def get_lead_consents(lead_id: str):
        conn = get_db()
        get_visible_lead(conn, lead_id)
        rows = conn.execute(
            "SELECT * FROM contact_consents WHERE lead_id=? ORDER BY recorded_at DESC,rowid DESC",
            (lead_id,),
        ).fetchall()
        return jsonify([serialize_consent(row) for row in rows])

    @app.post("/api/leads/<lead_id>/consents")
    @require_auth
    def record_consent(lead_id: str):
        data = parse_json_object()
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            lead = get_visible_lead(conn, lead_id)
            channel = enum_value(data.get("channel"), "Channel", CONSENT_CHANNELS)
            status = enum_value(data.get("status"), "Consent status", CONSENT_STATUSES)
            source = clean_text(data.get("source", "Manual"), "Source", max_length=100, default="Manual")
            notes = clean_text(data.get("notes"), "Notes", max_length=1000)
            now = iso_datetime()
            row = save_consent(conn, lead, channel, status, source, notes, current_user()["id"], now)
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The consent record could not be saved.", 409) from None
        return jsonify(serialize_consent(row)), 201

    @app.get("/api/tags")
    @require_auth
    def get_tags():
        rows = get_db().execute("SELECT * FROM tags ORDER BY name COLLATE NOCASE").fetchall()
        return jsonify([serialize_tag(row) for row in rows])

    @app.post("/api/tags")
    @require_auth
    def create_tag():
        data = parse_json_object()
        name = clean_text(data.get("name"), "Tag name", required=True, max_length=40)
        color = clean_text(data.get("color"), "Color", max_length=20)
        if color and not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ApiError("Color must be a hex value like #4d8de8.")
        conn = get_db()
        try:
            tag_id = make_id("tag")
            conn.execute(
                "INSERT INTO tags (id,name,color,created_by,created_at) VALUES (?,?,?,?,?)",
                (tag_id, name, color, current_user()["id"], iso_datetime()),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError(f"Tag '{name}' already exists.", 409) from None
        row = conn.execute("SELECT * FROM tags WHERE id=?", (tag_id,)).fetchone()
        return jsonify(serialize_tag(row)), 201

    @app.delete("/api/tags/<tag_id>")
    @require_auth
    def delete_tag(tag_id: str):
        require_admin()
        conn = get_db()
        row = conn.execute("SELECT * FROM tags WHERE id=?", (tag_id,)).fetchone()
        if row is None:
            raise ApiError("Tag not found.", 404)
        conn.execute("DELETE FROM tags WHERE id=?", (tag_id,))
        conn.commit()
        return jsonify({"deleted": True})

    @app.post("/api/leads/<lead_id>/tags")
    @require_auth
    def attach_lead_tag(lead_id: str):
        data = parse_json_object()
        tag_id = clean_text(data.get("tagId"), "Tag", required=True, max_length=100)
        conn = get_db()
        get_visible_lead(conn, lead_id)
        if conn.execute("SELECT 1 FROM tags WHERE id=?", (tag_id,)).fetchone() is None:
            raise ApiError("Tag not found.", 404)
        try:
            conn.execute(
                "INSERT OR IGNORE INTO lead_tags (lead_id,tag_id,created_at) VALUES (?,?,?)",
                (lead_id, tag_id, iso_datetime()),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("Tag could not be attached.", 409) from None
        rows = conn.execute(
            """SELECT t.* FROM tags t JOIN lead_tags lt ON lt.tag_id=t.id WHERE lt.lead_id=? ORDER BY t.name COLLATE NOCASE""",
            (lead_id,),
        ).fetchall()
        return jsonify([serialize_tag(row) for row in rows])

    @app.get("/api/leads/<lead_id>/tags")
    @require_auth
    def get_lead_tags(lead_id: str):
        conn = get_db()
        get_visible_lead(conn, lead_id)
        rows = conn.execute(
            """SELECT t.* FROM tags t JOIN lead_tags lt ON lt.tag_id=t.id WHERE lt.lead_id=? ORDER BY t.name COLLATE NOCASE""",
            (lead_id,),
        ).fetchall()
        return jsonify([serialize_tag(row) for row in rows])

    @app.delete("/api/leads/<lead_id>/tags/<tag_id>")
    @require_auth
    def detach_lead_tag(lead_id: str, tag_id: str):
        conn = get_db()
        get_visible_lead(conn, lead_id)
        conn.execute("DELETE FROM lead_tags WHERE lead_id=? AND tag_id=?", (lead_id, tag_id))
        conn.commit()
        rows = conn.execute(
            """SELECT t.* FROM tags t JOIN lead_tags lt ON lt.tag_id=t.id WHERE lt.lead_id=? ORDER BY t.name COLLATE NOCASE""",
            (lead_id,),
        ).fetchall()
        return jsonify([serialize_tag(row) for row in rows])

    @app.get("/api/campaigns")
    @require_auth
    def get_campaigns():
        conn = get_db()
        status = request.args.get("status", "").strip()
        sql = "SELECT * FROM campaigns"
        args: list[Any] = []
        if status:
            sql += " WHERE status=?"
            args.append(enum_value(status, "Status", CAMPAIGN_STATUSES))
        sql += " ORDER BY created_at DESC"
        rows = conn.execute(sql, args).fetchall()
        result = []
        for row in rows:
            item = serialize_campaign(row)
            item["leadCount"] = conn.execute("SELECT COUNT(*) FROM leads WHERE campaign_id=?", (row["id"],)).fetchone()[0]
            result.append(item)
        return jsonify(result)

    @app.post("/api/campaigns")
    @require_auth
    def create_campaign():
        require_admin()
        data = parse_json_object()
        name = clean_text(data.get("name"), "Campaign name", required=True, max_length=120)
        source = enum_value(data.get("source", ""), "Source", SOURCES, default="") if data.get("source") else ""
        status = enum_value(data.get("status", "Active"), "Status", CAMPAIGN_STATUSES, default="Active")
        notes = clean_text(data.get("notes"), "Notes", max_length=2000)
        conn = get_db()
        now = iso_datetime()
        campaign_id = make_id("camp")
        conn.execute(
            """INSERT INTO campaigns (id,name,source,status,notes,created_by,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)""",
            (campaign_id, name, source, status, notes, current_user()["id"], now, now),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
        return jsonify(serialize_campaign(row)), 201

    @app.patch("/api/campaigns/<campaign_id>")
    @require_auth
    def update_campaign(campaign_id: str):
        require_admin()
        data = parse_json_object()
        conn = get_db()
        existing = conn.execute("SELECT * FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
        if existing is None:
            raise ApiError("Campaign not found.", 404)
        merged = {**serialize_campaign(existing), **data}
        name = clean_text(merged.get("name"), "Campaign name", required=True, max_length=120)
        source = enum_value(merged.get("source", ""), "Source", SOURCES, default="") if merged.get("source") else ""
        status = enum_value(merged.get("status"), "Status", CAMPAIGN_STATUSES)
        notes = clean_text(merged.get("notes"), "Notes", max_length=2000)
        conn.execute(
            "UPDATE campaigns SET name=?,source=?,status=?,notes=?,updated_at=? WHERE id=?",
            (name, source, status, notes, iso_datetime(), campaign_id),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
        return jsonify(serialize_campaign(row))

    from .automation import describe, preview
    from .timers import register_timers
    register_timers(app)

    @app.post("/api/automation/rules/<rule_id>/dry-run")
    @require_auth
    def preview_rule(rule_id):
        require_admin()
        conn = get_db()
        row = conn.execute("SELECT * FROM automation_rules WHERE id=?", (rule_id,)).fetchone()
        if not row:
            raise ApiError("Rule not found.", 404)
        lead_id = parse_json_object().get("leadId")
        if lead_id is not None:
            get_visible_lead(conn, clean_text(lead_id, "Lead ID", required=True))
        return jsonify(preview(conn, row, lead_id))

    @app.get("/api/automation/rules")
    @require_auth
    def get_automation_rules():
        require_admin()
        rows = get_db().execute("SELECT * FROM automation_rules ORDER BY created_at DESC").fetchall()
        return jsonify([describe(get_db(), row) for row in rows])

    @app.post("/api/automation/rules")
    @require_auth
    def create_automation_rule():
        require_admin()
        data = parse_json_object()
        name = clean_text(data.get("name"), "Rule name", required=True, max_length=160)
        trigger_type = clean_text(data.get("triggerType"), "Trigger", required=True, max_length=60)
        condition = data.get("condition") if isinstance(data.get("condition"), dict) else {}
        action = data.get("action") if isinstance(data.get("action"), dict) else {}
        if not action:
            raise ApiError("An action object is required.")
        is_active = 1 if data.get("isActive") else 0
        conn = get_db()
        now = iso_datetime()
        rule_id = make_id("rule")
        conn.execute(
            """INSERT INTO automation_rules (id,name,trigger_type,condition_json,action_json,is_active,created_by,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (rule_id, name, trigger_type, json.dumps(condition, ensure_ascii=False), json.dumps(action, ensure_ascii=False),
             is_active, current_user()["id"], now, now),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM automation_rules WHERE id=?", (rule_id,)).fetchone()
        payload = describe(conn, row)
        return jsonify(payload), 201

    @app.patch("/api/automation/rules/<rule_id>")
    @require_auth
    def update_automation_rule(rule_id: str):
        require_admin()
        data = parse_json_object()
        conn = get_db()
        existing = conn.execute("SELECT * FROM automation_rules WHERE id=?", (rule_id,)).fetchone()
        if existing is None:
            raise ApiError("Rule not found.", 404)
        merged = {**serialize_automation_rule(existing), **data}
        name = clean_text(merged.get("name"), "Rule name", required=True, max_length=160)
        trigger_type = clean_text(merged.get("triggerType"), "Trigger", required=True, max_length=60)
        condition = merged.get("condition") if isinstance(merged.get("condition"), dict) else {}
        action = merged.get("action") if isinstance(merged.get("action"), dict) else {}
        if not action:
            raise ApiError("An action object is required.")
        is_active = 1 if merged.get("isActive") else 0
        conn.execute(
            """UPDATE automation_rules SET name=?,trigger_type=?,condition_json=?,action_json=?,is_active=?,updated_at=? WHERE id=?""",
            (name, trigger_type, json.dumps(condition, ensure_ascii=False), json.dumps(action, ensure_ascii=False),
             is_active, iso_datetime(), rule_id),
        )
        if existing["is_active"] and not is_active:
            from .auto_messaging import cancel_pending_for_rule
            cancel_pending_for_rule(conn, rule_id, reason="Automation rule deactivated")
        else:
            try:
                old_action = json.loads(existing["action_json"] or "{}")
            except (ValueError, TypeError):
                old_action = {}
            if action.get("action") == "send_message":
                if (
                    old_action.get("channel") != action.get("channel")
                    or old_action.get("templateId") != action.get("templateId")
                ):
                    from .auto_messaging import cancel_pending_for_rule
                    cancel_pending_for_rule(conn, rule_id, reason="Automation rule updated — re-queue required")
                elif action.get("mode", "approval") == "approval" and old_action.get("mode") != "approval":
                    from .auto_messaging import demote_automatic_to_approval
                    demote_automatic_to_approval(conn, rule_id=rule_id, reason="Rule switched to approval mode — review before sending")
        conn.commit()
        row = conn.execute("SELECT * FROM automation_rules WHERE id=?", (rule_id,)).fetchone()
        payload = describe(conn, row)
        return jsonify(payload)

    @app.get("/api/automation/runs")
    @require_auth
    def get_automation_runs():
        require_admin()
        conn = get_db()
        clauses: list[str] = []
        args: list[Any] = []
        lead_id = request.args.get("leadId", "").strip()
        if lead_id:
            clauses.append("lead_id=?")
            args.append(lead_id)
        rule_id = request.args.get("ruleId", "").strip()
        if rule_id:
            clauses.append("rule_id=?")
            args.append(rule_id)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = conn.execute(f"SELECT * FROM automation_runs{where} ORDER BY created_at DESC,id LIMIT 200", args).fetchall()
        return jsonify([serialize_automation_run(row) for row in rows])

    @app.get("/api/sla/policies")
    @require_auth
    def get_sla_policies():
        rows = get_db().execute("SELECT * FROM sla_policies ORDER BY created_at").fetchall()
        return jsonify([serialize_sla_policy(row) for row in rows])

    @app.post("/api/sla/policies")
    @require_auth
    def create_sla_policy():
        require_admin()
        data = parse_json_object()
        name = clean_text(data.get("name"), "Policy name", required=True, max_length=80)
        first_response_hours = parse_integer(data.get("firstResponseHours", 24), "First response hours", minimum=1, maximum=720, default=24)
        followup_overdue_hours = parse_integer(data.get("followupOverdueHours", 24), "Follow-up overdue hours", minimum=1, maximum=720, default=24)
        escalate_to_admin = 1 if data.get("escalateToAdmin", True) else 0
        is_active = 1 if data.get("isActive", True) else 0
        conn = get_db()
        now = iso_datetime()
        policy_id = make_id("sla")
        try:
            conn.execute(
                """INSERT INTO sla_policies (id,name,first_response_hours,followup_overdue_hours,escalate_to_admin,is_active,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (policy_id, name, first_response_hours, followup_overdue_hours, escalate_to_admin, is_active, now, now),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError(f"An SLA policy named '{name}' already exists.", 409) from None
        row = conn.execute("SELECT * FROM sla_policies WHERE id=?", (policy_id,)).fetchone()
        return jsonify(serialize_sla_policy(row)), 201

    @app.patch("/api/sla/policies/<policy_id>")
    @require_auth
    def update_sla_policy(policy_id: str):
        require_admin()
        data = parse_json_object()
        conn = get_db()
        existing = conn.execute("SELECT * FROM sla_policies WHERE id=?", (policy_id,)).fetchone()
        if existing is None:
            raise ApiError("SLA policy not found.", 404)
        merged = {**serialize_sla_policy(existing), **data}
        name = clean_text(merged.get("name"), "Policy name", required=True, max_length=80)
        first_response_hours = parse_integer(merged.get("firstResponseHours"), "First response hours", minimum=1, maximum=720, default=24)
        followup_overdue_hours = parse_integer(merged.get("followupOverdueHours"), "Follow-up overdue hours", minimum=1, maximum=720, default=24)
        escalate_to_admin = 1 if merged.get("escalateToAdmin") else 0
        is_active = 1 if merged.get("isActive") else 0
        try:
            conn.execute(
                """UPDATE sla_policies SET name=?,first_response_hours=?,followup_overdue_hours=?,escalate_to_admin=?,is_active=?,updated_at=? WHERE id=?""",
                (name, first_response_hours, followup_overdue_hours, escalate_to_admin, is_active, iso_datetime(), policy_id),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError(f"An SLA policy named '{name}' already exists.", 409) from None
        row = conn.execute("SELECT * FROM sla_policies WHERE id=?", (policy_id,)).fetchone()
        return jsonify(serialize_sla_policy(row))
