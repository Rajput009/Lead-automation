"""Phase 5.3: controlled automatic messaging with templates, guardrails, queue and reconciliation.

All outbound submissions reuse Phase 2's ``prepare_send`` / ``set_status`` / provider adapters.
Automatic sending stays off unless ALL three gates permit it:
  1. ``ESTATEIQ_AUTOMATION_ENABLED=1`` (app.config["AUTOMATION_ENABLED"])
  2. ``ESTATEIQ_AUTO_MESSAGING_ENABLED=1`` (app.config["AUTO_MESSAGING_ENABLED"])
  3. ``auto_message_settings.kill_switch == 0`` (admin DB emergency stop, default 1)
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import sqlite3
import urllib.error
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import current_app, jsonify, request

from .app import (ApiError, clean_text, create_notification, enum_value, iso_datetime,
                  make_id, parse_integer, parse_json_object, record_activity, utc_now)
from .auth_routes import current_user, require_admin, require_auth
from .channels.base import destination
from .crm_routes import require_consent
from .db import get_db
from .messaging import communication, prepare_send, set_status, transaction

AUTO_CHANNELS = ("WhatsApp", "SMS", "Email")
AUTO_MODES = ("approval", "automatic")
QUEUE_STATUSES = (
    "PendingApproval",
    "Queued",
    "Deferred",
    "Processing",
    "Sent",
    "Cancelled",
    "NeedsReconciliation",
    "Failed",
)
ACTIVE_QUEUE_STATUSES = ("PendingApproval", "Queued", "Deferred")
COUNTED_QUEUE_STATUSES = ("Processing", "Sent", "NeedsReconciliation")

ALLOWED_TEMPLATE_VARS = (
    "name",
    "location",
    "property_type",
    "property_title",
    "budget",
    "agent_name",
    "agent_phone",
    "status",
)
_VAR_PATTERN = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")
_LOOSE_BRACE_PATTERN = re.compile(r"[{}]")
_TASK_TYPES = {"Call", "WhatsApp", "SMS", "Email", "Meeting", "Site Visit", "Document", "Escalation", "General"}
_FOLLOWUP_TYPES = {"Call", "WhatsApp", "Email"}


def _zone(tz_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, KeyError, ValueError) as exc:
        raise ApiError("Invalid timezone identifier.") from exc


def validate_template_text(text: str, field_name: str = "Template") -> tuple[list[str], str]:
    """Validate placeholders strictly against ALLOWED_TEMPLATE_VARS."""
    if not isinstance(text, str):
        return [], f"Invalid {field_name.lower()}"
    used: list[str] = []
    pos = 0
    for match in _VAR_PATTERN.finditer(text):
        gap = text[pos:match.start()]
        if _LOOSE_BRACE_PATTERN.search(gap):
            return [], f"Invalid template variable in {field_name.lower()}"
        var = match.group(1)
        if var not in ALLOWED_TEMPLATE_VARS:
            return [], f"Invalid template variable: {var}"
        if var not in used:
            used.append(var)
        pos = match.end()
    if _LOOSE_BRACE_PATTERN.search(text[pos:]):
        return [], f"Invalid template variable in {field_name.lower()}"
    return used, ""


def extract_variables(subject: str, body: str) -> tuple[list[str], str]:
    subj_vars, err = validate_template_text(subject or "", "Subject")
    if err:
        return [], err
    body_vars, err = validate_template_text(body or "", "Body")
    if err:
        return [], err
    merged = list(dict.fromkeys([*subj_vars, *body_vars]))
    return merged, ""


def _lead_context(conn: sqlite3.Connection, lead: sqlite3.Row | dict[str, Any]) -> dict[str, str]:
    agent_id = lead["agent_id"]
    agent = conn.execute("SELECT name, phone FROM users WHERE id=?", (agent_id,)).fetchone() if agent_id else None
    budget_max = lead["budget_max"]
    budget_text = ""
    if budget_max is not None and budget_max > 0:
        if budget_max >= 10_000_000:
            value = budget_max / 10_000_000
            budget_text = f"PKR {value:g} crore"
        elif budget_max >= 100_000:
            value = budget_max / 100_000
            budget_text = f"PKR {value:g} lakh"
        else:
            budget_text = f"PKR {budget_max:,.0f}"
    return {
        "name": (lead["name"] or "").strip(),
        "location": (lead["location"] or "").strip(),
        "property_type": (lead["property_type"] or "").strip(),
        "property_title": (lead["property_title"] or "").strip(),
        "budget": budget_text,
        "agent_name": (agent["name"] if agent else "").strip(),
        "agent_phone": (agent["phone"] if agent else "").strip(),
        "status": (lead["status"] or "").strip(),
    }


def render_template(conn: sqlite3.Connection, template: sqlite3.Row, lead: sqlite3.Row | dict[str, Any]) -> tuple[str, str, str]:
    """Return ``(subject, body, error)``. Never returns unresolved or blank variables."""
    subject = template["subject"] or ""
    body = template["body"] or ""
    if not body.strip():
        return "", "", "Template body is empty"
    used, err = extract_variables(subject, body)
    if err:
        return "", "", err
    context = _lead_context(conn, lead)
    missing = [var for var in used if not context.get(var)]
    if missing:
        return "", "", f"Missing template variable: {missing[0]}"

    def _sub(match: re.Match[str]) -> str:
        return context[match.group(1)]

    rendered_subject = _VAR_PATTERN.sub(_sub, subject).strip()
    rendered_body = _VAR_PATTERN.sub(_sub, body).strip()
    if template["channel"] == "Email" and any(ch in rendered_subject for ch in "\r\n"):
        return "", "", "Email subject must be single-line"
    return rendered_subject, rendered_body, ""


def serialize_template(row: sqlite3.Row) -> dict[str, Any]:
    variables, err = extract_variables(row["subject"], row["body"])
    return {
        "id": row["id"],
        "name": row["name"],
        "channel": row["channel"],
        "subject": row["subject"],
        "body": row["body"],
        "isApproved": bool(row["is_approved"]),
        "variables": variables,
        "validationError": err,
        "createdBy": row["created_by"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def get_settings(conn: sqlite3.Connection) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM auto_message_settings WHERE id='default'").fetchone()
    if row is None:
        now = iso_datetime()
        conn.execute(
            """INSERT OR IGNORE INTO auto_message_settings
               (id,kill_switch,mode,quiet_start_hour,quiet_end_hour,timezone,daily_limit,per_lead_daily_limit,updated_by,updated_at)
               VALUES ('default',1,'approval',21,8,'Asia/Karachi',50,2,NULL,?)""",
            (now,),
        )
        row = conn.execute("SELECT * FROM auto_message_settings WHERE id='default'").fetchone()
    return row


def _day_bounds_utc(now: datetime, tz_name: str) -> tuple[str, str, datetime]:
    tz = _zone(tz_name)
    local = now.astimezone(tz)
    start_local = local.replace(hour=0, minute=0, second=0, microsecond=0)
    end_local = start_local + timedelta(days=1)
    return (
        iso_datetime(start_local.astimezone(timezone.utc)),
        iso_datetime(end_local.astimezone(timezone.utc)),
        end_local.astimezone(timezone.utc),
    )


def _is_quiet_hours(now: datetime, settings: sqlite3.Row) -> tuple[bool, datetime]:
    start = int(settings["quiet_start_hour"])
    end = int(settings["quiet_end_hour"])
    if start == end:
        return False, now
    tz = _zone(settings["timezone"])
    local = now.astimezone(tz)
    hour = local.hour
    if start > end:
        # Overnight window (e.g. 21 -> 8)
        in_quiet = hour >= start or hour < end
        if not in_quiet:
            return False, now
        open_local = local.replace(hour=end, minute=0, second=0, microsecond=0)
        if hour >= start:
            open_local += timedelta(days=1)
        return True, open_local.astimezone(timezone.utc)
    # Daytime window (e.g. 9 -> 17)
    in_quiet = start <= hour < end
    if not in_quiet:
        return False, now
    open_local = local.replace(hour=end, minute=0, second=0, microsecond=0)
    return True, open_local.astimezone(timezone.utc)


def _next_open_after(dt: datetime, settings: sqlite3.Row) -> datetime:
    quiet, open_dt = _is_quiet_hours(dt, settings)
    return open_dt if quiet else dt


def _daily_usage(conn: sqlite3.Connection, now: datetime, settings: sqlite3.Row, lead_id: str | None = None) -> tuple[int, int]:
    start_utc, end_utc, _ = _day_bounds_utc(now, settings["timezone"])
    placeholders = ",".join("?" for _ in COUNTED_QUEUE_STATUSES)
    global_count = conn.execute(
        f"""SELECT COUNT(*) FROM auto_message_queue
            WHERE status IN ({placeholders}) AND claimed_at >= ? AND claimed_at < ?""",
        (*COUNTED_QUEUE_STATUSES, start_utc, end_utc),
    ).fetchone()[0]
    lead_count = 0
    if lead_id:
        lead_count = conn.execute(
            f"""SELECT COUNT(*) FROM auto_message_queue
                WHERE lead_id=? AND status IN ({placeholders}) AND claimed_at >= ? AND claimed_at < ?""",
            (lead_id, *COUNTED_QUEUE_STATUSES, start_utc, end_utc),
        ).fetchone()[0]
    return int(global_count), int(lead_count)


def serialize_settings(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    now = utc_now()
    global_used, _ = _daily_usage(conn, now, row)
    quiet_now, next_open = _is_quiet_hours(now, row)
    automation_enabled = bool(current_app.config.get("AUTOMATION_ENABLED"))
    auto_msg_enabled = bool(current_app.config.get("AUTO_MESSAGING_ENABLED"))
    effective_auto = bool(automation_enabled and auto_msg_enabled and not row["kill_switch"] and row["mode"] == "automatic")
    return {
        "killSwitch": bool(row["kill_switch"]),
        "mode": row["mode"],
        "quietStartHour": int(row["quiet_start_hour"]),
        "quietEndHour": int(row["quiet_end_hour"]),
        "timezone": row["timezone"],
        "dailyLimit": int(row["daily_limit"]),
        "perLeadDailyLimit": int(row["per_lead_daily_limit"]),
        "automationEnabled": automation_enabled,
        "autoMessagingEnabled": auto_msg_enabled,
        "effectiveAutomaticEnabled": effective_auto,
        "quietHoursActive": quiet_now,
        "nextAllowedAt": iso_datetime(next_open) if quiet_now else iso_datetime(now),
        "usage": {
            "todayGlobal": global_used,
            "dailyLimit": int(row["daily_limit"]),
            "perLeadDailyLimit": int(row["per_lead_daily_limit"]),
        },
        "allowedVariables": list(ALLOWED_TEMPLATE_VARS),
        "updatedBy": row["updated_by"],
        "updatedAt": row["updated_at"],
    }


def serialize_queue_item(row: sqlite3.Row) -> dict[str, Any]:
    try:
        next_action = json.loads(row["next_action_json"] or "{}")
    except (ValueError, TypeError):
        next_action = {}
    keys = row.keys()
    return {
        "id": row["id"],
        "ruleId": row["rule_id"],
        "workflowId": row["workflow_id"] if "workflow_id" in keys else None,
        "leadId": row["lead_id"],
        "leadName": row["lead_name"] if "lead_name" in keys else "",
        "agentId": row["agent_id"],
        "templateId": row["template_id"],
        "templateName": row["template_name"] if "template_name" in keys else "",
        "channel": row["channel"],
        "recipient": row["recipient"] if "recipient" in keys else "",
        "mode": row["mode"],
        "subject": row["subject"],
        "body": row["body"],
        "communicationId": row["communication_id"],
        "communicationStatus": row["communication_status"] if "communication_status" in keys else None,
        "providerMessageId": row["provider_message_id"] if "provider_message_id" in keys else "",
        "status": row["status"],
        "reason": row["reason"],
        "scheduledAt": row["scheduled_at"],
        "claimedBy": row["claimed_by"],
        "claimedAt": row["claimed_at"],
        "attempts": int(row["attempts"]),
        "nextAction": next_action,
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def validate_send_action(action: dict[str, Any]) -> str:
    """Validate the ``send_message`` action payload inside an automation rule."""
    channel = action.get("channel")
    if channel not in AUTO_CHANNELS:
        return "Choose WhatsApp, SMS or Email"
    tpl_id = action.get("templateId")
    if not isinstance(tpl_id, str) or not tpl_id.strip():
        return "Select an approved message template"
    mode = action.get("mode", "approval")
    if mode not in AUTO_MODES:
        return "Mode must be approval or automatic"
    next_act = action.get("nextAction")
    if next_act is not None:
        if not isinstance(next_act, dict):
            return "Invalid nextAction"
        if next_act:
            kind = next_act.get("action")
            if kind not in ("create_followup", "create_task"):
                return "Unsupported nextAction"
            due_hours = next_act.get("dueHours", 24)
            if type(due_hours) is not int or not 1 <= due_hours <= 8760:
                return "Invalid nextAction deadline"
            if kind == "create_followup" and next_act.get("type", "Call") not in _FOLLOWUP_TYPES:
                return "Invalid nextAction follow-up type"
            if kind == "create_task" and next_act.get("taskType", "General") not in _TASK_TYPES:
                return "Invalid nextAction task type"
    return ""


def check_template_for_rule(conn: sqlite3.Connection, action: dict[str, Any]) -> tuple[sqlite3.Row | None, str]:
    tpl_id = (action.get("templateId") or "").strip()
    row = conn.execute("SELECT * FROM message_templates WHERE id=?", (tpl_id,)).fetchone()
    if row is None:
        return None, "Template not found"
    if not row["is_approved"]:
        return None, "Template not approved"
    if row["channel"] != action.get("channel"):
        return None, "Template channel mismatch"
    _, err = extract_variables(row["subject"], row["body"])
    if err:
        return None, err
    return row, ""


def _effective_mode(rule_action: dict[str, Any], settings: sqlite3.Row) -> str:
    # Global approval mode always wins over a rule asking for automatic mode.
    if settings["mode"] == "approval":
        return "approval"
    return "approval" if rule_action.get("mode", "approval") == "approval" else "automatic"


def _check_delivery_window_and_limits(conn: sqlite3.Connection, lead_id: str, settings: sqlite3.Row, now: datetime) -> tuple[str, datetime]:
    quiet, open_dt = _is_quiet_hours(now, settings)
    if quiet:
        return "Quiet hours", open_dt
    global_used, lead_used = _daily_usage(conn, now, settings, lead_id)
    _, _, next_day_utc = _day_bounds_utc(now, settings["timezone"])
    if global_used >= int(settings["daily_limit"]):
        return "Daily limit reached", _next_open_after(next_day_utc, settings)
    if lead_used >= int(settings["per_lead_daily_limit"]):
        return "Per-lead daily limit reached", _next_open_after(next_day_utc, settings)
    return "", now


def _consent_granted(conn: sqlite3.Connection, lead_id: str, channel: str) -> bool:
    row = conn.execute(
        """SELECT status FROM contact_consents WHERE lead_id=? AND channel=?
           ORDER BY recorded_at DESC, rowid DESC LIMIT 1""",
        (lead_id, channel),
    ).fetchone()
    return bool(row and row["status"] == "Granted")


def check_lead_message_eligibility(
    conn: sqlite3.Connection,
    rule: dict[str, Any],
    lead: sqlite3.Row,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Read-only check shared by dry-run previews and real enqueueing."""
    now = now or utc_now()
    action = rule["action"]
    channel = action.get("channel")
    if lead["do_not_contact"]:
        return {"ok": False, "outcome": "skip", "reason": "Contact blocked"}
    if lead["closed"]:
        return {"ok": False, "outcome": "skip", "reason": "Lead closed"}
    if not _consent_granted(conn, lead["id"], channel):
        return {"ok": False, "outcome": "skip", "reason": f"Missing {channel} consent"}
    address = lead["email" if channel == "Email" else "phone"]
    try:
        normalized_recipient = destination(channel, address)
    except ValueError:
        return {"ok": False, "outcome": "skip", "reason": "Invalid destination"}
    template, tpl_err = check_template_for_rule(conn, action)
    if tpl_err:
        return {"ok": False, "outcome": "skip", "reason": tpl_err}
    subject, body, render_err = render_template(conn, template, lead)
    if render_err:
        return {"ok": False, "outcome": "skip", "reason": render_err}
    from .monitoring import is_subsystem_paused
    if is_subsystem_paused(conn, "auto_messaging"):
        return {"ok": False, "outcome": "skip", "reason": "Automation paused"}
    settings = get_settings(conn)
    mode = _effective_mode(action, settings)
    if mode == "approval":
        return {
            "ok": True,
            "outcome": "PendingApproval",
            "reason": "Requires human approval",
            "mode": mode,
            "recipient": normalized_recipient,
            "template": template,
            "subject": subject,
            "body": body,
            "scheduledAt": iso_datetime(now),
        }
    if settings["kill_switch"] or not current_app.config.get("AUTO_MESSAGING_ENABLED"):
        return {"ok": False, "outcome": "skip", "reason": "Kill switch active"}
    adapter = current_app.extensions["channels"].get(channel)
    if not adapter:
        return {"ok": False, "outcome": "skip", "reason": f"{channel} provider unavailable"}
    defer_reason, scheduled_dt = _check_delivery_window_and_limits(conn, lead["id"], settings, now)
    if defer_reason:
        return {
            "ok": True,
            "outcome": "Deferred",
            "reason": defer_reason,
            "mode": mode,
            "recipient": normalized_recipient,
            "template": template,
            "subject": subject,
            "body": body,
            "scheduledAt": iso_datetime(scheduled_dt),
        }
    return {
        "ok": True,
        "outcome": "Queued",
        "reason": "",
        "mode": mode,
        "recipient": normalized_recipient,
        "template": template,
        "subject": subject,
        "body": body,
        "scheduledAt": iso_datetime(now),
    }


