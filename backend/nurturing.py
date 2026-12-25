"""Phase 5.4: durable multi-step lead nurturing sequences with branching, retries & lifecycle hooks.

Every state transition persists in SQLite so server restarts preserve exact progress.
All outbound messaging steps go through Phase 5.3's ``auto_messaging.enqueue_for_rule``
and Phase 2's provider adapters — never bypassing consent, DNC, kill switch or quiet hours.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from flask import current_app, jsonify, request

from .app import (ApiError, clean_text, create_notification, enum_value, get_visible_lead,
                  iso_datetime, make_id, parse_integer, parse_json_object, record_activity,
                  serialize_lead, serialize_property, utc_now)
from .auth_routes import current_user, require_admin, require_auth
from .db import get_db
from .matching import match_properties
from .messaging import transaction

SEQUENCE_STATUSES = {"Active", "Paused", "Archived"}
STEP_ACTION_TYPES = {
    "send_message",
    "check_response",
    "create_followup",
    "recommend_properties",
    "create_task",
    "escalate",
    "notify",
    "move_to_nurture",
}
STEP_CHANNELS = {"", "WhatsApp", "SMS", "Email", "Call"}
BRANCH_CONDITIONS = {"", "interested", "not_interested", "pending"}
OUTBOUND_CHANNELS = ("WhatsApp", "SMS", "Email")


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _lead_interest(conn: sqlite3.Connection, lead: sqlite3.Row) -> str:
    """Classify customer interest for branching from outcome and latest follow-up response."""
    outcome = (lead["outcome"] or "").strip().lower()
    if not outcome:
        fu = conn.execute(
            """SELECT customer_response FROM followups
               WHERE lead_id=? AND customer_response<>''
               ORDER BY completed_at DESC, rowid DESC LIMIT 1""",
            (lead["id"],),
        ).fetchone()
        outcome = (fu["customer_response"] or "").strip().lower() if fu else ""
    if outcome in ("interested", "site visit scheduled"):
        return "interested"
    if outcome in ("not interested", "no match", "property unavailable"):
        return "not_interested"
    return "pending"


def _preferred_outbound_channel(conn: sqlite3.Connection, lead: sqlite3.Row, step_channel: str) -> str:
    if step_channel in OUTBOUND_CHANNELS:
        return step_channel
    pref = (lead["preferred_channel"] or "").strip()
    if pref in OUTBOUND_CHANNELS:
        return pref
    for candidate in OUTBOUND_CHANNELS:
        row = conn.execute(
            """SELECT status FROM contact_consents WHERE lead_id=? AND channel=?
               ORDER BY recorded_at DESC, rowid DESC LIMIT 1""",
            (lead["id"], candidate),
        ).fetchone()
        if row and row["status"] == "Granted":
            return candidate
    return "WhatsApp"


def _serialize_step(row: sqlite3.Row) -> dict[str, Any]:
    try:
        config = json.loads(row["config_json"] or "{}")
    except (ValueError, TypeError):
        config = {}
    return {
        "id": row["id"],
        "sequenceId": row["sequence_id"],
        "stepOrder": int(row["step_order"]),
        "delayHours": int(row["delay_hours"]),
        "actionType": row["action_type"],
        "channel": row["channel"],
        "templateId": row["template_id"],
        "title": row["title"],
        "body": row["body"],
        "config": config,
        "branchCondition": row["branch_condition"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def _serialize_sequence(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    steps = conn.execute(
        "SELECT * FROM nurture_steps WHERE sequence_id=? ORDER BY step_order ASC",
        (row["id"],),
    ).fetchall()
    counts = conn.execute(
        """SELECT
               SUM(CASE WHEN status='Active' THEN 1 ELSE 0 END) AS active_count,
               SUM(CASE WHEN status='Paused' THEN 1 ELSE 0 END) AS paused_count,
               SUM(CASE WHEN status='Completed' THEN 1 ELSE 0 END) AS completed_count
           FROM nurture_enrollments WHERE sequence_id=?""",
        (row["id"],),
    ).fetchone()
    campaign_status = None
    if row["campaign_id"]:
        camp = conn.execute("SELECT status FROM campaigns WHERE id=?", (row["campaign_id"],)).fetchone()
        campaign_status = camp["status"] if camp else None
    return {
        "id": row["id"],
        "name": row["name"],
        "description": row["description"],
        "campaignId": row["campaign_id"],
        "campaignStatus": campaign_status,
        "status": row["status"],
        "stopOnReply": bool(row["stop_on_reply"]),
        "maxRetries": int(row["max_retries"]),
        "retryDelayMinutes": int(row["retry_delay_minutes"]),
        "steps": [_serialize_step(s) for s in steps],
        "counts": {
            "active": int(counts["active_count"] or 0),
            "paused": int(counts["paused_count"] or 0),
            "completed": int(counts["completed_count"] or 0),
        },
        "createdBy": row["created_by"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def _serialize_enrollment(conn: sqlite3.Connection, row: sqlite3.Row, include_runs: bool = False) -> dict[str, Any]:
    keys = row.keys()
    payload: dict[str, Any] = {
        "id": row["id"],
        "sequenceId": row["sequence_id"],
        "sequenceName": row["sequence_name"] if "sequence_name" in keys else "",
        "leadId": row["lead_id"],
        "leadName": row["lead_name"] if "lead_name" in keys else "",
        "agentId": row["agent_id"],
        "status": row["status"],
        "exitReason": row["exit_reason"],
        "currentStepOrder": int(row["current_step_order"]),
        "nextStepOrder": row["next_step_order"],
        "nextDueAt": row["next_due_at"],
        "lastStepAt": row["last_step_at"],
        "retryCount": int(row["retry_count"]),
        "enrolledAt": row["enrolled_at"],
        "updatedAt": row["updated_at"],
    }
    if include_runs:
        runs = conn.execute(
            "SELECT * FROM nurture_step_runs WHERE enrollment_id=? ORDER BY step_order ASC, attempt ASC",
            (row["id"],),
        ).fetchall()
        payload["runs"] = [
            {
                "id": r["id"],
                "stepId": r["step_id"],
                "stepOrder": int(r["step_order"]),
                "status": r["status"],
                "attempt": int(r["attempt"]),
                "detail": r["detail"],
                "executedAt": r["executed_at"],
            }
            for r in runs
        ]
    return payload


def _validate_steps(raw_steps: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_steps, list) or not raw_steps:
        raise ApiError("Provide at least one sequence step.")
    cleaned: list[dict[str, Any]] = []
    seen_orders: set[int] = set()
    for idx, item in enumerate(raw_steps, start=1):
        if not isinstance(item, dict):
            raise ApiError("Each step must be an object.")
        order = parse_integer(item.get("stepOrder", idx), "Step order", minimum=1, maximum=100, default=idx)
        if order in seen_orders:
            raise ApiError(f"Duplicate step order: {order}")
        seen_orders.add(order)
        delay_hours = parse_integer(item.get("delayHours", 0), "Delay hours", minimum=0, maximum=8760, default=0)
        action_type = enum_value(item.get("actionType"), "Step action", STEP_ACTION_TYPES)
        channel = enum_value(item.get("channel", ""), "Channel", STEP_CHANNELS, default="")
        branch = enum_value(item.get("branchCondition", ""), "Branch condition", BRANCH_CONDITIONS, default="")
        template_id = clean_text(item.get("templateId"), "Template ID", max_length=100) or None
        title = clean_text(item.get("title"), "Step title", max_length=160)
        body = clean_text(item.get("body"), "Step body", max_length=2000)
        config = item.get("config") if isinstance(item.get("config"), dict) else {}
        cleaned.append({
            "step_order": order,
            "delay_hours": delay_hours,
            "action_type": action_type,
            "channel": channel,
            "template_id": template_id,
            "title": title or action_type.replace("_", " ").title(),
            "body": body,
            "config_json": json.dumps(config, ensure_ascii=False),
            "branch_condition": branch,
        })
    cleaned.sort(key=lambda s: s["step_order"])
    return cleaned


def _replace_steps(conn: sqlite3.Connection, sequence_id: str, steps: list[dict[str, Any]], now: str) -> None:
    conn.execute("DELETE FROM nurture_steps WHERE sequence_id=?", (sequence_id,))
    for s in steps:
        conn.execute(
            """INSERT INTO nurture_steps
               (id,sequence_id,step_order,delay_hours,action_type,channel,template_id,title,body,config_json,branch_condition,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                make_id("step"), sequence_id, s["step_order"], s["delay_hours"], s["action_type"],
                s["channel"], s["template_id"], s["title"], s["body"], s["config_json"], s["branch_condition"], now, now,
            ),
        )


