"""Lead pipeline: search, create, import, detail, update, delete, and quick contact logging."""
from __future__ import annotations

import re
import sqlite3
from typing import Any

from flask import Flask, current_app, jsonify, request

from ..scoring import ModelUnavailableError
from ..services.deals import DEAL_STAGES, apply_deal_stage
from ..support.constants import FOLLOWUP_TYPES
from ..support.core import (
    ApiError,
    active_agent,
    build_lead_values,
    clean_text,
    create_notification,
    current_user,
    enum_value,
    find_duplicate_lead,
    get_db,
    get_visible_lead,
    insert_lead_record,
    iso_datetime,
    list_response,
    make_id,
    normalize_phone_digits,
    parse_json_object,
    parse_pagination,
    phone_lookup_key,
    phone_search_key,
    pagination_envelope,
    record_activity,
    require_auth,
    save_prediction,
    save_predictions,
    serialize_followup,
    serialize_lead,
    serialize_lead_summary,
    LEAD_SUMMARY_COLUMNS,
)

# Fields a client may send when creating or updating a lead (plus allowDuplicate).
LEAD_REQUEST_FIELDS = {
    "name", "email", "phone", "source", "propertyType", "propertyTitle", "location", "budgetMin", "budgetMax",
    "purpose", "timeline", "status", "agentId", "notes", "requiredSize", "requiredBedrooms",
    "financingReadiness", "preferredContactTime", "outcome", "lostReason", "allowDuplicate",
}


def _reject_unknown_fields(data: dict[str, Any], allowed: set[str]) -> None:
    """Fail loudly on typos instead of silently discarding a field."""
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise ApiError(f"Unknown field(s): {', '.join(unknown)}.", 400)


def _duplicate_message(duplicate: Any, role: str) -> str:
    """Admins get enough detail to find the record; agents get no cross-owner detail."""
    if role == "admin":
        return (
            f"A lead with this phone or email already exists: {duplicate['name']} "
            f"(added {duplicate['created_at'][:10]}). Open that lead instead, or confirm to create a duplicate."
        )
    return (
        "A lead you own already uses this phone or email. "
        "Open that lead instead, or confirm to create a duplicate."
    )