def _dedupe_key(rule: dict[str, Any], lead: sqlite3.Row, event_ref: str | None) -> str:
    ref = event_ref or (lead["status"] if rule["triggerType"] == "stage_changed" else lead["id"])
    raw = "|".join((str(rule["id"] or "system"), lead["id"], rule["triggerType"], str(ref)))
    return "msg_" + hashlib.sha256(raw.encode()).hexdigest()


def enqueue_for_rule(
    conn: sqlite3.Connection,
    rule: dict[str, Any],
    lead: sqlite3.Row,
    *,
    event_ref: str | None = None,
    workflow_id: str | None = None,
    delay_hours: int = 0,
) -> tuple[str, str]:
    """Evaluate and enqueue a ``send_message`` rule or workflow inside the caller's transaction.

    Returns ``(status, detail)`` for ``automation_runs``: ``('Executed'|'Queued'|'Skipped', detail)``.
    """
    dedupe = _dedupe_key(rule, lead, event_ref)
    if conn.execute("SELECT 1 FROM auto_message_queue WHERE dedupe_key=?", (dedupe,)).fetchone():
        return "Skipped", "Duplicate event"
    now_dt = utc_now()
    check = check_lead_message_eligibility(conn, rule, lead, now=now_dt)
    if not check["ok"]:
        return "Skipped", check["reason"]
    now = iso_datetime(now_dt)
    item_id = make_id("amsg")
    action = rule["action"]
    next_action = action.get("nextAction") or {}
    scheduled_at = check["scheduledAt"]
    if delay_hours and int(delay_hours) > 0:
        delayed_iso = iso_datetime(now_dt + timedelta(hours=int(delay_hours)))
        if delayed_iso > scheduled_at:
            scheduled_at = delayed_iso
    db_rule_id = None if workflow_id else rule["id"]
    conn.execute(
        """INSERT INTO auto_message_queue
           (id,dedupe_key,rule_id,workflow_id,lead_id,agent_id,template_id,channel,recipient,mode,subject,body,
            status,reason,scheduled_at,next_action_json,created_at,updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            item_id,
            dedupe,
            db_rule_id,
            workflow_id,
            lead["id"],
            lead["agent_id"],
            check["template"]["id"],
            action["channel"],
            check.get("recipient", ""),
            check["mode"],
            check["subject"],
            check["body"],
            check["outcome"],
            check["reason"],
            scheduled_at,
            json.dumps(next_action, ensure_ascii=False),
            now,
            now,
        ),
    )
    detail = f"{action['channel']} {check['outcome'].lower()}" + (f" ({check['reason']})" if check["reason"] else "")
    record_activity(conn, lead["id"], lead["agent_id"], "automation_message_queued", f"{rule['name']} · {detail}", at=now)
    return "Queued", detail


def cancel_pending_for_lead(conn: sqlite3.Connection, lead_id: str, *, channel: str | None = None, reason: str = "Consent revoked") -> int:
    """Cancel any unsent automated messages for a lead when consent changes, DNC flips, or lead closes."""
    now = iso_datetime()
    placeholders = ",".join("?" for _ in ACTIVE_QUEUE_STATUSES)
    params: list[Any] = [reason, now, lead_id, *ACTIVE_QUEUE_STATUSES]
    channel_clause = ""
    if channel:
        channel_clause = " AND channel=?"
        params.append(channel)
    cur = conn.execute(
        f"""UPDATE auto_message_queue SET status='Cancelled', reason=?, updated_at=?
            WHERE lead_id=? AND status IN ({placeholders}){channel_clause}""",
        params,
    )
    return int(cur.rowcount)


def cancel_pending_for_rule(conn: sqlite3.Connection, rule_id: str, *, reason: str = "Automation rule deactivated") -> int:
    now = iso_datetime()
    placeholders = ",".join("?" for _ in ACTIVE_QUEUE_STATUSES)
    cur = conn.execute(
        f"""UPDATE auto_message_queue SET status='Cancelled', reason=?, updated_at=?
            WHERE rule_id=? AND status IN ({placeholders})""",
        (reason, now, rule_id, *ACTIVE_QUEUE_STATUSES),
    )
    return int(cur.rowcount)


def cancel_pending_for_workflow(conn: sqlite3.Connection, workflow_id: str, *, reason: str = "Workflow deactivated") -> int:
    now = iso_datetime()
    placeholders = ",".join("?" for _ in ACTIVE_QUEUE_STATUSES)
    cur = conn.execute(
        f"""UPDATE auto_message_queue SET status='Cancelled', reason=?, updated_at=?
            WHERE workflow_id=? AND status IN ({placeholders})""",
        (reason, now, workflow_id, *ACTIVE_QUEUE_STATUSES),
    )
    return int(cur.rowcount)


def cancel_pending_for_template(conn: sqlite3.Connection, template_id: str, *, reason: str = "Template updated — re-queue required") -> int:
    now = iso_datetime()
    placeholders = ",".join("?" for _ in ACTIVE_QUEUE_STATUSES)
    cur = conn.execute(
        f"""UPDATE auto_message_queue SET status='Cancelled', reason=?, updated_at=?
            WHERE template_id=? AND status IN ({placeholders})""",
        (reason, now, template_id, *ACTIVE_QUEUE_STATUSES),
    )
    return int(cur.rowcount)


def demote_automatic_to_approval(
    conn: sqlite3.Connection,
    *,
    rule_id: str | None = None,
    reason: str = "Approval mode enabled — review before sending",
) -> int:
    now = iso_datetime()
    if rule_id:
        cur = conn.execute(
            """UPDATE auto_message_queue SET status='PendingApproval', mode='approval', reason=?, updated_at=?
               WHERE rule_id=? AND status IN ('Queued','Deferred') AND mode='automatic'""",
            (reason, now, rule_id),
        )
    else:
        cur = conn.execute(
            """UPDATE auto_message_queue SET status='PendingApproval', mode='approval', reason=?, updated_at=?
               WHERE status IN ('Queued','Deferred') AND mode='automatic'""",
            (reason, now),
        )
    return int(cur.rowcount)


def _execute_next_action(conn: sqlite3.Connection, item: sqlite3.Row, lead: sqlite3.Row, now: str) -> None:
    try:
        next_act = json.loads(item["next_action_json"] or "{}")
    except (ValueError, TypeError):
        return
    if not next_act or not isinstance(next_act, dict):
        return
    kind = next_act.get("action")
    lid, owner = lead["id"], lead["agent_id"]
    due = iso_datetime(utc_now() + timedelta(hours=next_act.get("dueHours", 24)))
    title = next_act.get("title") or f"Follow up after automated {item['channel']}"
    if kind == "create_followup":
        conn.execute(
            """INSERT INTO followups(id,lead_id,agent_id,type,due_at,status,notes,created_at)
               VALUES (?,?,?,?,?,'Pending',?,?)""",
            (make_id("fu"), lid, owner, next_act.get("type", "Call"), due, next_act.get("body", title), now),
        )
    elif kind == "create_task":
        conn.execute(
            """INSERT INTO tasks(id,lead_id,agent_id,title,type,priority,due_at,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (make_id("task"), lid, owner, title, next_act.get("taskType", "General"), lead["priority"], due, now, now),
        )
    record_activity(conn, lid, owner, "automation", f"Scheduled next action: {kind}", at=now)


def _log_run(conn: sqlite3.Connection, rule_id: str | None, lead_id: str, status: str, detail: str, now: str) -> None:
    conn.execute(
        "INSERT INTO automation_runs(id,rule_id,lead_id,status,detail,created_at) VALUES (?,?,?,?,?,?)",
        (make_id("run"), rule_id, lead_id, status, detail[:300], now),
    )


def _is_ambiguous_provider_error(exc: Exception) -> bool:
    """Return True when the provider may have accepted the message (timeout/network/5xx)."""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code >= 500 or exc.code == 408
    if isinstance(exc, (TimeoutError, socket.timeout, ConnectionError, urllib.error.URLError, OSError)):
        return True
    if isinstance(exc, ValueError):
        return False
    return True


def _record_terminal(conn: sqlite3.Connection, item_id: str, status: str, reason: str, run_status: str, activity_type: str, now: str) -> None:
    item = conn.execute("SELECT * FROM auto_message_queue WHERE id=?", (item_id,)).fetchone()
    if item is None:
        return
    conn.execute(
        "UPDATE auto_message_queue SET status=?, reason=?, updated_at=? WHERE id=?",
        (status, reason[:300], now, item_id),
    )
    _log_run(conn, item["rule_id"], item["lead_id"], run_status, reason, now)
    record_activity(conn, item["lead_id"], item["agent_id"], activity_type, f"{item['channel']} · {reason}", at=now)


def _claim_and_dispatch_one(item_id: str, worker_id: str, *, allow_approval_mode: bool = False) -> str:
    """Claim one queue item atomically, commit before network I/O, send through Phase 2, record result.

    Returns one of: ``'sent'``, ``'deferred'``, ``'cancelled'``, ``'failed'``,
    ``'needs_reconciliation'``, ``'skipped'``.
    """
    now_dt = utc_now()
    now = iso_datetime(now_dt)
    message = None
    adapter = None
    comm_id = None

    with transaction() as conn:
        from .monitoring import is_subsystem_paused
        if is_subsystem_paused(conn, "auto_messaging"):
            return "skipped"
        settings = get_settings(conn)
        if settings["kill_switch"]:
            return "skipped"
        if not allow_approval_mode and (
            not current_app.config.get("AUTOMATION_ENABLED")
            or not current_app.config.get("AUTO_MESSAGING_ENABLED")
        ):
            return "skipped"

        item = conn.execute("SELECT * FROM auto_message_queue WHERE id=?", (item_id,)).fetchone()
        if item is None or item["status"] not in ("Queued", "Deferred") or item["scheduled_at"] > now:
            return "skipped"

        # Switching to approval mode must hold back previously queued automatic items.
        if not allow_approval_mode and settings["mode"] == "approval" and item["mode"] == "automatic":
            conn.execute(
                """UPDATE auto_message_queue
                   SET status='PendingApproval', mode='approval',
                       reason='Switched to approval mode — requires human approval', updated_at=?
                   WHERE id=? AND status IN ('Queued','Deferred')""",
                (now, item_id),
            )
            return "skipped"

        # Deactivated rules or workflows must stop their queued messages.
        if item["rule_id"]:
            rule_row = conn.execute("SELECT is_active, action_json FROM automation_rules WHERE id=?", (item["rule_id"],)).fetchone()
            if rule_row is None or not rule_row["is_active"]:
                _record_terminal(conn, item_id, "Cancelled", "Automation rule deactivated", "Skipped", "automation_message_cancelled", now)
                return "cancelled"
            if not allow_approval_mode and item["mode"] == "automatic":
                try:
                    rule_act = json.loads(rule_row["action_json"] or "{}")
                except (ValueError, TypeError):
                    rule_act = {}
                if rule_act.get("mode", "approval") == "approval":
                    conn.execute(
                        """UPDATE auto_message_queue
                           SET status='PendingApproval', mode='approval',
                               reason='Rule switched to approval mode — requires human approval', updated_at=?
                           WHERE id=? AND status IN ('Queued','Deferred')""",
                        (now, item_id),
                    )
                    return "skipped"
        if "workflow_id" in item.keys() and item["workflow_id"]:
            wf_row = conn.execute("SELECT is_active FROM workflows WHERE id=?", (item["workflow_id"],)).fetchone()
            if wf_row is None or not wf_row["is_active"]:
                _record_terminal(conn, item_id, "Cancelled", "Workflow deactivated", "Skipped", "automation_message_cancelled", now)
                return "cancelled"

        lead = conn.execute(
            """SELECT l.*, coalesce(p.is_won OR p.is_lost, 0) AS closed
               FROM leads l LEFT JOIN pipeline_stages p ON p.name=l.status WHERE l.id=?""",
            (item["lead_id"],),
        ).fetchone()
        if lead is None:
            return "skipped"

        # Re-verify every safety gate at claim time.
        if lead["do_not_contact"]:
            _record_terminal(conn, item_id, "Cancelled", "Contact blocked", "Skipped", "automation_message_cancelled", now)
            return "cancelled"
        if lead["closed"]:
            _record_terminal(conn, item_id, "Cancelled", "Lead closed", "Skipped", "automation_message_cancelled", now)
            return "cancelled"
        try:
            require_consent(conn, lead["id"], item["channel"])
        except ApiError:
            _record_terminal(conn, item_id, "Cancelled", f"Consent missing or revoked for {item['channel']}", "Skipped", "automation_message_cancelled", now)
            return "cancelled"

        # Bind queued messages to the exact approved recipient destination.
        queued_recipient = item["recipient"] if "recipient" in item.keys() else ""
        if queued_recipient:
            current_address = lead["email" if item["channel"] == "Email" else "phone"]
            try:
                current_norm = destination(item["channel"], current_address)
                queued_norm = destination(item["channel"], queued_recipient)
            except ValueError:
                current_norm = queued_norm = None
            if not current_norm or current_norm != queued_norm:
                _record_terminal(conn, item_id, "Cancelled", "Recipient changed since queued — re-approval required", "Skipped", "automation_message_cancelled", now)
                return "cancelled"

        if item["template_id"]:
            tpl = conn.execute("SELECT * FROM message_templates WHERE id=?", (item["template_id"],)).fetchone()
            if tpl is None or not tpl["is_approved"]:
                _record_terminal(conn, item_id, "Cancelled", "Template unavailable or unapproved", "Skipped", "automation_message_cancelled", now)
                return "cancelled"
            if tpl["channel"] != item["channel"]:
                _record_terminal(conn, item_id, "Cancelled", "Template channel changed since queued", "Skipped", "automation_message_cancelled", now)
                return "cancelled"
            fresh_subject, fresh_body, render_err = render_template(conn, tpl, lead)
            if render_err:
                _record_terminal(conn, item_id, "Cancelled", render_err, "Skipped", "automation_message_cancelled", now)
                return "cancelled"
            if fresh_subject != item["subject"] or fresh_body != item["body"]:
                _record_terminal(conn, item_id, "Cancelled", "Template updated since queued — outdated content blocked", "Skipped", "automation_message_cancelled", now)
                return "cancelled"

        defer_reason, scheduled_dt = _check_delivery_window_and_limits(conn, lead["id"], settings, now_dt)
        if defer_reason:
            conn.execute(
                "UPDATE auto_message_queue SET status='Deferred', reason=?, scheduled_at=?, updated_at=? WHERE id=? AND status IN ('Queued','Deferred')",
                (defer_reason, iso_datetime(scheduled_dt), now, item_id),
            )
            return "deferred"

        # Atomic claim guarantees at most one worker ever dispatches this item.
        cur = conn.execute(
            """UPDATE auto_message_queue
               SET status='Processing', claimed_by=?, claimed_at=?, attempts=attempts+1, reason='', updated_at=?
               WHERE id=? AND status IN ('Queued','Deferred') AND scheduled_at <= ?""",
            (worker_id, now, now, item_id, now),
        )
        if cur.rowcount != 1:
            return "skipped"

        # Create the Phase 2 Draft communication and claim it with Phase 2's shared gate.
        comm_id = make_id("comm")
        actor_id = lead["agent_id"]
        conn.execute(
            """INSERT INTO communications
               (id,lead_id,agent_id,channel,direction,status,subject,body,occurred_at,created_at,updated_at)
               VALUES (?,?,?,?,'Outbound','Draft',?,?,?,?,?)""",
            (comm_id, lead["id"], actor_id, item["channel"], item["subject"], item["body"], now, now, now),
        )
        comm_row = communication(conn, comm_id)
        try:
            message, adapter = prepare_send(conn, comm_row, lead, actor_id)
        except ApiError as error:
            if error.status == 503:
                # Provider temporarily unavailable: remove unused draft and defer cleanly.
                conn.execute("DELETE FROM communications WHERE id=?", (comm_id,))
                retry_at = iso_datetime(now_dt + timedelta(minutes=15))
                conn.execute(
                    "UPDATE auto_message_queue SET status='Deferred', reason=?, scheduled_at=?, claimed_by=NULL, claimed_at=NULL, updated_at=? WHERE id=?",
                    (error.message, retry_at, now, item_id),
                )
                return "deferred"
            conn.execute("DELETE FROM communications WHERE id=?", (comm_id,))
            target = "Cancelled" if error.status == 403 else "Failed"
            _record_terminal(conn, item_id, target, error.message, "Skipped" if target == "Cancelled" else "Failed", "automation_message_cancelled", now)
            return target.lower()

        conn.execute("UPDATE auto_message_queue SET communication_id=?, agent_id=?, updated_at=? WHERE id=?",
                     (comm_id, actor_id, now, item_id))
        _log_run(conn, item["rule_id"], lead["id"], "Queued", f"Submitting {item['channel']} via {adapter.name}", now)

    # Transaction is now COMMITTED. Perform external provider I/O outside any DB lock.
    try:
        provider_id = clean_text(adapter.send(message), "Provider ID", required=True)
    except Exception as exc:
        err_now = iso_datetime()
        if _is_ambiguous_provider_error(exc):
            # NEVER blind-retry timeouts/network failures: leave Phase 2 comm locked with queued_at set.
            with transaction() as conn:
                _record_terminal(
                    conn,
                    item_id,
                    "NeedsReconciliation",
                    "Provider timeout — reconcile before retry",
                    "Failed",
                    "automation_message_timeout",
                    err_now,
                )
            return "needs_reconciliation"
        reason = f"Provider rejected: {str(exc)[:180] or type(exc).__name__}"
        with transaction() as conn:
            set_status(conn, communication(conn, comm_id), "Failed", "")
            _record_terminal(conn, item_id, "Failed", reason, "Failed", "automation_message_failed", err_now)
        return "failed"

    done_now = iso_datetime()
    with transaction() as conn:
        set_status(conn, communication(conn, comm_id), "Sent", provider_id)
        final_comm = communication(conn, comm_id)
        if final_comm["status"] == "Failed":
            conn.execute(
                "UPDATE auto_message_queue SET status='Failed', reason='Provider callback reported delivery failure', updated_at=? WHERE id=?",
                (done_now, item_id),
            )
            item = conn.execute("SELECT * FROM auto_message_queue WHERE id=?", (item_id,)).fetchone()
            _log_run(conn, item["rule_id"], item["lead_id"], "Failed", f"{item['channel']} delivery failed via callback", done_now)
            return "failed"
        conn.execute(
            "UPDATE auto_message_queue SET status='Sent', reason='', updated_at=? WHERE id=?",
            (done_now, item_id),
        )
        item = conn.execute("SELECT * FROM auto_message_queue WHERE id=?", (item_id,)).fetchone()
        lead = conn.execute("SELECT * FROM leads WHERE id=?", (item["lead_id"],)).fetchone()
        _log_run(conn, item["rule_id"], item["lead_id"], "Executed", f"{item['channel']} sent via {adapter.name}", done_now)
        if lead is not None:
            _execute_next_action(conn, item, lead, done_now)
    return "sent"


def process_queue(limit: int = 25, worker_id: str | None = None, *, allow_approval_mode: bool = False) -> dict[str, int]:
    """Process due ``Queued`` / ``Deferred`` automated messages safely."""
    stats = {"processed": 0, "sent": 0, "deferred": 0, "cancelled": 0, "failed": 0, "needsReconciliation": 0}
    worker_name = worker_id or f"worker-{os.getpid()}"
    conn = get_db()
    from .monitoring import is_subsystem_paused
    if is_subsystem_paused(conn, "auto_messaging"):
        return stats
    settings = get_settings(conn)
    if settings["kill_switch"]:
        return stats
    if not allow_approval_mode and (
        not current_app.config.get("AUTOMATION_ENABLED")
        or not current_app.config.get("AUTO_MESSAGING_ENABLED")
    ):
        return stats
    now = iso_datetime()
    rows = conn.execute(
        """SELECT id FROM auto_message_queue
           WHERE status IN ('Queued','Deferred') AND scheduled_at <= ?
           ORDER BY scheduled_at ASC, created_at ASC LIMIT ?""",
        (now, max(1, min(limit, 100))),
    ).fetchall()
    for row in rows:
        result = _claim_and_dispatch_one(row["id"], worker_name, allow_approval_mode=allow_approval_mode)
        if result == "skipped":
            continue
        stats["processed"] += 1
        if result == "needs_reconciliation":
            stats["needsReconciliation"] += 1
        elif result in stats:
            stats[result] += 1
    return stats


def _queue_select_sql(where: str = "") -> str:
    return (
        """SELECT q.*, l.name AS lead_name, t.name AS template_name,
                  c.status AS communication_status, c.provider_message_id AS provider_message_id
           FROM auto_message_queue q
           LEFT JOIN leads l ON l.id = q.lead_id
           LEFT JOIN message_templates t ON t.id = q.template_id
           LEFT JOIN communications c ON c.id = q.communication_id"""
        + where
        + " ORDER BY q.created_at DESC, q.id DESC LIMIT 200"
    )


def register_auto_messaging(app) -> None:
    app.config.setdefault("AUTO_MESSAGING_ENABLED", os.getenv("ESTATEIQ_AUTO_MESSAGING_ENABLED", "0") == "1")

    @app.cli.command("auto-messaging-worker")
    def auto_messaging_worker():
        import time as _time
        if not app.config["AUTOMATION_ENABLED"] or not app.config["AUTO_MESSAGING_ENABLED"]:
            raise RuntimeError("Set ESTATEIQ_AUTOMATION_ENABLED=1 and ESTATEIQ_AUTO_MESSAGING_ENABLED=1 before starting the worker.")
        while True:
            with app.app_context():
                try:
                    process_queue()
                except Exception:
                    app.logger.exception("Auto-messaging worker failed")
            _time.sleep(30)

    # ---- Settings & emergency kill switch ----
    @app.get("/api/automation/messaging/settings")
    @require_auth
    def get_messaging_settings():
        require_admin()
        conn = get_db()
        return jsonify(serialize_settings(conn, get_settings(conn)))

    @app.patch("/api/automation/messaging/settings")
    @require_auth
    def update_messaging_settings():
        require_admin()
        data = parse_json_object()
        with transaction() as conn:
            current = get_settings(conn)
            kill_switch = 1 if bool(data.get("killSwitch", current["kill_switch"])) else 0
            from .monitoring import is_subsystem_paused
            if kill_switch == 0 and is_subsystem_paused(conn, "auto_messaging"):
                raise ApiError(
                    "Global emergency pause or auto-messaging pause is active. Lift it in Automation Monitoring before disabling the kill switch.",
                    409,
                )
            mode = enum_value(data.get("mode", current["mode"]), "Mode", set(AUTO_MODES), default=current["mode"])
            quiet_start = parse_integer(data.get("quietStartHour", current["quiet_start_hour"]), "Quiet start hour", minimum=0, maximum=23)
            quiet_end = parse_integer(data.get("quietEndHour", current["quiet_end_hour"]), "Quiet end hour", minimum=0, maximum=23)
            tz_name = clean_text(data.get("timezone", current["timezone"]), "Timezone", required=True, max_length=64)
            _zone(tz_name)
            daily_limit = parse_integer(data.get("dailyLimit", current["daily_limit"]), "Daily limit", minimum=0, maximum=10000)
            per_lead_limit = parse_integer(data.get("perLeadDailyLimit", current["per_lead_daily_limit"]), "Per-lead daily limit", minimum=0, maximum=100)
            now = iso_datetime()
            conn.execute(
                """UPDATE auto_message_settings
                   SET kill_switch=?, mode=?, quiet_start_hour=?, quiet_end_hour=?, timezone=?,
                       daily_limit=?, per_lead_daily_limit=?, updated_by=?, updated_at=?
                   WHERE id='default'""",
                (kill_switch, mode, quiet_start, quiet_end, tz_name, daily_limit, per_lead_limit, current_user()["id"], now),
            )
            if mode == "approval" and current["mode"] != "approval":
                demote_automatic_to_approval(conn)
            saved = get_settings(conn)
            return jsonify(serialize_settings(conn, saved))

    # ---- Approved message templates ----
    @app.get("/api/automation/messaging/templates")
    @require_auth
    def list_templates():
        require_admin()
        rows = get_db().execute("SELECT * FROM message_templates ORDER BY created_at DESC, name COLLATE NOCASE").fetchall()
        return jsonify([serialize_template(row) for row in rows])

    @app.post("/api/automation/messaging/templates")
    @require_auth
    def create_template():
        require_admin()
        data = parse_json_object()
        name = clean_text(data.get("name"), "Template name", required=True, max_length=120)
        channel = enum_value(data.get("channel"), "Channel", set(AUTO_CHANNELS))
        subject = clean_text(data.get("subject"), "Subject", max_length=200)
        body = clean_text(data.get("body"), "Body", required=True, max_length=4000)
        if channel == "Email" and any(ch in subject for ch in "\r\n"):
            raise ApiError("Email subject must be single-line.")
        _, err = extract_variables(subject, body)
        if err:
            raise ApiError(err)
        is_approved = 1 if data.get("isApproved") else 0
        now = iso_datetime()
        tpl_id = make_id("tpl")
        conn = get_db()
        try:
            conn.execute(
                """INSERT INTO message_templates
                   (id,name,channel,subject,body,is_approved,created_by,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (tpl_id, name, channel, subject, body, is_approved, current_user()["id"], now, now),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError(f"Template '{name}' already exists.", 409) from None
        row = conn.execute("SELECT * FROM message_templates WHERE id=?", (tpl_id,)).fetchone()
        return jsonify(serialize_template(row)), 201

    @app.patch("/api/automation/messaging/templates/<template_id>")
    @require_auth
    def update_template(template_id: str):
        require_admin()
        data = parse_json_object()
        conn = get_db()
        existing = conn.execute("SELECT * FROM message_templates WHERE id=?", (template_id,)).fetchone()
        if existing is None:
            raise ApiError("Template not found.", 404)
        name = clean_text(data.get("name", existing["name"]), "Template name", required=True, max_length=120)
        channel = enum_value(data.get("channel", existing["channel"]), "Channel", set(AUTO_CHANNELS))
        subject = clean_text(data.get("subject", existing["subject"]), "Subject", max_length=200)
        body = clean_text(data.get("body", existing["body"]), "Body", required=True, max_length=4000)
        if channel == "Email" and any(ch in subject for ch in "\r\n"):
            raise ApiError("Email subject must be single-line.")
        _, err = extract_variables(subject, body)
        if err:
            raise ApiError(err)
        is_approved = 1 if bool(data.get("isApproved", existing["is_approved"])) else 0
        try:
            conn.execute(
                """UPDATE message_templates SET name=?,channel=?,subject=?,body=?,is_approved=?,updated_at=?
                   WHERE id=?""",
                (name, channel, subject, body, is_approved, iso_datetime(), template_id),
            )
            if (
                existing["subject"] != subject
                or existing["body"] != body
                or existing["channel"] != channel
                or int(existing["is_approved"]) != is_approved
            ):
                cancel_pending_for_template(
                    conn,
                    template_id,
                    reason="Template unapproved since queued" if not is_approved else "Template updated since queued — outdated content blocked",
                )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError(f"Template '{name}' already exists.", 409) from None
        row = conn.execute("SELECT * FROM message_templates WHERE id=?", (template_id,)).fetchone()
        return jsonify(serialize_template(row))

    @app.delete("/api/automation/messaging/templates/<template_id>")
    @require_auth
    def delete_template(template_id: str):
        require_admin()
        conn = get_db()
        existing = conn.execute("SELECT * FROM message_templates WHERE id=?", (template_id,)).fetchone()
        if existing is None:
            raise ApiError("Template not found.", 404)
        for rule_row in conn.execute("SELECT action_json, is_active FROM automation_rules WHERE is_active=1"):
            try:
                act = json.loads(rule_row["action_json"] or "{}")
            except (ValueError, TypeError):
                continue
            if act.get("action") == "send_message" and act.get("templateId") == template_id:
                raise ApiError("Template is used by an active automation rule.", 409)
        conn.execute("DELETE FROM message_templates WHERE id=?", (template_id,))
        conn.commit()
        return jsonify({"deleted": True})

    # ---- Queue monitoring & controls ----
    @app.get("/api/automation/messaging/queue")
    @require_auth
    def list_queue():
        require_admin()
        clauses: list[str] = []
        args: list[Any] = []
        status = request.args.get("status", "").strip()
        if status:
            clauses.append("q.status=?")
            args.append(status)
        lead_id = request.args.get("leadId", "").strip()
        if lead_id:
            clauses.append("q.lead_id=?")
            args.append(lead_id)
        channel = request.args.get("channel", "").strip()
        if channel:
            clauses.append("q.channel=?")
            args.append(channel)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = get_db().execute(_queue_select_sql(where), args).fetchall()
        return jsonify([serialize_queue_item(row) for row in rows])

    @app.post("/api/automation/messaging/queue/process")
    @require_auth
    def trigger_process_queue():
        require_admin()
        conn = get_db()
        from .monitoring import is_subsystem_paused
        if is_subsystem_paused(conn, "auto_messaging"):
            raise ApiError("Automation is paused. No automated messages will be submitted.", 409)
        if get_settings(conn)["kill_switch"]:
            raise ApiError("Kill switch is active. No automated messages will be submitted.", 409)
        if not current_app.config.get("AUTOMATION_ENABLED") or not current_app.config.get("AUTO_MESSAGING_ENABLED"):
            raise ApiError("Automatic messaging is disabled on the server.", 409)
        return jsonify(process_queue(worker_id=f"manual-{current_user()['id']}"))

    @app.post("/api/automation/messaging/queue/<item_id>/approve")
    @require_auth
    def approve_queue_item(item_id: str):
        require_admin()
        data = parse_json_object() if request.get_data() else {}
        send_now = bool(data.get("sendNow", True))
        now = iso_datetime()
        with transaction() as conn:
            item = conn.execute("SELECT * FROM auto_message_queue WHERE id=?", (item_id,)).fetchone()
            if item is None:
                raise ApiError("Queued message not found.", 404)
            if item["status"] != "PendingApproval":
                raise ApiError("Only messages pending approval can be approved.", 409)
            from .monitoring import is_subsystem_paused
            if is_subsystem_paused(conn, "auto_messaging"):
                raise ApiError("Automation is paused. Lift the emergency pause before sending.", 409)
            if get_settings(conn)["kill_switch"]:
                raise ApiError("Kill switch is active. Disable it before sending.", 409)
            if item["rule_id"]:
                r_row = conn.execute("SELECT is_active FROM automation_rules WHERE id=?", (item["rule_id"],)).fetchone()
                if r_row is None or not r_row["is_active"]:
                    _record_terminal(conn, item_id, "Cancelled", "Automation rule deactivated", "Skipped", "automation_message_cancelled", now)
                    raise ApiError("Automation rule is deactivated. Queued message cancelled.", 409)
            if "workflow_id" in item.keys() and item["workflow_id"]:
                w_row = conn.execute("SELECT is_active FROM workflows WHERE id=?", (item["workflow_id"],)).fetchone()
                if w_row is None or not w_row["is_active"]:
                    _record_terminal(conn, item_id, "Cancelled", "Workflow deactivated", "Skipped", "automation_message_cancelled", now)
                    raise ApiError("Workflow is deactivated. Queued message cancelled.", 409)
            lead = conn.execute(
                """SELECT l.*, coalesce(p.is_won OR p.is_lost, 0) AS closed
                   FROM leads l LEFT JOIN pipeline_stages p ON p.name=l.status WHERE l.id=?""",
                (item["lead_id"],),
            ).fetchone()
            if lead is None:
                raise ApiError("Lead not found.", 404)
            if lead["do_not_contact"]:
                _record_terminal(conn, item_id, "Cancelled", "Contact blocked", "Skipped", "automation_message_cancelled", now)
                raise ApiError("This lead is marked Do Not Contact. Queued message cancelled.", 403)
            if lead["closed"]:
                _record_terminal(conn, item_id, "Cancelled", "Lead closed", "Skipped", "automation_message_cancelled", now)
                raise ApiError("This lead is closed. Queued message cancelled.", 409)
            try:
                require_consent(conn, lead["id"], item["channel"])
            except ApiError as error:
                _record_terminal(conn, item_id, "Cancelled", f"Consent missing or revoked for {item['channel']}", "Skipped", "automation_message_cancelled", now)
                raise ApiError(error.message + " Queued message cancelled.", 403) from None
            queued_recipient = item["recipient"] if "recipient" in item.keys() else ""
            if queued_recipient:
                current_address = lead["email" if item["channel"] == "Email" else "phone"]
                try:
                    current_norm = destination(item["channel"], current_address)
                    queued_norm = destination(item["channel"], queued_recipient)
                except ValueError:
                    current_norm = queued_norm = None
                if not current_norm or current_norm != queued_norm:
                    _record_terminal(conn, item_id, "Cancelled", "Recipient changed since queued — re-approval required", "Skipped", "automation_message_cancelled", now)
                    raise ApiError("Recipient changed since this message was queued. Queued message cancelled.", 409)
            is_future = bool(item["scheduled_at"] and item["scheduled_at"] > now)
            override_schedule = data.get("overrideSchedule") is True
            should_dispatch_now = bool(send_now) and (not is_future or override_schedule)
            new_scheduled_at = now if should_dispatch_now else (item["scheduled_at"] if is_future else now)
            reason_text = (
                "Approved by admin"
                if not is_future or override_schedule
                else f"Approved by admin — scheduled for {item['scheduled_at']}"
            )
            conn.execute(
                "UPDATE auto_message_queue SET status='Queued', reason=?, scheduled_at=?, updated_at=? WHERE id=?",
                (reason_text, new_scheduled_at, now, item_id),
            )
        if should_dispatch_now:
            _claim_and_dispatch_one(item_id, f"approved-{current_user()['id']}", allow_approval_mode=True)
        row = get_db().execute(_queue_select_sql(" WHERE q.id=?"), (item_id,)).fetchone()
        return jsonify(serialize_queue_item(row))

    @app.post("/api/automation/messaging/queue/<item_id>/cancel")
    @require_auth
    def cancel_queue_item(item_id: str):
        require_admin()
        now = iso_datetime()
        with transaction() as conn:
            item = conn.execute("SELECT * FROM auto_message_queue WHERE id=?", (item_id,)).fetchone()
            if item is None:
                raise ApiError("Queued message not found.", 404)
            if item["status"] not in ACTIVE_QUEUE_STATUSES:
                raise ApiError("Only pending, queued or deferred messages can be cancelled.", 409)
            _record_terminal(conn, item_id, "Cancelled", "Cancelled by admin", "Skipped", "automation_message_cancelled", now)
        row = get_db().execute(_queue_select_sql(" WHERE q.id=?"), (item_id,)).fetchone()
        return jsonify(serialize_queue_item(row))

    @app.post("/api/automation/messaging/queue/<item_id>/reconcile")
    @require_auth
    def reconcile_queue_item(item_id: str):
        require_admin()
        data = parse_json_object()
        resolution = enum_value(data.get("resolution", "auto"), "Resolution", {"auto", "sent", "failed", "requeue"}, default="auto")
        now = iso_datetime()
        with transaction() as conn:
            item = conn.execute("SELECT * FROM auto_message_queue WHERE id=?", (item_id,)).fetchone()
            if item is None:
                raise ApiError("Queued message not found.", 404)
            if item["status"] != "NeedsReconciliation":
                raise ApiError("Only messages awaiting reconciliation can be reconciled.", 409)
            comm = communication(conn, item["communication_id"]) if item["communication_id"] else None
            if resolution == "auto":
                if comm and comm["status"] in ("Sent", "Delivered", "Read"):
                    conn.execute("UPDATE auto_message_queue SET status='Sent', reason='Reconciled from communication status', updated_at=? WHERE id=?", (now, item_id))
                    lead = conn.execute("SELECT * FROM leads WHERE id=?", (item["lead_id"],)).fetchone()
                    if lead is not None:
                        _execute_next_action(conn, item, lead, now)
                elif comm and comm["status"] == "Failed":
                    conn.execute("UPDATE auto_message_queue SET status='Failed', reason='Reconciled as failed', updated_at=? WHERE id=?", (now, item_id))
                else:
                    raise ApiError("Delivery status is still unresolved. Confirm sent, failed or requeue after checking provider logs.", 409)
            elif resolution == "sent":
                provider_id = clean_text(data.get("providerMessageId"), "Provider message ID", max_length=200)
                if comm:
                    set_status(conn, comm, "Sent", provider_id or comm["provider_message_id"] or f"reconciled-{item_id}")
                conn.execute("UPDATE auto_message_queue SET status='Sent', reason='Confirmed sent by admin', updated_at=? WHERE id=?", (now, item_id))
                lead = conn.execute("SELECT * FROM leads WHERE id=?", (item["lead_id"],)).fetchone()
                if lead is not None:
                    _execute_next_action(conn, item, lead, now)
                _log_run(conn, item["rule_id"], item["lead_id"], "Executed", "Reconciled as sent", now)
            elif resolution == "failed":
                if comm and comm["status"] not in ("Delivered", "Read", "Sent"):
                    set_status(conn, comm, "Failed", comm["provider_message_id"])
                _record_terminal(conn, item_id, "Failed", "Reconciled as failed by admin", "Failed", "automation_message_failed", now)
            elif resolution == "requeue":
                if not data.get("confirmedNotDelivered"):
                    raise ApiError("Confirm delivery did not occur before requeueing.", 400)
                if comm and (comm["status"] in ("Sent", "Delivered", "Read") or comm["provider_message_id"]):
                    raise ApiError("Cannot requeue a message with a confirmed provider ID.", 409)
                if comm:
                    set_status(conn, comm, "Failed", "")
                conn.execute(
                    """UPDATE auto_message_queue
                       SET status='Queued', communication_id=NULL, claimed_by=NULL, claimed_at=NULL,
                           reason='Requeued after reconciliation', scheduled_at=?, updated_at=?
                       WHERE id=?""",
                    (now, now, item_id),
                )
                record_activity(conn, item["lead_id"], item["agent_id"], "automation_message_requeued", f"{item['channel']} requeued after reconciliation", at=now)
        row = get_db().execute(_queue_select_sql(" WHERE q.id=?"), (item_id,)).fetchone()
        return jsonify(serialize_queue_item(row))