def _has_replied_since(conn: sqlite3.Connection, lead: sqlite3.Row, since_iso: str) -> bool:
    if (lead["last_inbound_at"] or "") >= since_iso:
        return True
    row = conn.execute(
        """SELECT 1 FROM followups WHERE lead_id=? AND completed_at>=?
           AND customer_response NOT IN ('','Pending Response') LIMIT 1""",
        (lead["id"], since_iso),
    ).fetchone()
    return row is not None


# ---------------------------------------------------------------------------
# Lifecycle hooks called from CRM, messaging and lead update code paths
# ---------------------------------------------------------------------------

def handle_customer_reply(conn: sqlite3.Connection, lead_id: str, *, at: str | None = None) -> int:
    """Pause active sequences configured with ``stop_on_reply=1`` and cancel pending outreach."""
    now = at or iso_datetime()
    rows = conn.execute(
        """SELECT e.id, e.agent_id, s.name AS sequence_name
           FROM nurture_enrollments e
           JOIN nurture_sequences s ON s.id=e.sequence_id
           WHERE e.lead_id=? AND e.status='Active' AND s.stop_on_reply=1""",
        (lead_id,),
    ).fetchall()
    if not rows:
        return 0
    from .auto_messaging import cancel_pending_for_lead
    cancel_pending_for_lead(conn, lead_id, reason="Customer replied")
    for row in rows:
        conn.execute(
            "UPDATE nurture_enrollments SET status='Paused', exit_reason='Customer replied', updated_at=? WHERE id=?",
            (now, row["id"]),
        )
        record_activity(conn, lead_id, row["agent_id"], "nurture_paused",
                        f"{row['sequence_name']} paused — customer replied", at=now)
        create_notification(
            conn, row["agent_id"], lead_id, "nurture",
            "Sequence paused on reply", f"{row['sequence_name']} paused so you can respond directly.",
            notification_id=f"nurture_reply_{row['id']}_{now}",
        )
    return len(rows)