def register_lead_routes(app: Flask) -> None:
    @app.get("/api/leads")
    @require_auth
    def leads():
        conn = get_db()
        clauses: list[str] = []
        args: list[Any] = []
        user = current_user()
        if user["role"] != "admin":
            clauses.append("agent_id=?")
            args.append(user["id"])
        elif request.args.get("agentId"):
            clauses.append("agent_id=?")
            args.append(request.args["agentId"])
        filter_map = {"temperature": "temperature", "status": "status", "source": "source", "propertyType": "property_type", "purpose": "purpose"}
        for query_name, column in filter_map.items():
            val = request.args.get(query_name, "").strip()
            if val:
                clauses.append(f"{column}=?")
                args.append(val)
        search = request.args.get("q", request.args.get("search", "")).strip()
        if search:
            # Branch on what the user typed instead of OR-ing every probe.
            # Contact lookups (phone / email) are exact and index-backed; only
            # free text needs the unanchored scan over description fields.
            typed_phone = phone_search_key(search)
            if typed_phone:
                clauses.append("(phone_key=?)")
                args.append(typed_phone)
            elif re.match(r"^[^@\s]+@[^@\s]*$", search):
                clauses.append("(email LIKE ? COLLATE NOCASE)")
                args.append(f"{search}%")
            else:
                clauses.extend(
                    [
                        "(name LIKE ? COLLATE NOCASE OR location LIKE ? COLLATE NOCASE"
                        " OR property_title LIKE ? COLLATE NOCASE OR source LIKE ? COLLATE NOCASE"
                        " OR email LIKE ? COLLATE NOCASE)"
                    ]
                )
                args.extend([f"%{search}%"] * 5)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        sort_key = request.args.get("sort", "newest").strip()
        sort_sql = {
            "newest": "created_at DESC,id",
            "score": "score DESC,created_at DESC,id",
            "score-asc": "score ASC,created_at DESC,id",
            "budget": "budget_max DESC,created_at DESC,id",
        }.get(sort_key)
        if sort_sql is None:
            raise ApiError("sort must be newest, score, score-asc or budget.")
        select_sql = f"SELECT * FROM leads{where} ORDER BY {sort_sql}"
        scope_clauses = []
        scope_args: list[Any] = []
        if user["role"] != "admin":
            scope_clauses.append("agent_id=?")
            scope_args.append(user["id"])
        scope_where = " WHERE " + " AND ".join(scope_clauses) if scope_clauses else ""
        temperature_rows = conn.execute(
            f"SELECT temperature,COUNT(*) AS count FROM leads{scope_where} GROUP BY temperature",
            scope_args,
        ).fetchall()
        temperature_counts = {"All": sum(int(row["count"]) for row in temperature_rows)}
        temperature_counts.update({row["temperature"]: int(row["count"]) for row in temperature_rows})
        summary = request.args.get("fields", "").strip().lower() == "summary"
        return pagination_envelope(
            conn,
            select_sql,
            f"SELECT COUNT(*) FROM leads{where}",
            args,
            serialize_lead_summary if summary else serialize_lead,
            parse_pagination(default_page_size=25),
            transform=serialize_lead_summary if summary else None,
            columns=",".join(LEAD_SUMMARY_COLUMNS) if summary else None,
            max_rows=int(current_app.config["MAX_UNBOUNDED_ROWS"]),
            extra={"temperatureCounts": temperature_counts},
        )

    @app.post("/api/leads")
    @require_auth
    def create_lead():
        data = parse_json_object()
        _reject_unknown_fields(data, LEAD_REQUEST_FIELDS)
        user = current_user()
        values = build_lead_values(data)
        conn = get_db()
        if not data.get("allowDuplicate"):
            # Agents are only told about duplicates among leads they own; the
            # name/date of another agent's lead must not leak.
            duplicate = find_duplicate_lead(
                conn, values, owner_id=None if user["role"] == "admin" else user["id"]
            )
            if duplicate:
                raise ApiError(_duplicate_message(duplicate, user["role"]), 409)
        if user["role"] == "admin":
            assigned = values["agent_id"]
            if not assigned:
                row = conn.execute("SELECT id FROM users WHERE role='agent' AND active=1 ORDER BY name LIMIT 1").fetchone()
                if row is None:
                    raise ApiError("Create an active sales agent before adding a lead.", 400)
                assigned = row["id"]
            active_agent(conn, assigned)
        else:
            assigned = user["id"]
        try:
            saved = insert_lead_record(conn, values, assigned)
            conn.commit()
        except ModelUnavailableError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The lead could not be saved because it conflicts with existing data.", 409) from None
        return jsonify(serialize_lead(saved)), 201

    @app.post("/api/leads/import")
    @require_auth
    def import_leads():
        """Bulk-create leads from a pasted/CSV batch (max 500 rows).

        Per-row work is dominated by two things that can be batched: model
        scoring (one call for the whole batch) and the duplicate/agent lookups
        (resolved once per batch instead of once per row).
        """
        data = parse_json_object()
        rows = data.get("rows")
        if not isinstance(rows, list) or not rows:
            raise ApiError("Provide a rows array to import.", 400)
        if len(rows) > 500:
            raise ApiError("Import up to 500 rows at a time.", 400)
        user = current_user()
        conn = get_db()
        created: list[str] = []
        skipped: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        owner_scope = None if user["role"] == "admin" else user["id"]

        # Resolve validity of every agent id referenced by the batch in one query.
        active_agents = {
            row["id"]
            for row in conn.execute("SELECT id FROM users WHERE role='agent' AND active=1").fetchall()
        }
        default_agent: str | None = None

        for index, raw in enumerate(rows):
            if not isinstance(raw, dict):
                skipped.append({"index": index, "reason": "Row is not an object."})
                continue
            try:
                _reject_unknown_fields(raw, LEAD_REQUEST_FIELDS)
                values = build_lead_values(raw)
            except ApiError as err:
                skipped.append({"index": index, "reason": str(err)})
                continue
            batch_key = f"{values['email']}|{normalize_phone_digits(values['phone'])[-10:]}"
            if batch_key in seen_keys:
                skipped.append({"index": index, "name": values["name"], "reason": "Duplicate phone or email."})
                continue
            duplicate = find_duplicate_lead(conn, values, owner_id=owner_scope)
            if duplicate:
                skipped.append({"index": index, "name": values["name"], "reason": "Duplicate phone or email."})
                continue
            if user["role"] == "admin":
                assigned = values["agent_id"]
                if assigned and assigned not in active_agents:
                    skipped.append({"index": index, "reason": "Choose an active sales agent."})
                    continue
                if not assigned:
                    if default_agent is None:
                        row = conn.execute(
                            "SELECT id FROM users WHERE role='agent' AND active=1 ORDER BY name LIMIT 1"
                        ).fetchone()
                        default_agent = row["id"] if row else ""
                    assigned = default_agent
                if not assigned:
                    skipped.append({"index": index, "reason": "No active sales agent is available."})
                    continue
            else:
                assigned = user["id"]
            try:
                saved = insert_lead_record(conn, values, assigned, score=False)
            except ModelUnavailableError:
                conn.rollback()
                raise
            except sqlite3.IntegrityError:
                skipped.append({"index": index, "reason": "Conflicts with existing data."})
                continue
            created.append(saved["id"])
            seen_keys.add(batch_key)

        # One vectorised scoring pass for the whole batch (was ~6 ms per row).
        save_predictions(conn, created)
        conn.commit()
        return jsonify(
            {
                "created": created,
                "skipped": skipped,
                "imported": len(created),
                "skippedCount": len(skipped),
            }
        ), 201

    @app.get("/api/leads/<lead_id>")
    @require_auth
    def get_lead(lead_id: str):
        return jsonify(serialize_lead(get_visible_lead(get_db(), lead_id)))

    @app.patch("/api/leads/<lead_id>")
    @require_auth
    def update_lead(lead_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            # Read and authorize only after taking the write lock so a stale owner
            # cannot overwrite a concurrent admin transfer.
            existing = get_visible_lead(conn, lead_id)
            data = parse_json_object()
            if data:
                _reject_unknown_fields(data, LEAD_REQUEST_FIELDS)
            values = build_lead_values(data, existing=existing)
            user = current_user()
            if not data.get("allowDuplicate"):
                duplicate = find_duplicate_lead(
                    conn,
                    values,
                    exclude_id=lead_id,
                    owner_id=None if user["role"] == "admin" else user["id"],
                )
                if duplicate:
                    raise ApiError(_duplicate_message(duplicate, user["role"]), 409)
            if user["role"] == "admin":
                assigned = values["agent_id"] or existing["agent_id"]
                active_agent(conn, assigned)
            else:
                if "agentId" in data and data.get("agentId") not in (None, "", user["id"]):
                    raise ApiError("Agents cannot reassign lead ownership.", 403)
                assigned = user["id"]
            now = iso_datetime()
            owner_changed = assigned != existing["agent_id"]
            existing_deal = conn.execute("SELECT * FROM deals WHERE lead_id=?", (lead_id,)).fetchone()
            status_changed = values["status"] != existing["status"]
            conn.execute(
                """UPDATE leads SET name=?,email=?,phone=?,phone_key=?,source=?,property_type=?,property_title=?,location=?,budget_min=?,budget_max=?,
                   purpose=?,timeline=?,status=?,agent_id=?,notes=?,updated_at=?,
                   required_size=?,required_bedrooms=?,financing_readiness=?,preferred_contact_time=?,outcome=?,lost_reason=? WHERE id=?""",
                (values["name"], values["email"], values["phone"], phone_lookup_key(values["phone"]),
                 values["source"], values["property_type"], values["property_title"],
                 values["location"], values["budget_min"], values["budget_max"], values["purpose"], values["timeline"], values["status"], assigned, values["notes"], now,
                 values["required_size"], values["required_bedrooms"], values["financing_readiness"], values["preferred_contact_time"],
                 values["outcome"], values["lost_reason"], lead_id),
            )
            if existing_deal and status_changed:
                if values["status"] not in DEAL_STAGES:
                    raise ApiError("Leads with a Deal can only move to Negotiation, Booking, Closed Won, or Closed Lost.", 409)
                conn.execute(
                    "UPDATE deals SET stage=?,updated_at=? WHERE id=?",
                    (values["status"], now, existing_deal["id"]),
                )
                apply_deal_stage(conn, existing_deal, values["status"], now=now)
                create_notification(
                    conn, existing_deal["agent_id"], lead_id, "deal", "Deal updated",
                    f"Stage changed to {values['status']}", notification_id=f"deal_updated_{existing_deal['id']}_{values['status']}",
                )
            if owner_changed:
                # Child records inherit the lead owner so a transfer revokes the previous agent's access.
                conn.execute("UPDATE followups SET agent_id=? WHERE lead_id=?", (assigned, lead_id))
                conn.execute("UPDATE installment_plans SET agent_id=? WHERE lead_id=?", (assigned, lead_id))
                conn.execute("UPDATE deals SET agent_id=? WHERE lead_id=?", (assigned, lead_id))
                record_activity(conn, lead_id, user["id"], "lead_reassigned", f"Lead ownership transferred from {existing['agent_id']} to {assigned}", at=now)
            if status_changed:
                if existing_deal:
                    record_activity(conn, lead_id, user["id"], "deal_updated", f"Deal stage updated to {values['status']}", at=now)
                else:
                    record_activity(conn, lead_id, user["id"], "stage_changed", f"{values['name']} moved from {existing['status']} to {values['status']}", at=now)
            elif not owner_changed:
                record_activity(conn, lead_id, user["id"], "lead_updated", f"Lead details updated for {values['name']}", at=now)
            saved = save_prediction(conn, lead_id)
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except ModelUnavailableError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The lead update conflicts with existing data.", 409) from None
        return jsonify(serialize_lead(saved))

    @app.delete("/api/leads/<lead_id>")
    @require_auth
    def delete_lead(lead_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            get_visible_lead(conn, lead_id)
            if conn.execute("SELECT 1 FROM installment_plans WHERE lead_id=?", (lead_id,)).fetchone():
                raise ApiError("A lead with an installment plan or payment history cannot be deleted; its financial records must be preserved.", 409)
            deal = conn.execute("SELECT * FROM deals WHERE lead_id=?", (lead_id,)).fetchone()
            if deal is not None:
                property_row = conn.execute("SELECT status FROM properties WHERE id=?", (deal["property_id"],)).fetchone()
                if deal["stage"] == "Closed Won" or (property_row is not None and property_row["status"] == "Sold"):
                    raise ApiError("A lead with a completed sale cannot be deleted; its sales history must be preserved.", 409)
                # Remove a Deal-only Booking atomically; release reserved inventory when no other deal owns it.
                conn.execute("DELETE FROM deals WHERE id=?", (deal["id"],))
                other_active = conn.execute(
                    """SELECT 1 FROM deals WHERE property_id=? AND id<>?
                       AND stage IN ('Negotiation','Booking','Closed Won')""",
                    (deal["property_id"], deal["id"]),
                ).fetchone()
                if not other_active:
                    conn.execute(
                        """UPDATE properties SET status='Available',updated_at=?
                           WHERE id=? AND status='Reserved'""",
                        (iso_datetime(), deal["property_id"]),
                    )
            conn.execute("DELETE FROM leads WHERE id=?", (lead_id,))
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("A lead with an installment plan or payment history cannot be deleted; its financial records must be preserved.", 409) from None
        return jsonify({"success": True})

    @app.post("/api/leads/<lead_id>/quick-log")
    @require_auth
    def quick_log_lead(lead_id: str):
        """One-tap contact log: records a completed follow-up and touches the lead."""
        data = parse_json_object()
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            lead = get_visible_lead(conn, lead_id)
            channel = enum_value(data.get("channel", "Call"), "Channel", FOLLOWUP_TYPES)
            result = enum_value(
                data.get("result"),
                "Result",
                {"Interested", "Not Interested", "No Answer", "Left Message", "Callback Scheduled", "Message Sent"},
            )
            note = clean_text(data.get("notes"), "Notes", max_length=2000)
            now = iso_datetime()
            followup_id = make_id("fu")
            summary = note or f"{channel} · {result}"
            conn.execute(
                """INSERT INTO followups (id,lead_id,agent_id,type,due_at,status,completed_at,outcome,notes,created_at)
                   VALUES (?,?,?,?,?, 'Completed', ?,?,?,?)""",
                (followup_id, lead_id, lead["agent_id"], channel, now, now, result, summary, now),
            )
            outcome = lead["outcome"]
            if result == "Interested":
                outcome = "Interested"
            elif result == "Not Interested":
                outcome = "Not Interested"
            conn.execute(
                "UPDATE leads SET last_contact_at=?,updated_at=?,followups_done=followups_done+1,outcome=? WHERE id=?",
                (now, now, outcome, lead_id),
            )
            save_prediction(conn, lead_id)
            record_activity(
                conn, lead_id, current_user()["id"], "followup_completed",
                f"{channel} logged · {result} — {lead['name']}", at=now,
            )
            saved = conn.execute("SELECT * FROM followups WHERE id=?", (followup_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except ModelUnavailableError:
            conn.rollback()
            raise
        return jsonify(serialize_followup(saved)), 201