def exit_for_lead(conn: sqlite3.Connection, lead_id: str, *, status: str = "Exited", reason: str = "Lead closed", at: str | None = None) -> int:
    """Immediately stop any Active or Paused enrollment for a lead (opt-out, DNC, conversion, close)."""
    now = at or iso_datetime()
    rows = conn.execute(
        """SELECT e.id, e.agent_id, s.name AS sequence_name
           FROM nurture_enrollments e
           JOIN nurture_sequences s ON s.id=e.sequence_id
           WHERE e.lead_id=? AND e.status IN ('Active','Paused')""",
        (lead_id,),
    ).fetchall()
    if not rows:
        return 0
    for row in rows:
        conn.execute(
            """UPDATE nurture_enrollments
               SET status=?, exit_reason=?, next_step_order=NULL, next_due_at=NULL, updated_at=?
               WHERE id=?""",
            (status, reason, now, row["id"]),
        )
        record_activity(conn, lead_id, row["agent_id"], "nurture_exited",
                        f"{row['sequence_name']} stopped — {reason}", at=now)
    return len(rows)


def reassign_for_lead(conn: sqlite3.Connection, lead_id: str, new_agent_id: str, *, at: str | None = None) -> int:
    now = at or iso_datetime()
    cur = conn.execute(
        "UPDATE nurture_enrollments SET agent_id=?, updated_at=? WHERE lead_id=? AND status IN ('Active','Paused')",
        (new_agent_id, now, lead_id),
    )
    return int(cur.rowcount)


def enroll_lead(conn: sqlite3.Connection, sequence_id: str, lead_id: str, *, enrolled_at: datetime | None = None) -> sqlite3.Row:
    """Enroll a lead exactly once. Raises ApiError on closed/DNC/overlapping/empty sequence."""
    seq = conn.execute("SELECT * FROM nurture_sequences WHERE id=?", (sequence_id,)).fetchone()
    if seq is None:
        raise ApiError("Sequence not found.", 404)
    lead = conn.execute(
        """SELECT l.*, coalesce(p.is_won OR p.is_lost, 0) AS closed
           FROM leads l LEFT JOIN pipeline_stages p ON p.name=l.status WHERE l.id=?""",
        (lead_id,),
    ).fetchone()
    if lead is None:
        raise ApiError("Lead not found.", 404)
    if lead["do_not_contact"]:
        raise ApiError("Cannot enroll a Do Not Contact lead.", 403)
    if lead["closed"]:
        raise ApiError("Cannot enroll a closed lead.", 409)
    existing = conn.execute(
        "SELECT id, sequence_id, status FROM nurture_enrollments WHERE lead_id=? AND status IN ('Active','Paused')",
        (lead_id,),
    ).fetchone()
    if existing:
        if existing["sequence_id"] == sequence_id:
            raise ApiError("Lead is already enrolled in this sequence.", 409)
        raise ApiError("Lead is already enrolled in another active or paused sequence.", 409)
    first_step = conn.execute(
        "SELECT step_order, delay_hours FROM nurture_steps WHERE sequence_id=? ORDER BY step_order ASC LIMIT 1",
        (sequence_id,),
    ).fetchone()
    if first_step is None:
        raise ApiError("Add at least one step before enrolling leads.")
    start_dt = enrolled_at or utc_now()
    start_iso = iso_datetime(start_dt)
    due_iso = iso_datetime(start_dt + timedelta(hours=int(first_step["delay_hours"])))
    enrollment_id = make_id("enr")
    conn.execute(
        """INSERT INTO nurture_enrollments
           (id,sequence_id,lead_id,agent_id,status,exit_reason,current_step_order,next_step_order,
            next_due_at,last_step_at,retry_count,enrolled_at,updated_at)
           VALUES (?,?,?,?,'Active','',0,?,?,NULL,0,?,?)""",
        (enrollment_id, sequence_id, lead_id, lead["agent_id"], int(first_step["step_order"]), due_iso, start_iso, start_iso),
    )
    record_activity(conn, lead_id, lead["agent_id"], "nurture_enrolled",
                    f"Enrolled in sequence: {seq['name']}", at=start_iso)
    return conn.execute(
        """SELECT e.*, s.name AS sequence_name, l.name AS lead_name
           FROM nurture_enrollments e
           JOIN nurture_sequences s ON s.id=e.sequence_id
           JOIN leads l ON l.id=e.lead_id
           WHERE e.id=?""",
        (enrollment_id,),
    ).fetchone()


# ---------------------------------------------------------------------------
# Step execution engine (deterministic, supports simulated clock)
# ---------------------------------------------------------------------------

def _execute_step_action(
    conn: sqlite3.Connection,
    seq: sqlite3.Row,
    enrollment: sqlite3.Row,
    step: sqlite3.Row,
    lead: sqlite3.Row,
    now_dt: datetime,
    now_iso: str,
) -> tuple[str, str, str | None]:
    """Execute one step. Returns ``(run_status, detail, terminal_enrollment_status_or_None)``."""
    if step["branch_condition"]:
        interest = _lead_interest(conn, lead)
        if interest != step["branch_condition"]:
            return "Skipped", f"Branch condition '{step['branch_condition']}' not met (lead is {interest})", None

    try:
        cfg = json.loads(step["config_json"] or "{}")
    except (ValueError, TypeError):
        cfg = {}
    action = step["action_type"]
    lid, owner = lead["id"], lead["agent_id"]

    if action == "send_message":
        if not step["template_id"]:
            return "Skipped", "No approved template configured", None
        channel = _preferred_outbound_channel(conn, lead, step["channel"])
        from .auto_messaging import enqueue_for_rule
        synthetic_rule = {
            "id": None,
            "name": f"{seq['name']} · {step['title']}",
            "triggerType": "nurture",
            "action": {
                "action": "send_message",
                "channel": channel,
                "templateId": step["template_id"],
                "mode": cfg.get("mode", "approval"),
            },
        }
        status, detail = enqueue_for_rule(
            conn, synthetic_rule, lead, event_ref=f"{enrollment['id']}|step|{step['step_order']}",
        )
        return ("Executed" if status in ("Queued", "Executed") else "Skipped"), detail, None

    if action == "check_response":
        if _has_replied_since(conn, lead, enrollment["enrolled_at"]):
            if seq["stop_on_reply"]:
                from .auto_messaging import cancel_pending_for_lead
                cancel_pending_for_lead(conn, lid, reason="Customer replied")
                create_notification(conn, owner, lid, "nurture", "Sequence paused on reply",
                                    f"{seq['name']} paused because the customer responded.")
                return "Executed", "Paused — customer replied", "Paused"
            return "Executed", "Customer replied (sequence continues)", None
        return "Executed", "No response received", None

    if action == "create_followup":
        fu_type = step["channel"] if step["channel"] in ("Call", "WhatsApp", "Email") else (
            lead["preferred_channel"] if lead["preferred_channel"] in ("Call", "WhatsApp", "Email") else "Call"
        )
        due = iso_datetime(now_dt + timedelta(hours=int(cfg.get("dueHours", 24))))
        conn.execute(
            """INSERT INTO followups(id,lead_id,agent_id,type,due_at,status,notes,created_at)
               VALUES (?,?,?,?,?,'Pending',?,?)""",
            (make_id("fu"), lid, owner, fu_type, due, step["body"] or step["title"], now_iso),
        )
        record_activity(conn, lid, owner, "nurture_step", f"{seq['name']} · {step['title']} ({fu_type})", at=now_iso)
        return "Executed", f"Scheduled {fu_type} follow-up", None

    if action == "recommend_properties":
        prop_rows = conn.execute("SELECT * FROM properties WHERE status='Available'").fetchall()
        props = [serialize_property(r) for r in prop_rows]
        result = match_properties(serialize_lead(lead), props, limit=int(cfg.get("limit", 3)))
        items = result.get("matches") or result.get("properties") or []
        if items:
            summary_lines = [
                f"- {m.get('propertyTitle') or m.get('title') or 'Property'} "
                f"({m.get('location') or ''}, score {m.get('matchScore', 0)}%)"
                for m in items[:3]
            ]
            body = "Recommended properties from nurture sequence:\n" + "\n".join(summary_lines)
        else:
            body = "No currently available properties matched this lead's requirements."
        conn.execute(
            """INSERT INTO communications
               (id,lead_id,agent_id,channel,direction,status,subject,body,occurred_at,created_at,updated_at)
               VALUES (?,?,?,'Note','Internal','Logged',?,?,?,?,?)""",
            (make_id("comm"), lid, owner, step["title"], body, now_iso, now_iso, now_iso),
        )
        create_notification(conn, owner, lid, "nurture", "Property recommendations ready",
                            f"{len(items)} matching listing(s) logged for {lead['name']}.")
        record_activity(conn, lid, owner, "nurture_step", f"{seq['name']} · {len(items)} property match(es)", at=now_iso)
        return "Executed", f"Recommended {len(items)} properties", None

    if action == "create_task":
        due = iso_datetime(now_dt + timedelta(hours=int(cfg.get("dueHours", 24))))
        task_type = step["channel"] if step["channel"] in ("Call", "WhatsApp", "SMS", "Email") else "General"
        conn.execute(
            """INSERT INTO tasks(id,lead_id,agent_id,title,type,priority,due_at,notes,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (make_id("task"), lid, owner, step["title"], task_type, cfg.get("priority", lead["priority"]),
             due, step["body"], now_iso, now_iso),
        )
        record_activity(conn, lid, owner, "nurture_step", f"{seq['name']} · Task: {step['title']}", at=now_iso)
        return "Executed", f"Created task: {step['title']}", None

    if action == "escalate":
        due = iso_datetime(now_dt + timedelta(hours=int(cfg.get("dueHours", 12))))
        conn.execute(
            """INSERT INTO tasks(id,lead_id,agent_id,title,type,priority,due_at,notes,created_at,updated_at)
               VALUES (?,?,?,?,'Escalation','High',?,?,?,?)""",
            (make_id("task"), lid, owner, step["title"], due, step["body"], now_iso, now_iso),
        )
        create_notification(conn, owner, lid, "nurture", f"Escalation: {lead['name']}", step["title"])
        if cfg.get("notifyAdmins", True):
            for admin in conn.execute("SELECT id FROM users WHERE active=1 AND role='admin' AND id<>?", (owner,)):
                create_notification(conn, admin["id"], lid, "nurture", f"Nurture escalation: {lead['name']}", step["title"])
        record_activity(conn, lid, owner, "nurture_step", f"{seq['name']} · Escalated to agent", at=now_iso)
        return "Executed", "Escalated to assigned agent", None

    if action == "notify":
        create_notification(conn, owner, lid, "nurture", step["title"], step["body"])
        record_activity(conn, lid, owner, "nurture_step", f"{seq['name']} · Notified agent", at=now_iso)
        return "Executed", "Notification sent", None

    if action == "move_to_nurture":
        tag_row = conn.execute("SELECT id FROM tags WHERE name='Long-term Nurture' COLLATE NOCASE").fetchone()
        tag_id = tag_row["id"] if tag_row else make_id("tag")
        if not tag_row:
            conn.execute(
                "INSERT INTO tags(id,name,color,created_by,created_at) VALUES (?,?,?,?,?)",
                (tag_id, "Long-term Nurture", "#6366f1", None, now_iso),
            )
        conn.execute("INSERT OR IGNORE INTO lead_tags(lead_id,tag_id,created_at) VALUES (?,?,?)", (lid, tag_id, now_iso))
        conn.execute("UPDATE leads SET next_action=?, updated_at=? WHERE id=?", ("Long-term nurturing", now_iso, lid))
        record_activity(conn, lid, owner, "nurture_completed",
                        f"{seq['name']} completed — moved to long-term nurturing", at=now_iso)
        return "Executed", "Moved to long-term nurturing", "Completed"

    raise ValueError(f"Unsupported step action: {action}")


def process_nurture(
    *,
    now: datetime | None = None,
    limit: int = 50,
    step_executor: Callable[..., tuple[str, str, str | None]] | None = None,
) -> dict[str, int]:
    """Process due nurture steps durably. Pass ``now`` for deterministic simulated-clock runs."""
    stats = {"processed": 0, "executed": 0, "skipped": 0, "paused": 0, "exited": 0, "completed": 0, "retrying": 0, "failed": 0}
    now_dt = now or utc_now()
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)
    now_iso = iso_datetime(now_dt)
    runner = step_executor or _execute_step_action

    with transaction() as conn:
        from .monitoring import is_subsystem_paused
        if is_subsystem_paused(conn, "nurturing"):
            return stats
        due_rows = conn.execute(
            """SELECT e.*, s.name AS seq_name
               FROM nurture_enrollments e
               JOIN nurture_sequences s ON s.id=e.sequence_id
               LEFT JOIN campaigns c ON c.id=s.campaign_id
               WHERE e.status='Active'
                 AND s.status='Active'
                 AND (s.campaign_id IS NULL OR c.status='Active')
                 AND e.next_due_at IS NOT NULL
                 AND e.next_due_at <= ?
               ORDER BY e.next_due_at ASC, e.id ASC LIMIT ?""",
            (now_iso, max(1, min(limit, 200))),
        ).fetchall()

        for enrollment in due_rows:
            stats["processed"] += 1
            seq = conn.execute("SELECT * FROM nurture_sequences WHERE id=?", (enrollment["sequence_id"],)).fetchone()
            lead = conn.execute(
                """SELECT l.*, coalesce(p.is_won OR p.is_lost, 0) AS closed, coalesce(p.is_won, 0) AS won
                   FROM leads l LEFT JOIN pipeline_stages p ON p.name=l.status WHERE l.id=?""",
                (enrollment["lead_id"],),
            ).fetchone()
            if seq is None or lead is None:
                continue

            # Always enforce current DNC / closed state before executing any step.
            if lead["do_not_contact"]:
                exit_for_lead(conn, lead["id"], status="Cancelled", reason="Opt-out / Do Not Contact", at=now_iso)
                stats["exited"] += 1
                continue
            if lead["closed"]:
                exit_for_lead(conn, lead["id"], status="Exited",
                              reason="Lead converted" if lead["won"] else "Lead closed", at=now_iso)
                stats["exited"] += 1
                continue
            # Keep enrollment ownership synchronized with lead ownership.
            if enrollment["agent_id"] != lead["agent_id"]:
                conn.execute("UPDATE nurture_enrollments SET agent_id=?, updated_at=? WHERE id=?",
                             (lead["agent_id"], now_iso, enrollment["id"]))

            step = conn.execute(
                "SELECT * FROM nurture_steps WHERE sequence_id=? AND step_order=?",
                (seq["id"], enrollment["next_step_order"]),
            ).fetchone()
            if step is None:
                conn.execute(
                    """UPDATE nurture_enrollments
                       SET status='Completed', exit_reason='All steps completed', next_step_order=NULL, next_due_at=NULL, updated_at=?
                       WHERE id=?""",
                    (now_iso, enrollment["id"]),
                )
                stats["completed"] += 1
                continue

            # Idempotency guard: if this step was already executed/skipped before a crash, advance cleanly.
            already_done = conn.execute(
                """SELECT 1 FROM nurture_step_runs
                   WHERE enrollment_id=? AND step_order=? AND status IN ('Executed','Skipped')""",
                (enrollment["id"], step["step_order"]),
            ).fetchone()
            if already_done:
                next_step = conn.execute(
                    "SELECT step_order, delay_hours FROM nurture_steps WHERE sequence_id=? AND step_order>? ORDER BY step_order ASC LIMIT 1",
                    (seq["id"], step["step_order"]),
                ).fetchone()
                if next_step:
                    enrolled_dt = _parse_iso(enrollment["enrolled_at"]) or now_dt
                    conn.execute(
                        """UPDATE nurture_enrollments
                           SET current_step_order=?, next_step_order=?, next_due_at=?, retry_count=0, updated_at=?
                           WHERE id=?""",
                        (step["step_order"], int(next_step["step_order"]),
                         iso_datetime(enrolled_dt + timedelta(hours=int(next_step["delay_hours"]))),
                         now_iso, enrollment["id"]),
                    )
                else:
                    conn.execute(
                        """UPDATE nurture_enrollments
                           SET status='Completed', current_step_order=?, next_step_order=NULL, next_due_at=NULL, retry_count=0, updated_at=?
                           WHERE id=?""",
                        (step["step_order"], now_iso, enrollment["id"]),
                    )
                continue

            attempt = int(enrollment["retry_count"]) + 1
            conn.execute("SAVEPOINT nurture_step")
            try:
                run_status, detail, terminal_status = runner(conn, seq, enrollment, step, lead, now_dt, now_iso)
                conn.execute(
                    """INSERT INTO nurture_step_runs
                       (id,enrollment_id,sequence_id,step_id,step_order,lead_id,status,attempt,detail,executed_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (make_id("srun"), enrollment["id"], seq["id"], step["id"], int(step["step_order"]),
                     lead["id"], run_status, attempt, detail[:300], now_iso),
                )
                if terminal_status == "Paused":
                    next_step = conn.execute(
                        "SELECT step_order, delay_hours FROM nurture_steps WHERE sequence_id=? AND step_order>? ORDER BY step_order ASC LIMIT 1",
                        (seq["id"], step["step_order"]),
                    ).fetchone()
                    enrolled_dt = _parse_iso(enrollment["enrolled_at"]) or now_dt
                    conn.execute(
                        """UPDATE nurture_enrollments
                           SET status='Paused', exit_reason=?, current_step_order=?, next_step_order=?, next_due_at=?,
                               last_step_at=?, retry_count=0, updated_at=?
                           WHERE id=?""",
                        (detail, int(step["step_order"]),
                         int(next_step["step_order"]) if next_step else None,
                         iso_datetime(enrolled_dt + timedelta(hours=int(next_step["delay_hours"]))) if next_step else None,
                         now_iso, now_iso, enrollment["id"]),
                    )
                    stats["paused"] += 1
                elif terminal_status == "Completed":
                    conn.execute(
                        """UPDATE nurture_enrollments
                           SET status='Completed', exit_reason=?, current_step_order=?, next_step_order=NULL, next_due_at=NULL,
                               last_step_at=?, retry_count=0, updated_at=?
                           WHERE id=?""",
                        (detail, int(step["step_order"]), now_iso, now_iso, enrollment["id"]),
                    )
                    stats["completed"] += 1
                else:
                    next_step = conn.execute(
                        "SELECT step_order, delay_hours FROM nurture_steps WHERE sequence_id=? AND step_order>? ORDER BY step_order ASC LIMIT 1",
                        (seq["id"], step["step_order"]),
                    ).fetchone()
                    if next_step:
                        enrolled_dt = _parse_iso(enrollment["enrolled_at"]) or now_dt
                        next_due = iso_datetime(enrolled_dt + timedelta(hours=int(next_step["delay_hours"])))
                        conn.execute(
                            """UPDATE nurture_enrollments
                               SET current_step_order=?, next_step_order=?, next_due_at=?, last_step_at=?, retry_count=0, updated_at=?
                               WHERE id=?""",
                            (int(step["step_order"]), int(next_step["step_order"]), next_due, now_iso, now_iso, enrollment["id"]),
                        )
                    else:
                        conn.execute(
                            """UPDATE nurture_enrollments
                               SET status='Completed', exit_reason='All steps completed', current_step_order=?,
                                   next_step_order=NULL, next_due_at=NULL, last_step_at=?, retry_count=0, updated_at=?
                               WHERE id=?""",
                            (int(step["step_order"]), now_iso, now_iso, enrollment["id"]),
                        )
                        stats["completed"] += 1
                stats["executed" if run_status == "Executed" else "skipped"] += 1
                conn.execute("RELEASE nurture_step")
            except Exception as exc:
                conn.execute("ROLLBACK TO nurture_step")
                conn.execute("RELEASE nurture_step")
                detail = f"{type(exc).__name__}: {str(exc)[:200]}"
                max_retries = int(seq["max_retries"])
                if attempt <= max_retries:
                    retry_at = iso_datetime(now_dt + timedelta(minutes=int(seq["retry_delay_minutes"])))
                    conn.execute(
                        """INSERT INTO nurture_step_runs
                           (id,enrollment_id,sequence_id,step_id,step_order,lead_id,status,attempt,detail,executed_at)
                           VALUES (?,?,?,?,?,?,'Retrying',?,?,?)""",
                        (make_id("srun"), enrollment["id"], seq["id"], step["id"], int(step["step_order"]),
                         lead["id"], attempt, detail, now_iso),
                    )
                    conn.execute(
                        "UPDATE nurture_enrollments SET retry_count=?, next_due_at=?, updated_at=? WHERE id=?",
                        (attempt, retry_at, now_iso, enrollment["id"]),
                    )
                    stats["retrying"] += 1
                else:
                    conn.execute(
                        """INSERT INTO nurture_step_runs
                           (id,enrollment_id,sequence_id,step_id,step_order,lead_id,status,attempt,detail,executed_at)
                           VALUES (?,?,?,?,?,?,'Failed',?,?,?)""",
                        (make_id("srun"), enrollment["id"], seq["id"], step["id"], int(step["step_order"]),
                         lead["id"], attempt, detail, now_iso),
                    )
                    conn.execute(
                        """UPDATE nurture_enrollments
                           SET status='Paused', exit_reason=?, retry_count=?, updated_at=?
                           WHERE id=?""",
                        (f"Step {step['step_order']} failed after {attempt} attempts", attempt, now_iso, enrollment["id"]),
                    )
                    create_notification(conn, lead["agent_id"], lead["id"], "nurture",
                                        "Nurture step failed", f"{seq['name']} paused at step {step['step_order']}: {detail}")
                    stats["failed"] += 1
    return stats


# ---------------------------------------------------------------------------
# HTTP routes & CLI worker
# ---------------------------------------------------------------------------

def _get_visible_enrollment(conn: sqlite3.Connection, enrollment_id: str) -> sqlite3.Row:
    row = conn.execute(
        """SELECT e.*, s.name AS sequence_name, l.name AS lead_name, l.agent_id AS lead_agent_id
           FROM nurture_enrollments e
           JOIN nurture_sequences s ON s.id=e.sequence_id
           JOIN leads l ON l.id=e.lead_id
           WHERE e.id=?""",
        (enrollment_id,),
    ).fetchone()
    user = current_user()
    if row is None or (user["role"] != "admin" and row["lead_agent_id"] != user["id"]):
        raise ApiError("Enrollment not found.", 404)
    return row


def register_nurturing(app) -> None:
    @app.cli.command("nurture-worker")
    def nurture_worker():
        import time as _time
        if not app.config["AUTOMATION_ENABLED"]:
            raise RuntimeError("Set ESTATEIQ_AUTOMATION_ENABLED=1 before starting the nurture worker.")
        while True:
            with app.app_context():
                try:
                    process_nurture()
                except Exception:
                    app.logger.exception("Nurture worker failed")
            _time.sleep(60)

    @app.get("/api/nurture/sequences")
    @require_auth
    def list_sequences():
        conn = get_db()
        rows = conn.execute("SELECT * FROM nurture_sequences ORDER BY created_at DESC, name COLLATE NOCASE").fetchall()
        return jsonify([_serialize_sequence(conn, row) for row in rows])

    @app.post("/api/nurture/sequences")
    @require_auth
    def create_sequence():
        require_admin()
        data = parse_json_object()
        name = clean_text(data.get("name"), "Sequence name", required=True, max_length=120)
        description = clean_text(data.get("description"), "Description", max_length=1000)
        campaign_id = clean_text(data.get("campaignId"), "Campaign ID", max_length=100) or None
        status = enum_value(data.get("status", "Paused"), "Status", SEQUENCE_STATUSES, default="Paused")
        stop_on_reply = 1 if data.get("stopOnReply", True) else 0
        max_retries = parse_integer(data.get("maxRetries", 2), "Max retries", minimum=0, maximum=10, default=2)
        retry_delay = parse_integer(data.get("retryDelayMinutes", 30), "Retry delay minutes", minimum=1, maximum=1440, default=30)
        steps = _validate_steps(data.get("steps"))
        now = iso_datetime()
        seq_id = make_id("seq")
        with transaction() as conn:
            if campaign_id and not conn.execute("SELECT 1 FROM campaigns WHERE id=?", (campaign_id,)).fetchone():
                raise ApiError("Campaign not found.", 404)
            try:
                conn.execute(
                    """INSERT INTO nurture_sequences
                       (id,name,description,campaign_id,status,stop_on_reply,max_retries,retry_delay_minutes,created_by,created_at,updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (seq_id, name, description, campaign_id, status, stop_on_reply, max_retries, retry_delay,
                     current_user()["id"], now, now),
                )
            except sqlite3.IntegrityError:
                raise ApiError(f"Sequence '{name}' already exists.", 409) from None
            _replace_steps(conn, seq_id, steps, now)
            row = conn.execute("SELECT * FROM nurture_sequences WHERE id=?", (seq_id,)).fetchone()
            return jsonify(_serialize_sequence(conn, row)), 201

    @app.patch("/api/nurture/sequences/<seq_id>")
    @require_auth
    def update_sequence(seq_id: str):
        require_admin()
        data = parse_json_object()
        now = iso_datetime()
        with transaction() as conn:
            existing = conn.execute("SELECT * FROM nurture_sequences WHERE id=?", (seq_id,)).fetchone()
            if existing is None:
                raise ApiError("Sequence not found.", 404)
            name = clean_text(data.get("name", existing["name"]), "Sequence name", required=True, max_length=120)
            description = clean_text(data.get("description", existing["description"]), "Description", max_length=1000)
            campaign_id = existing["campaign_id"] if "campaignId" not in data else (clean_text(data.get("campaignId"), "Campaign ID", max_length=100) or None)
            if campaign_id and not conn.execute("SELECT 1 FROM campaigns WHERE id=?", (campaign_id,)).fetchone():
                raise ApiError("Campaign not found.", 404)
            status = enum_value(data.get("status", existing["status"]), "Status", SEQUENCE_STATUSES)
            stop_on_reply = 1 if bool(data.get("stopOnReply", existing["stop_on_reply"])) else 0
            max_retries = parse_integer(data.get("maxRetries", existing["max_retries"]), "Max retries", minimum=0, maximum=10)
            retry_delay = parse_integer(data.get("retryDelayMinutes", existing["retry_delay_minutes"]), "Retry delay minutes", minimum=1, maximum=1440)
            try:
                conn.execute(
                    """UPDATE nurture_sequences
                       SET name=?,description=?,campaign_id=?,status=?,stop_on_reply=?,max_retries=?,retry_delay_minutes=?,updated_at=?
                       WHERE id=?""",
                    (name, description, campaign_id, status, stop_on_reply, max_retries, retry_delay, now, seq_id),
                )
            except sqlite3.IntegrityError:
                raise ApiError(f"Sequence '{name}' already exists.", 409) from None
            if "steps" in data:
                _replace_steps(conn, seq_id, _validate_steps(data.get("steps")), now)
            row = conn.execute("SELECT * FROM nurture_sequences WHERE id=?", (seq_id,)).fetchone()
            return jsonify(_serialize_sequence(conn, row))

    @app.delete("/api/nurture/sequences/<seq_id>")
    @require_auth
    def delete_sequence(seq_id: str):
        require_admin()
        with transaction() as conn:
            if not conn.execute("SELECT 1 FROM nurture_sequences WHERE id=?", (seq_id,)).fetchone():
                raise ApiError("Sequence not found.", 404)
            if conn.execute("SELECT 1 FROM nurture_enrollments WHERE sequence_id=? AND status IN ('Active','Paused')", (seq_id,)).fetchone():
                raise ApiError("Cannot delete a sequence with active or paused enrollments.", 409)
            conn.execute("DELETE FROM nurture_sequences WHERE id=?", (seq_id,))
        return jsonify({"deleted": True})

    @app.post("/api/nurture/sequences/<seq_id>/enroll")
    @require_auth
    def enroll(seq_id: str):
        data = parse_json_object()
        lead_id = clean_text(data.get("leadId"), "Lead ID", required=True, max_length=100)
        with transaction() as conn:
            get_visible_lead(conn, lead_id)
            row = enroll_lead(conn, seq_id, lead_id)
            return jsonify(_serialize_enrollment(conn, row, include_runs=True)), 201

    @app.get("/api/nurture/enrollments")
    @require_auth
    def list_enrollments():
        conn = get_db()
        user = current_user()
        clauses: list[str] = []
        args: list[Any] = []
        if user["role"] != "admin":
            clauses.append("l.agent_id=?")
            args.append(user["id"])
        for param, col in (("leadId", "e.lead_id"), ("sequenceId", "e.sequence_id"), ("status", "e.status")):
            val = request.args.get(param, "").strip()
            if val:
                clauses.append(f"{col}=?")
                args.append(val)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = conn.execute(
            f"""SELECT e.*, s.name AS sequence_name, l.name AS lead_name
                FROM nurture_enrollments e
                JOIN nurture_sequences s ON s.id=e.sequence_id
                JOIN leads l ON l.id=e.lead_id
                {where} ORDER BY e.updated_at DESC, e.id DESC LIMIT 200""",
            args,
        ).fetchall()
        return jsonify([_serialize_enrollment(conn, r) for r in rows])

    @app.get("/api/nurture/enrollments/<enrollment_id>")
    @require_auth
    def get_enrollment(enrollment_id: str):
        conn = get_db()
        row = _get_visible_enrollment(conn, enrollment_id)
        return jsonify(_serialize_enrollment(conn, row, include_runs=True))

    @app.post("/api/nurture/enrollments/<enrollment_id>/pause")
    @require_auth
    def pause_enrollment(enrollment_id: str):
        now = iso_datetime()
        with transaction() as conn:
            row = _get_visible_enrollment(conn, enrollment_id)
            if row["status"] != "Active":
                raise ApiError("Only active enrollments can be paused.", 409)
            conn.execute("UPDATE nurture_enrollments SET status='Paused', exit_reason='Paused manually', updated_at=? WHERE id=?", (now, enrollment_id))
            record_activity(conn, row["lead_id"], current_user()["id"], "nurture_paused", f"{row['sequence_name']} paused manually", at=now)
            updated = _get_visible_enrollment(conn, enrollment_id)
            return jsonify(_serialize_enrollment(conn, updated, include_runs=True))

    @app.post("/api/nurture/enrollments/<enrollment_id>/resume")
    @require_auth
    def resume_enrollment(enrollment_id: str):
        now = iso_datetime()
        with transaction() as conn:
            row = _get_visible_enrollment(conn, enrollment_id)
            if row["status"] != "Paused":
                raise ApiError("Only paused enrollments can be resumed.", 409)
            lead = conn.execute(
                """SELECT l.*, coalesce(p.is_won OR p.is_lost, 0) AS closed
                   FROM leads l LEFT JOIN pipeline_stages p ON p.name=l.status WHERE l.id=?""",
                (row["lead_id"],),
            ).fetchone()
            if lead["do_not_contact"]:
                raise ApiError("Cannot resume for a Do Not Contact lead.", 403)
            if lead["closed"]:
                raise ApiError("Cannot resume for a closed lead.", 409)
            if not row["next_step_order"]:
                raise ApiError("No remaining steps to resume.", 409)
            conn.execute(
                "UPDATE nurture_enrollments SET status='Active', exit_reason='', retry_count=0, next_due_at=?, updated_at=? WHERE id=?",
                (now, now, enrollment_id),
            )
            record_activity(conn, row["lead_id"], current_user()["id"], "nurture_resumed", f"{row['sequence_name']} resumed", at=now)
            updated = _get_visible_enrollment(conn, enrollment_id)
            return jsonify(_serialize_enrollment(conn, updated, include_runs=True))

    @app.post("/api/nurture/enrollments/<enrollment_id>/exit")
    @require_auth
    def exit_enrollment(enrollment_id: str):
        data = parse_json_object() if request.get_data() else {}
        reason = clean_text(data.get("reason", "Exited manually"), "Reason", max_length=200, default="Exited manually")
        now = iso_datetime()
        with transaction() as conn:
            row = _get_visible_enrollment(conn, enrollment_id)
            if row["status"] not in ("Active", "Paused"):
                raise ApiError("Enrollment is already finished.", 409)
            conn.execute(
                """UPDATE nurture_enrollments
                   SET status='Exited', exit_reason=?, next_step_order=NULL, next_due_at=NULL, updated_at=?
                   WHERE id=?""",
                (reason, now, enrollment_id),
            )
            record_activity(conn, row["lead_id"], current_user()["id"], "nurture_exited", f"{row['sequence_name']} exited — {reason}", at=now)
            updated = _get_visible_enrollment(conn, enrollment_id)
            return jsonify(_serialize_enrollment(conn, updated, include_runs=True))

    @app.post("/api/nurture/process")
    @require_auth
    def trigger_process_nurture():
        require_admin()
        data = parse_json_object() if request.get_data() else {}
        sim_now = None
        if current_app.testing and data.get("now"):
            sim_now = _parse_iso(str(data["now"]))
        return jsonify(process_nurture(now=sim_now))
