"""Phase 5.5: visual AI-assisted workflow builder with AND/OR conditions, versioning,
contradiction detection, cycle prevention, loop caps, and admin confirmation for AI drafts.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
from datetime import timedelta
from typing import Any

from flask import current_app, jsonify, request

from .app import (ApiError, clean_text, create_notification, get_visible_lead, iso_datetime,
                  make_id, parse_integer, parse_json_object, record_activity,
                  serialize_lead, serialize_property, utc_now)
from .auth_routes import current_user, require_admin, require_auth
from .db import get_db
from .matching import match_properties
from .messaging import transaction

TRIGGERS = {"lead_created", "stage_changed", "opt_out", "no_response", "sla_breach", "manual"}
NUMERIC_FIELDS = {"score", "budgetMin", "budgetMax"}
STRING_FIELDS = {"status", "outcome", "location", "propertyType", "purpose", "priority", "preferredChannel", "preferredLanguage"}
BOOL_FIELDS = {"doNotContact"}
CONSENT_FIELDS = {"consent.WhatsApp", "consent.SMS", "consent.Email", "consent.Call"}
ALL_FIELDS = NUMERIC_FIELDS | STRING_FIELDS | BOOL_FIELDS | CONSENT_FIELDS

NUMERIC_OPS = {"==", "!=", ">", ">=", "<", "<="}
STRING_OPS = {"==", "!=", "contains"}
BOOL_OPS = {"==", "!="}
CONSENT_OPS = {"==", "!="}
CONSENT_VALUES = {"Granted", "Denied", "OptedOut", "Unknown"}

FIELD_SQL_MAP = {
    "score": "score",
    "budgetMin": "budget_min",
    "budgetMax": "budget_max",
    "status": "status",
    "outcome": "outcome",
    "location": "location",
    "propertyType": "property_type",
    "purpose": "purpose",
    "priority": "priority",
    "preferredChannel": "preferred_channel",
    "preferredLanguage": "preferred_language",
    "doNotContact": "do_not_contact",
}

ACTION_TYPES = {
    "create_task",
    "recommend_properties",
    "create_draft",
    "create_followup",
    "notify",
    "send_message",
    "trigger_workflow",
}
TASK_TYPES = {"Call", "WhatsApp", "SMS", "Email", "Meeting", "Site Visit", "Document", "Escalation", "General"}
TASK_PRIORITIES = {"Low", "Normal", "High", "Urgent"}
DRAFT_CHANNELS = {"WhatsApp", "SMS", "Email"}
FOLLOWUP_TYPES = {"Call", "WhatsApp", "Email"}

MAX_WORKFLOW_DEPTH = 5
MAX_CONDITION_DEPTH = 4


# ---------------------------------------------------------------------------
# Condition validation, contradiction detection & evaluation
# ---------------------------------------------------------------------------

def _is_group(node: Any) -> bool:
    return isinstance(node, dict) and "conditions" in node


def validate_condition(node: Any, *, depth: int = 0) -> list[str]:
    if not node or node == {}:
        return []
    if depth > MAX_CONDITION_DEPTH:
        return ["Condition nesting exceeds maximum depth"]
    if not isinstance(node, dict):
        return ["Condition must be an object"]
    if _is_group(node):
        logic = node.get("logic", "AND")
        if logic not in ("AND", "OR"):
            return ["Condition group logic must be AND or OR"]
        items = node.get("conditions")
        if not isinstance(items, list):
            return ["Condition group 'conditions' must be a list"]
        errors: list[str] = []
        for child in items:
            errors.extend(validate_condition(child, depth=depth + 1))
        return errors
    field = node.get("field")
    op = node.get("op")
    value = node.get("value")
    if field not in ALL_FIELDS:
        return [f"Unsupported condition field: {field}"]
    if field in NUMERIC_FIELDS:
        if op not in NUMERIC_OPS:
            return [f"Unsupported operator '{op}' for {field}"]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            return [f"Condition value for {field} must be a number"]
    elif field in STRING_FIELDS:
        if op not in STRING_OPS:
            return [f"Unsupported operator '{op}' for {field}"]
        if not isinstance(value, str):
            return [f"Condition value for {field} must be text"]
    elif field in BOOL_FIELDS:
        if op not in BOOL_OPS:
            return [f"Unsupported operator '{op}' for {field}"]
        if not isinstance(value, bool):
            return [f"Condition value for {field} must be boolean"]
    elif field in CONSENT_FIELDS:
        if op not in CONSENT_OPS:
            return [f"Unsupported operator '{op}' for {field}"]
        if value not in CONSENT_VALUES:
            return [f"Consent value for {field} must be one of {sorted(CONSENT_VALUES)}"]
    return []


def detect_contradictions(node: Any) -> list[str]:
    """Identify contradictory constraints inside AND-conjunctions."""
    if not node or not isinstance(node, dict):
        return []
    contradictions: list[str] = []
    if _is_group(node):
        logic = node.get("logic", "AND")
        children = node.get("conditions") or []
        for child in children:
            contradictions.extend(detect_contradictions(child))
        if logic != "AND":
            return contradictions
        leaves = [c for c in children if isinstance(c, dict) and not _is_group(c) and c.get("field") in ALL_FIELDS]
        by_field: dict[str, list[dict[str, Any]]] = {}
        for leaf in leaves:
            by_field.setdefault(leaf["field"], []).append(leaf)
        for field, conds in by_field.items():
            eq_vals = [c["value"] for c in conds if c.get("op") == "=="]
            neq_vals = [c["value"] for c in conds if c.get("op") == "!="]
            # Equality vs equality conflict
            if len({json.dumps(v, sort_keys=True) for v in eq_vals}) > 1:
                contradictions.append(f"Contradictory condition on {field}: multiple unequal '==' values")
                continue
            # Equality vs inequality conflict
            for ev in eq_vals:
                if ev in neq_vals:
                    contradictions.append(f"Contradictory condition on {field}: cannot both equal and not equal '{ev}'")
                    break
            if field in NUMERIC_FIELDS:
                low: float | None = None
                low_inclusive = True
                high: float | None = None
                high_inclusive = True
                for c in conds:
                    op, val = c.get("op"), float(c["value"])
                    if op == "==":
                        if (low is not None and (val < low or (val == low and not low_inclusive))) or (
                            high is not None and (val > high or (val == high and not high_inclusive))
                        ):
                            contradictions.append(f"Contradictory numeric condition on {field}")
                            break
                        low = high = val
                        low_inclusive = high_inclusive = True
                    elif op in (">", ">="):
                        inc = op == ">="
                        if low is None or val > low or (val == low and low_inclusive and not inc):
                            low, low_inclusive = val, inc
                    elif op in ("<", "<="):
                        inc = op == "<="
                        if high is None or val < high or (val == high and high_inclusive and not inc):
                            high, high_inclusive = val, inc
                if low is not None and high is not None:
                    if low > high or (low == high and not (low_inclusive and high_inclusive)):
                        contradictions.append(f"Contradictory numeric range on {field}: {low} conflicts with {high}")
    return contradictions


def _get_lead_field(conn: sqlite3.Connection, lead: sqlite3.Row, field: str) -> Any:
    if field in CONSENT_FIELDS:
        channel = field.split(".", 1)[1]
        row = conn.execute(
            """SELECT status FROM contact_consents WHERE lead_id=? AND channel=?
               ORDER BY recorded_at DESC, rowid DESC LIMIT 1""",
            (lead["id"], channel),
        ).fetchone()
        return row["status"] if row else "Unknown"
    if field in BOOL_FIELDS:
        return bool(lead[FIELD_SQL_MAP[field]])
    return lead[FIELD_SQL_MAP[field]]


def evaluate_condition(conn: sqlite3.Connection, node: Any, lead: sqlite3.Row) -> bool:
    if not node or node == {}:
        return True
    if _is_group(node):
        logic = node.get("logic", "AND")
        items = node.get("conditions") or []
        if not items:
            return True
        if logic == "AND":
            return all(evaluate_condition(conn, child, lead) for child in items)
        return any(evaluate_condition(conn, child, lead) for child in items)
    field, op, expected = node["field"], node["op"], node["value"]
    actual = _get_lead_field(conn, lead, field)
    if field in NUMERIC_FIELDS:
        a, b = float(actual or 0), float(expected)
        return {
            "==": a == b, "!=": a != b, ">": a > b, ">=": a >= b, "<": a < b, "<=": a <= b,
        }[op]
    if field in BOOL_FIELDS or field in CONSENT_FIELDS:
        return (actual == expected) if op == "==" else (actual != expected)
    a_str = str(actual or "").strip().lower()
    b_str = str(expected or "").strip().lower()
    if op == "contains":
        return b_str in a_str
    return (a_str == b_str) if op == "==" else (a_str != b_str)


# ---------------------------------------------------------------------------
# Action, branch & cycle validation
# ---------------------------------------------------------------------------

def _collect_targets(actions: list[dict[str, Any]], branches: list[dict[str, Any]]) -> list[str]:
    targets: list[str] = []
    for act in actions:
        if isinstance(act, dict) and act.get("action") == "trigger_workflow" and act.get("workflowId"):
            targets.append(str(act["workflowId"]))
    for br in branches:
        if isinstance(br, dict) and br.get("workflowId"):
            targets.append(str(br["workflowId"]))
    return targets


def detect_cycle(conn: sqlite3.Connection, workflow_id: str | None, candidate_targets: list[str]) -> bool:
    """DFS cycle check across stored workflow graph including proposed outgoing edges."""
    if not workflow_id:
        return False
    if workflow_id in candidate_targets:
        return True
    graph: dict[str, list[str]] = {}
    for row in conn.execute("SELECT id, actions_json, branches_json FROM workflows"):
        try:
            acts = json.loads(row["actions_json"] or "[]")
            brs = json.loads(row["branches_json"] or "[]")
        except (ValueError, TypeError):
            acts, brs = [], []
        graph[row["id"]] = _collect_targets(acts, brs)
    graph[workflow_id] = list(candidate_targets)

    visited: set[str] = set()
    stack: list[str] = list(candidate_targets)
    while stack:
        current = stack.pop()
        if current == workflow_id:
            return True
        if current in visited:
            continue
        visited.add(current)
        stack.extend(graph.get(current, []))
    return False


def validate_actions(conn: sqlite3.Connection, actions: Any, trigger: str) -> list[str]:
    if not isinstance(actions, list) or not actions:
        return ["Add at least one action"]
    errors: list[str] = []
    for idx, act in enumerate(actions, start=1):
        if not isinstance(act, dict):
            errors.append(f"Action #{idx} must be an object")
            continue
        kind = act.get("action")
        if kind not in ACTION_TYPES:
            errors.append(f"Action #{idx} has unsupported type '{kind}'")
            continue
        delay = act.get("delayHours", 0)
        if type(delay) is not int or not 0 <= delay <= 8760:
            errors.append(f"Action #{idx} delayHours must be 0–8760")
        if kind == "create_task":
            if act.get("taskType", "General") not in TASK_TYPES:
                errors.append(f"Action #{idx} invalid taskType")
            if act.get("priority", "Normal") not in TASK_PRIORITIES:
                errors.append(f"Action #{idx} invalid priority")
            due = act.get("dueHours", 24)
            if type(due) is not int or not 1 <= due <= 8760:
                errors.append(f"Action #{idx} invalid dueHours")
        elif kind == "create_draft":
            if act.get("channel") not in DRAFT_CHANNELS:
                errors.append(f"Action #{idx} requires WhatsApp, SMS or Email channel")
        elif kind == "create_followup":
            if act.get("type", "Call") not in FOLLOWUP_TYPES:
                errors.append(f"Action #{idx} requires Call, WhatsApp or Email type")
        elif kind == "send_message":
            if trigger in ("opt_out", "sla_breach"):
                errors.append(f"Action #{idx} cannot send messages on '{trigger}'")
            from .auto_messaging import validate_send_action, check_template_for_rule
            err = validate_send_action(act)
            if err:
                errors.append(f"Action #{idx}: {err}")
            else:
                _, tpl_err = check_template_for_rule(conn, act)
                if tpl_err:
                    errors.append(f"Action #{idx}: {tpl_err}")
        elif kind == "trigger_workflow":
            target_id = act.get("workflowId")
            if not isinstance(target_id, str) or not target_id.strip():
                errors.append(f"Action #{idx} requires target workflowId")
            elif not conn.execute("SELECT 1 FROM workflows WHERE id=?", (target_id,)).fetchone():
                errors.append(f"Action #{idx} target workflow not found")
    return errors


def validate_branches(conn: sqlite3.Connection, branches: Any) -> list[str]:
    if not branches:
        return []
    if not isinstance(branches, list):
        return ["Branches must be a list"]
    errors: list[str] = []
    for idx, br in enumerate(branches, start=1):
        if not isinstance(br, dict):
            errors.append(f"Branch #{idx} must be an object")
            continue
        errors.extend(validate_condition(br.get("condition") or {}))
        errors.extend(detect_contradictions(br.get("condition") or {}))
        target_id = br.get("workflowId")
        if not isinstance(target_id, str) or not conn.execute("SELECT 1 FROM workflows WHERE id=?", (target_id,)).fetchone():
            errors.append(f"Branch #{idx} target workflow not found")
    return errors


def validate_workflow_spec(conn: sqlite3.Connection, spec: dict[str, Any], *, workflow_id: str | None = None) -> tuple[list[str], list[str]]:
    """Return ``(errors, contradictions)``."""
    errors: list[str] = []
    trigger = spec.get("triggerType")
    if trigger not in TRIGGERS:
        errors.append(f"Unsupported trigger: {trigger}")
    cond = spec.get("condition") or {}
    errors.extend(validate_condition(cond))
    contradictions = detect_contradictions(cond)
    actions = spec.get("actions") or []
    branches = spec.get("branches") or []
    errors.extend(validate_actions(conn, actions, trigger or ""))
    errors.extend(validate_branches(conn, branches))
    delay = spec.get("delayHours", 0)
    if type(delay) is not int or not 0 <= delay <= 8760:
        errors.append("delayHours must be an integer between 0 and 8760")
    max_exec = spec.get("maxExecutions", 5)
    if type(max_exec) is not int or not 1 <= max_exec <= 100:
        errors.append("maxExecutions must be an integer between 1 and 100")
    targets = _collect_targets(actions if isinstance(actions, list) else [], branches if isinstance(branches, list) else [])
    if targets and detect_cycle(conn, workflow_id, targets):
        errors.append("Circular workflow detected")
    return errors, contradictions


# ---------------------------------------------------------------------------
# Serialization & versioning
# ---------------------------------------------------------------------------

def _snapshot_from_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "name": row["name"],
        "description": row["description"],
        "triggerType": row["trigger_type"],
        "condition": json.loads(row["condition_json"] or "{}"),
        "actions": json.loads(row["actions_json"] or "[]"),
        "branches": json.loads(row["branches_json"] or "[]"),
        "delayHours": int(row["delay_hours"]),
        "maxExecutions": int(row["max_executions"]),
        "aiGenerated": bool(row["ai_generated"]),
        "aiConfirmed": bool(row["ai_confirmed"]),
    }


def _save_version(conn: sqlite3.Connection, row: sqlite3.Row, note: str, actor_id: str | None, now: str) -> None:
    conn.execute(
        """INSERT INTO workflow_versions(id,workflow_id,version,snapshot_json,note,created_by,created_at)
           VALUES (?,?,?,?,?,?,?)""",
        (make_id("wfv"), row["id"], int(row["version"]), json.dumps(_snapshot_from_row(row), ensure_ascii=False), note, actor_id, now),
    )


def serialize_workflow(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    spec = _snapshot_from_row(row)
    errors, contradictions = validate_workflow_spec(conn, spec, workflow_id=row["id"])
    last_run = conn.execute(
        "SELECT status, detail, created_at FROM workflow_runs WHERE workflow_id=? ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (row["id"],),
    ).fetchone()
    run_counts = conn.execute(
        """SELECT COUNT(*) AS total,
                  SUM(CASE WHEN status='Executed' THEN 1 ELSE 0 END) AS executed,
                  SUM(CASE WHEN status='Blocked' THEN 1 ELSE 0 END) AS blocked,
                  SUM(CASE WHEN status='Failed' THEN 1 ELSE 0 END) AS failed
           FROM workflow_runs WHERE workflow_id=?""",
        (row["id"],),
    ).fetchone()
    return {
        "id": row["id"],
        **spec,
        "version": int(row["version"]),
        "isActive": bool(row["is_active"]),
        "valid": not errors and not contradictions,
        "errors": errors,
        "contradictions": contradictions,
        "lastRun": {"status": last_run["status"], "detail": last_run["detail"], "createdAt": last_run["created_at"]} if last_run else None,
        "runCounts": {
            "total": int(run_counts["total"] or 0),
            "executed": int(run_counts["executed"] or 0),
            "blocked": int(run_counts["blocked"] or 0),
            "failed": int(run_counts["failed"] or 0),
        },
        "createdBy": row["created_by"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def _serialize_run(row: sqlite3.Row) -> dict[str, Any]:
    keys = row.keys()
    return {
        "id": row["id"],
        "workflowId": row["workflow_id"],
        "workflowName": row["workflow_name"] if "workflow_name" in keys else "",
        "workflowVersion": int(row["workflow_version"]),
        "leadId": row["lead_id"],
        "leadName": row["lead_name"] if "lead_name" in keys else "",
        "triggerEvent": row["trigger_event"],
        "status": row["status"],
        "detail": row["detail"],
        "actions": json.loads(row["actions_json"] or "[]"),
        "depth": int(row["depth"]),
        "createdAt": row["created_at"],
    }


# ---------------------------------------------------------------------------
# Evaluation & execution (dry-run and real execution share identical logic)
# ---------------------------------------------------------------------------

def evaluate_lead(conn: sqlite3.Connection, row: sqlite3.Row, lead: sqlite3.Row) -> tuple[bool, str]:
    spec = _snapshot_from_row(row)
    errors, contradictions = validate_workflow_spec(conn, spec, workflow_id=row["id"])
    if errors or contradictions:
        return False, "; ".join(errors + contradictions)
    if spec["triggerType"] != "opt_out":
        if lead["do_not_contact"]:
            return False, "Contact blocked"
        if lead["closed"]:
            return False, "Lead closed"
    exec_count = conn.execute(
        "SELECT COUNT(*) FROM workflow_runs WHERE workflow_id=? AND lead_id=? AND status='Executed'",
        (row["id"], lead["id"]),
    ).fetchone()[0]
    if exec_count >= int(row["max_executions"]):
        return False, "Execution limit reached"
    if not evaluate_condition(conn, spec["condition"], lead):
        return False, "Conditions not met"
    return True, "Matched"


def _run_action(conn: sqlite3.Connection, wf_row: sqlite3.Row, act: dict[str, Any], lead: sqlite3.Row, now: str, depth: int, *, ignore_wf_delay: bool = False) -> str:
    kind = act["action"]
    lid, owner = lead["id"], lead["agent_id"]
    delay = 0 if ignore_wf_delay else int(act.get("delayHours", 0)) + int(wf_row["delay_hours"])
    if delay > 0 and kind in ("create_draft", "notify", "recommend_properties", "trigger_workflow"):
        return _schedule_delayed_action(conn, wf_row, act, lead, delay, depth, utc_now())
    title = act.get("title") or f"{wf_row['name']} · {kind.replace('_', ' ').title()}"
    if kind == "create_task":
        due = iso_datetime(utc_now() + timedelta(hours=int(act.get("dueHours", 24)) + delay))
        conn.execute(
            """INSERT INTO tasks(id,lead_id,agent_id,title,type,priority,due_at,notes,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (make_id("task"), lid, owner, title, act.get("taskType", "General"),
             act.get("priority", lead["priority"]), due, act.get("body", ""), now, now),
        )
        return "create_task"
    if kind == "create_followup":
        due = iso_datetime(utc_now() + timedelta(hours=int(act.get("dueHours", 24)) + delay))
        conn.execute(
            """INSERT INTO followups(id,lead_id,agent_id,type,due_at,status,notes,created_at)
               VALUES (?,?,?,?,?,'Pending',?,?)""",
            (make_id("fu"), lid, owner, act.get("type", "Call"), due, act.get("body", title), now),
        )
        return "create_followup"
    if kind == "create_draft":
        body = act.get("body", "Thank you for your inquiry. How can we assist you?")
        conn.execute(
            """INSERT INTO communications(id,lead_id,agent_id,channel,direction,status,subject,body,occurred_at,created_at,updated_at)
               VALUES (?,?,?,?,'Outbound','Draft',?,?,?,?,?)""",
            (make_id("comm"), lid, owner, act["channel"], title, body, now, now, now),
        )
        return "create_draft"
    if kind == "recommend_properties":
        props = [serialize_property(r) for r in conn.execute("SELECT * FROM properties WHERE status='Available'").fetchall()]
        result = match_properties(serialize_lead(lead), props, limit=int(act.get("limit", 3)))
        items = result.get("matches") or []
        body = (
            "Workflow property recommendations:\n" + "\n".join(
                f"- {m.get('propertyTitle', 'Property')} ({m.get('location', '')}, score {m.get('matchScore', 0)}%)"
                for m in items[:3]
            )
            if items else "No currently available matching properties."
        )
        conn.execute(
            """INSERT INTO communications(id,lead_id,agent_id,channel,direction,status,subject,body,occurred_at,created_at,updated_at)
               VALUES (?,?,?,'Note','Internal','Logged',?,?,?,?,?)""",
            (make_id("comm"), lid, owner, "Property recommendations", body, now, now, now),
        )
        return f"recommend_properties({len(items)})"
    if kind == "notify":
        create_notification(conn, owner, lid, "workflow", title, act.get("body", ""))
        return "notify"
    if kind == "send_message":
        from .auto_messaging import enqueue_for_rule
        synth = {"id": wf_row["id"], "name": wf_row["name"], "triggerType": wf_row["trigger_type"], "action": act}
        status, detail = enqueue_for_rule(
            conn,
            synth,
            lead,
            event_ref=f"{wf_row['id']}|v{wf_row['version']}|{lead['status']}",
            workflow_id=wf_row["id"],
            delay_hours=delay,
        )
        return f"send_message:{status}({detail})"
    if kind == "trigger_workflow":
        target = conn.execute("SELECT * FROM workflows WHERE id=?", (act["workflowId"],)).fetchone()
        if target and target["is_active"]:
            execute_workflow(conn, target, lead, wf_row["trigger_type"], depth=depth + 1)
            return f"trigger_workflow:{act['workflowId']}"
        return f"trigger_workflow_skipped:{act['workflowId']}"
    raise ValueError(f"Unsupported action: {kind}")


def _schedule_delayed_action(conn: sqlite3.Connection, wf_row: sqlite3.Row, act: dict[str, Any], lead: sqlite3.Row, delay_hours: int, depth: int, now_dt) -> str:
    now_iso = iso_datetime(now_dt)
    due_iso = iso_datetime(now_dt + timedelta(hours=delay_hours))
    jid = make_id("wfa")
    conn.execute(
        """INSERT INTO scheduled_workflow_actions
           (id,workflow_id,workflow_version,lead_id,action_json,depth,due_at,status,detail,created_at,updated_at)
           VALUES (?,?,?,?,?,?,?,'Pending','',?,?)""",
        (jid, wf_row["id"], int(wf_row["version"]), lead["id"], json.dumps(act, ensure_ascii=False), depth, due_iso, now_iso, now_iso),
    )
    return f"scheduled:{act['action']}@{due_iso}"


def process_due_workflow_actions(conn: sqlite3.Connection, *, now=None) -> dict[str, int]:
    """Execute durable delayed workflow actions whose due_at has arrived."""
    from .monitoring import is_subsystem_paused
    if is_subsystem_paused(conn, "workflows"):
        return {"executed": 0, "cancelled": 0, "failed": 0, "paused": True}
    now_dt = utc_now() if now is None else (
        now if hasattr(now, "isoformat") else __import__("datetime").datetime.fromisoformat(str(now).replace("Z", "+00:00"))
    )
    now_iso = iso_datetime(now_dt)
    rows = conn.execute(
        "SELECT * FROM scheduled_workflow_actions WHERE status='Pending' AND due_at<=? ORDER BY due_at ASC, id ASC LIMIT 100",
        (now_iso,),
    ).fetchall()
    executed = cancelled = failed = 0
    for job in rows:
        wf_row = conn.execute("SELECT * FROM workflows WHERE id=?", (job["workflow_id"],)).fetchone()
        lead = conn.execute(
            """SELECT l.*, coalesce(p.is_won OR p.is_lost, 0) AS closed
               FROM leads l LEFT JOIN pipeline_stages p ON p.name=l.status WHERE l.id=?""",
            (job["lead_id"],),
        ).fetchone()
        if wf_row is None or not wf_row["is_active"] or lead is None or lead["do_not_contact"] or lead["closed"]:
            conn.execute(
                "UPDATE scheduled_workflow_actions SET status='Cancelled', detail='Workflow inactive or lead ineligible', updated_at=? WHERE id=?",
                (now_iso, job["id"]),
            )
            cancelled += 1
            continue
        act = json.loads(job["action_json"])
        # Strip delayHours so the action runs immediately now that its due time arrived.
        immediate_act = {**act, "delayHours": 0}
        try:
            res = _run_action(conn, wf_row, immediate_act, lead, now_iso, int(job["depth"]), ignore_wf_delay=True)
            conn.execute(
                "UPDATE scheduled_workflow_actions SET status='Executed', detail=?, updated_at=? WHERE id=?",
                (res[:300], now_iso, job["id"]),
            )
            executed += 1
        except Exception as exc:
            conn.execute(
                "UPDATE scheduled_workflow_actions SET status='Failed', detail=?, updated_at=? WHERE id=?",
                (f"{type(exc).__name__}: {str(exc)[:200]}", now_iso, job["id"]),
            )
            failed += 1
    return {"executed": executed, "cancelled": cancelled, "failed": failed}


def execute_workflow(conn: sqlite3.Connection, wf_row: sqlite3.Row, lead: sqlite3.Row, trigger_event: str, *, depth: int = 0) -> str:
    now = iso_datetime()
    if depth > MAX_WORKFLOW_DEPTH:
        conn.execute(
            """INSERT INTO workflow_runs(id,workflow_id,workflow_version,lead_id,trigger_event,status,detail,actions_json,depth,created_at)
               VALUES (?,?,?,?,?,'Blocked','Max workflow depth reached','[]',?,?)""",
            (make_id("wfr"), wf_row["id"], int(wf_row["version"]), lead["id"], trigger_event, depth, now),
        )
        return "Blocked"
    matched, reason = evaluate_lead(conn, wf_row, lead)
    if not matched:
        run_status = "Blocked" if reason == "Execution limit reached" else "Skipped"
        conn.execute(
            """INSERT INTO workflow_runs(id,workflow_id,workflow_version,lead_id,trigger_event,status,detail,actions_json,depth,created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (make_id("wfr"), wf_row["id"], int(wf_row["version"]), lead["id"], trigger_event, run_status, reason, "[]", depth, now),
        )
        return run_status

    spec = _snapshot_from_row(wf_row)
    executed_actions: list[str] = []
    sp = f"wf_exec_{depth}"
    conn.execute(f"SAVEPOINT {sp}")
    try:
        for act in spec["actions"]:
            executed_actions.append(_run_action(conn, wf_row, act, lead, now, depth))
        for br in spec["branches"]:
            if evaluate_condition(conn, br.get("condition") or {}, lead):
                target = conn.execute("SELECT * FROM workflows WHERE id=?", (br["workflowId"],)).fetchone()
                if target and target["is_active"]:
                    execute_workflow(conn, target, lead, trigger_event, depth=depth + 1)
                    executed_actions.append(f"branch:{target['id']}")
        conn.execute(f"RELEASE {sp}")
        status, detail = "Executed", f"{len(executed_actions)} action(s) executed"
        record_activity(conn, lead["id"], lead["agent_id"], "workflow", f"{wf_row['name']} · {detail}", at=now)
    except Exception as exc:
        conn.execute(f"ROLLBACK TO {sp}")
        conn.execute(f"RELEASE {sp}")
        status, detail = "Failed", f"{type(exc).__name__}: {str(exc)[:180]}"
    conn.execute(
        """INSERT INTO workflow_runs(id,workflow_id,workflow_version,lead_id,trigger_event,status,detail,actions_json,depth,created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (make_id("wfr"), wf_row["id"], int(wf_row["version"]), lead["id"], trigger_event, status, detail,
         json.dumps(executed_actions, ensure_ascii=False), depth, now),
    )
    return status


def run_workflows_for_event(conn: sqlite3.Connection, event: str, lead_id: str) -> None:
    if not current_app.config.get("AUTOMATION_ENABLED"):
        return
    from .monitoring import is_subsystem_paused
    if is_subsystem_paused(conn, "workflows"):
        return
    lead = conn.execute(
        """SELECT l.*, coalesce(p.is_won OR p.is_lost, 0) AS closed
           FROM leads l LEFT JOIN pipeline_stages p ON p.name=l.status WHERE l.id=?""",
        (lead_id,),
    ).fetchone()
    if lead is None:
        return
    rows = conn.execute(
        "SELECT * FROM workflows WHERE is_active=1 AND trigger_type=? ORDER BY created_at ASC",
        (event,),
    ).fetchall()
    for row in rows:
        execute_workflow(conn, row, lead, event)


# ---------------------------------------------------------------------------
# Natural-language AI-assisted workflow drafter (deterministic local parser)
# ---------------------------------------------------------------------------

def draft_from_natural_language(conn: sqlite3.Connection, prompt: str) -> dict[str, Any]:
    text = prompt.strip()
    lower = text.lower()
    trigger = "lead_created"
    if any(k in lower for k in ("stage change", "moves to", "moved to", "status change")):
        trigger = "stage_changed"
    elif any(k in lower for k in ("no response", "unanswered", "no reply")):
        trigger = "no_response"
    elif any(k in lower for k in ("sla", "overdue")):
        trigger = "sla_breach"
    elif any(k in lower for k in ("opt out", "opt-out", "unsubscribe")):
        trigger = "opt_out"

    conditions: list[dict[str, Any]] = []
    # Score extraction
    m = re.search(r"score\s+(?:exceeds|above|over|greater than|>)\s*(\d+)", lower)
    if m:
        conditions.append({"field": "score", "op": ">", "value": int(m.group(1))})
    # Budget extraction (supports crore, lakh, million, or plain digits)
    bm = re.search(r"budget\s+(?:exceeds|above|over|greater than|>)\s*(\d+(?:\.\d+)?)\s*(crore|million|lakh|m)?", lower)
    if bm:
        num = float(bm.group(1))
        unit = (bm.group(2) or "").strip()
        if unit == "crore":
            num *= 10_000_000
        elif unit in ("million", "m"):
            num *= 1_000_000
        elif unit == "lakh":
            num *= 100_000
        conditions.append({"field": "budgetMax", "op": ">", "value": int(num)})
    if "interested" in lower and "not interested" not in lower:
        conditions.append({"field": "outcome", "op": "==", "value": "Interested"})
    if "whatsapp consent" in lower:
        conditions.append({"field": "consent.WhatsApp", "op": "==", "value": "Granted"})
    if "email consent" in lower:
        conditions.append({"field": "consent.Email", "op": "==", "value": "Granted"})
    if "sms consent" in lower:
        conditions.append({"field": "consent.SMS", "op": "==", "value": "Granted"})

    actions: list[dict[str, Any]] = []
    if "high-priority task" in lower or "high priority task" in lower or "urgent task" in lower:
        actions.append({"action": "create_task", "taskType": "Call", "priority": "High", "dueHours": 24, "title": "Follow up high-priority lead"})
    elif "task" in lower:
        actions.append({"action": "create_task", "taskType": "General", "priority": "Normal", "dueHours": 24, "title": "Follow up lead"})
    if "recommend" in lower and "propert" in lower:
        actions.append({"action": "recommend_properties", "limit": 3})
    if "whatsapp" in lower and any(k in lower for k in ("prepare", "draft", "message")):
        actions.append({"action": "create_draft", "channel": "WhatsApp", "title": "Welcome WhatsApp", "body": "Thank you for your interest. Our advisor will share matching properties shortly."})
    if "email" in lower and any(k in lower for k in ("prepare", "draft", "message")):
        actions.append({"action": "create_draft", "channel": "Email", "title": "Property follow-up", "body": "Thank you for your inquiry. Please find our recommended options soon."})
    if "notify" in lower:
        actions.append({"action": "notify", "title": "Workflow alert", "body": text[:300]})
    if not actions:
        actions.append({"action": "notify", "title": "Review lead", "body": text[:300]})

    logic = "OR" if (" or " in lower and " and " not in lower) else "AND"
    draft = {
        "name": "AI draft: " + (text[:60] + ("…" if len(text) > 60 else "")),
        "description": "Generated from natural language — review and confirm before activating.",
        "triggerType": trigger,
        "condition": {"logic": logic, "conditions": conditions} if conditions else {},
        "actions": actions,
        "branches": [],
        "delayHours": 0,
        "maxExecutions": 5,
        "isActive": False,
        "aiGenerated": True,
        "aiConfirmed": False,
    }
    errors, contradictions = validate_workflow_spec(conn, draft)
    draft["valid"] = not errors and not contradictions
    draft["errors"] = errors
    draft["contradictions"] = contradictions
    draft["requiresConfirmation"] = True
    return draft


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

LEADS_SQL = """SELECT l.*, coalesce(p.is_won OR p.is_lost, 0) AS closed
               FROM leads l LEFT JOIN pipeline_stages p ON p.name=l.status"""


def register_workflows(app) -> None:
    @app.get("/api/workflows")
    @require_auth
    def list_workflows():
        require_admin()
        conn = get_db()
        rows = conn.execute("SELECT * FROM workflows ORDER BY updated_at DESC, name COLLATE NOCASE").fetchall()
        return jsonify([serialize_workflow(conn, r) for r in rows])

    @app.post("/api/workflows/ai-draft")
    @require_auth
    def ai_draft_workflow():
        require_admin()
        data = parse_json_object()
        prompt = clean_text(data.get("prompt"), "Prompt", required=True, max_length=2000)
        return jsonify(draft_from_natural_language(get_db(), prompt))

    @app.post("/api/workflows")
    @require_auth
    def create_workflow():
        require_admin()
        data = parse_json_object()
        name = clean_text(data.get("name"), "Workflow name", required=True, max_length=160)
        description = clean_text(data.get("description"), "Description", max_length=1000)
        trigger = clean_text(data.get("triggerType"), "Trigger", required=True, max_length=60)
        condition = data.get("condition") if isinstance(data.get("condition"), dict) else {}
        actions = data.get("actions") if isinstance(data.get("actions"), list) else []
        branches = data.get("branches") if isinstance(data.get("branches"), list) else []
        delay_hours = parse_integer(data.get("delayHours", 0), "Delay hours", minimum=0, maximum=8760, default=0)
        max_exec = parse_integer(data.get("maxExecutions", 5), "Max executions", minimum=1, maximum=100, default=5)
        ai_generated = 1 if data.get("aiGenerated") else 0
        ai_confirmed = 1 if data.get("aiConfirmed") else 0
        is_active = 1 if data.get("isActive") else 0

        spec = {
            "triggerType": trigger, "condition": condition, "actions": actions, "branches": branches,
            "delayHours": delay_hours, "maxExecutions": max_exec,
        }
        now = iso_datetime()
        wf_id = make_id("wf")
        with transaction() as conn:
            errors, contradictions = validate_workflow_spec(conn, spec)
            if is_active and (errors or contradictions):
                raise ApiError("Cannot activate invalid workflow: " + "; ".join(errors + contradictions), 400)
            if is_active and ai_generated and not ai_confirmed:
                raise ApiError("AI-generated workflow requires administrator confirmation before activation.", 400)
            try:
                conn.execute(
                    """INSERT INTO workflows
                       (id,name,description,trigger_type,condition_json,actions_json,branches_json,
                        delay_hours,max_executions,version,is_active,ai_generated,ai_confirmed,created_by,created_at,updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,1,?,?,?,?,?,?)""",
                    (wf_id, name, description, trigger, json.dumps(condition, ensure_ascii=False),
                     json.dumps(actions, ensure_ascii=False), json.dumps(branches, ensure_ascii=False),
                     delay_hours, max_exec, is_active, ai_generated, ai_confirmed, current_user()["id"], now, now),
                )
            except sqlite3.IntegrityError:
                raise ApiError(f"Workflow '{name}' already exists.", 409) from None
            row = conn.execute("SELECT * FROM workflows WHERE id=?", (wf_id,)).fetchone()
            _save_version(conn, row, "Initial version", current_user()["id"], now)
            return jsonify(serialize_workflow(conn, row)), 201

    @app.get("/api/workflows/<wf_id>")
    @require_auth
    def get_workflow(wf_id: str):
        require_admin()
        conn = get_db()
        row = conn.execute("SELECT * FROM workflows WHERE id=?", (wf_id,)).fetchone()
        if row is None:
            raise ApiError("Workflow not found.", 404)
        return jsonify(serialize_workflow(conn, row))

    @app.patch("/api/workflows/<wf_id>")
    @require_auth
    def update_workflow(wf_id: str):
        require_admin()
        data = parse_json_object()
        now = iso_datetime()
        with transaction() as conn:
            existing = conn.execute("SELECT * FROM workflows WHERE id=?", (wf_id,)).fetchone()
            if existing is None:
                raise ApiError("Workflow not found.", 404)
            snap = _snapshot_from_row(existing)
            name = clean_text(data["name"], "Workflow name", required=True, max_length=160) if "name" in data else snap["name"]
            description = clean_text(data["description"], "Description", max_length=1000) if "description" in data else snap["description"]
            trigger = clean_text(data["triggerType"], "Trigger", required=True, max_length=60) if "triggerType" in data else snap["triggerType"]
            condition = data["condition"] if "condition" in data else snap["condition"]
            actions = data["actions"] if "actions" in data else snap["actions"]
            branches = data["branches"] if "branches" in data else snap["branches"]
            delay_hours = parse_integer(data["delayHours"], "Delay hours", minimum=0, maximum=8760) if "delayHours" in data else snap["delayHours"]
            max_exec = parse_integer(data["maxExecutions"], "Max executions", minimum=1, maximum=100) if "maxExecutions" in data else snap["maxExecutions"]
            ai_generated = 1 if bool(data.get("aiGenerated", snap["aiGenerated"])) else 0
            ai_confirmed = 1 if bool(data.get("aiConfirmed", snap["aiConfirmed"])) else 0
            if data.get("confirmAi"):
                ai_confirmed = 1
            is_active = 1 if bool(data.get("isActive", bool(existing["is_active"]))) else 0

            spec = {
                "triggerType": trigger, "condition": condition, "actions": actions, "branches": branches,
                "delayHours": delay_hours, "maxExecutions": max_exec,
            }
            errors, contradictions = validate_workflow_spec(conn, spec, workflow_id=wf_id)
            if any("Circular workflow" in e for e in errors):
                raise ApiError("Circular workflow detected.", 400)
            if is_active and (errors or contradictions):
                raise ApiError("Cannot activate invalid workflow: " + "; ".join(errors + contradictions), 400)
            if is_active and ai_generated and not ai_confirmed:
                raise ApiError("AI-generated workflow requires administrator confirmation before activation.", 400)

            new_version = int(existing["version"]) + 1
            try:
                conn.execute(
                    """UPDATE workflows
                       SET name=?,description=?,trigger_type=?,condition_json=?,actions_json=?,branches_json=?,
                           delay_hours=?,max_executions=?,version=?,is_active=?,ai_generated=?,ai_confirmed=?,updated_at=?
                       WHERE id=?""",
                    (name, description, trigger, json.dumps(condition, ensure_ascii=False),
                     json.dumps(actions, ensure_ascii=False), json.dumps(branches, ensure_ascii=False),
                     delay_hours, max_exec, new_version, is_active, ai_generated, ai_confirmed, now, wf_id),
                )
            except sqlite3.IntegrityError:
                raise ApiError(f"Workflow '{name}' already exists.", 409) from None
            updated = conn.execute("SELECT * FROM workflows WHERE id=?", (wf_id,)).fetchone()
            if existing["is_active"] and not is_active:
                from .auto_messaging import cancel_pending_for_workflow
                cancel_pending_for_workflow(conn, wf_id, reason="Workflow deactivated")
                conn.execute(
                    "UPDATE scheduled_workflow_actions SET status='Cancelled', detail='Workflow deactivated', updated_at=? WHERE workflow_id=? AND status='Pending'",
                    (now, wf_id),
                )
            note = clean_text(data.get("versionNote"), "Version note", max_length=200) or f"Updated to v{new_version}"
            _save_version(conn, updated, note, current_user()["id"], now)
            return jsonify(serialize_workflow(conn, updated))

    @app.post("/api/workflows/<wf_id>/confirm-ai")
    @require_auth
    def confirm_ai_workflow(wf_id: str):
        require_admin()
        now = iso_datetime()
        with transaction() as conn:
            row = conn.execute("SELECT * FROM workflows WHERE id=?", (wf_id,)).fetchone()
            if row is None:
                raise ApiError("Workflow not found.", 404)
            conn.execute("UPDATE workflows SET ai_confirmed=1, updated_at=? WHERE id=?", (now, wf_id))
            updated = conn.execute("SELECT * FROM workflows WHERE id=?", (wf_id,)).fetchone()
            return jsonify(serialize_workflow(conn, updated))

    @app.delete("/api/workflows/<wf_id>")
    @require_auth
    def delete_workflow(wf_id: str):
        require_admin()
        with transaction() as conn:
            if not conn.execute("SELECT 1 FROM workflows WHERE id=?", (wf_id,)).fetchone():
                raise ApiError("Workflow not found.", 404)
            from .auto_messaging import cancel_pending_for_workflow
            cancel_pending_for_workflow(conn, wf_id, reason="Workflow deleted")
            conn.execute("DELETE FROM workflows WHERE id=?", (wf_id,))
        return jsonify({"deleted": True})

    @app.post("/api/workflows/<wf_id>/duplicate")
    @require_auth
    def duplicate_workflow(wf_id: str):
        require_admin()
        now = iso_datetime()
        with transaction() as conn:
            existing = conn.execute("SELECT * FROM workflows WHERE id=?", (wf_id,)).fetchone()
            if existing is None:
                raise ApiError("Workflow not found.", 404)
            base_name = existing["name"]
            candidate = f"{base_name} (copy)"
            suffix = 2
            while conn.execute("SELECT 1 FROM workflows WHERE name=? COLLATE NOCASE", (candidate,)).fetchone():
                candidate = f"{base_name} (copy {suffix})"
                suffix += 1
            new_id = make_id("wf")
            conn.execute(
                """INSERT INTO workflows
                   (id,name,description,trigger_type,condition_json,actions_json,branches_json,
                    delay_hours,max_executions,version,is_active,ai_generated,ai_confirmed,created_by,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,1,0,?,?,?,?,?)""",
                (new_id, candidate, existing["description"], existing["trigger_type"], existing["condition_json"],
                 existing["actions_json"], existing["branches_json"], existing["delay_hours"], existing["max_executions"],
                 existing["ai_generated"], existing["ai_confirmed"], current_user()["id"], now, now),
            )
            created = conn.execute("SELECT * FROM workflows WHERE id=?", (new_id,)).fetchone()
            _save_version(conn, created, f"Duplicated from {base_name}", current_user()["id"], now)
            return jsonify(serialize_workflow(conn, created)), 201

    @app.get("/api/workflows/<wf_id>/versions")
    @require_auth
    def list_workflow_versions(wf_id: str):
        require_admin()
        conn = get_db()
        if not conn.execute("SELECT 1 FROM workflows WHERE id=?", (wf_id,)).fetchone():
            raise ApiError("Workflow not found.", 404)
        rows = conn.execute(
            "SELECT * FROM workflow_versions WHERE workflow_id=? ORDER BY version DESC",
            (wf_id,),
        ).fetchall()
        return jsonify([
            {
                "id": r["id"],
                "workflowId": r["workflow_id"],
                "version": int(r["version"]),
                "snapshot": json.loads(r["snapshot_json"] or "{}"),
                "note": r["note"],
                "createdBy": r["created_by"],
                "createdAt": r["created_at"],
            }
            for r in rows
        ])

    @app.post("/api/workflows/<wf_id>/versions/<int:version>/restore")
    @require_auth
    def restore_workflow_version(wf_id: str, version: int):
        require_admin()
        now = iso_datetime()
        with transaction() as conn:
            existing = conn.execute("SELECT * FROM workflows WHERE id=?", (wf_id,)).fetchone()
            if existing is None:
                raise ApiError("Workflow not found.", 404)
            ver = conn.execute(
                "SELECT * FROM workflow_versions WHERE workflow_id=? AND version=?",
                (wf_id, version),
            ).fetchone()
            if ver is None:
                raise ApiError("Version not found.", 404)
            snap = json.loads(ver["snapshot_json"] or "{}")
            errors, contradictions = validate_workflow_spec(conn, snap, workflow_id=wf_id)
            if errors or contradictions:
                raise ApiError("Cannot restore invalid version: " + "; ".join(errors + contradictions), 400)
            new_version = int(existing["version"]) + 1
            conn.execute(
                """UPDATE workflows
                   SET name=?,description=?,trigger_type=?,condition_json=?,actions_json=?,branches_json=?,
                       delay_hours=?,max_executions=?,version=?,updated_at=?
                   WHERE id=?""",
                (snap["name"], snap.get("description", ""), snap["triggerType"],
                 json.dumps(snap.get("condition", {}), ensure_ascii=False),
                 json.dumps(snap.get("actions", []), ensure_ascii=False),
                 json.dumps(snap.get("branches", []), ensure_ascii=False),
                 int(snap.get("delayHours", 0)), int(snap.get("maxExecutions", 5)),
                 new_version, now, wf_id),
            )
            restored = conn.execute("SELECT * FROM workflows WHERE id=?", (wf_id,)).fetchone()
            _save_version(conn, restored, f"Restored from v{version}", current_user()["id"], now)
            return jsonify(serialize_workflow(conn, restored))

    @app.post("/api/workflows/<wf_id>/dry-run")
    @require_auth
    def dry_run_workflow(wf_id: str):
        require_admin()
        data = parse_json_object() if request.get_data() else {}
        conn = get_db()
        row = conn.execute("SELECT * FROM workflows WHERE id=?", (wf_id,)).fetchone()
        if row is None:
            raise ApiError("Workflow not found.", 404)
        lead_id = data.get("leadId")
        if lead_id is not None:
            get_visible_lead(conn, clean_text(lead_id, "Lead ID", required=True))
            leads = conn.execute(LEADS_SQL + " WHERE l.id=?", (lead_id,)).fetchall()
        else:
            leads = conn.execute(LEADS_SQL).fetchall()
        matched_ids: list[str] = []
        reasons: dict[str, int] = {}
        for lead in leads:
            ok, reason = evaluate_lead(conn, row, lead)
            if ok:
                matched_ids.append(lead["id"])
            else:
                reasons[reason] = reasons.get(reason, 0) + 1
        return jsonify({
            "workflowId": wf_id,
            "matched": len(matched_ids),
            "skipped": sum(reasons.values()),
            "matchedLeadIds": matched_ids[:50],
            "reasons": reasons,
        })

    @app.post("/api/workflows/<wf_id>/execute")
    @require_auth
    def manual_execute_workflow(wf_id: str):
        require_admin()
        if not current_app.config.get("AUTOMATION_ENABLED"):
            raise ApiError("Automation is disabled.", 409)
        data = parse_json_object() if request.get_data() else {}
        with transaction() as conn:
            row = conn.execute("SELECT * FROM workflows WHERE id=?", (wf_id,)).fetchone()
            if row is None:
                raise ApiError("Workflow not found.", 404)
            if not row["is_active"]:
                raise ApiError("Activate the workflow before executing it.", 409)
            lead_id = data.get("leadId")
            leads = conn.execute(LEADS_SQL + " WHERE l.id=?", (lead_id,)).fetchall() if lead_id else conn.execute(LEADS_SQL).fetchall()
            counts = {"executed": 0, "skipped": 0, "blocked": 0, "failed": 0}
            for lead in leads:
                status = execute_workflow(conn, row, lead, "manual")
                counts[status.lower()] = counts.get(status.lower(), 0) + 1
            return jsonify(counts)

    @app.get("/api/workflows/<wf_id>/runs")
    @require_auth
    def list_workflow_runs(wf_id: str):
        require_admin()
        rows = get_db().execute(
            """SELECT r.*, w.name AS workflow_name, l.name AS lead_name
               FROM workflow_runs r
               JOIN workflows w ON w.id=r.workflow_id
               LEFT JOIN leads l ON l.id=r.lead_id
               WHERE r.workflow_id=? ORDER BY r.created_at DESC, r.rowid DESC LIMIT 200""",
            (wf_id,),
        ).fetchall()
        return jsonify([_serialize_run(r) for r in rows])

    @app.get("/api/workflow-runs")
    @require_auth
    def list_all_workflow_runs():
        require_admin()
        rows = get_db().execute(
            """SELECT r.*, w.name AS workflow_name, l.name AS lead_name
               FROM workflow_runs r
               JOIN workflows w ON w.id=r.workflow_id
               LEFT JOIN leads l ON l.id=r.lead_id
               ORDER BY r.created_at DESC, r.rowid DESC LIMIT 200"""
        ).fetchall()
        return jsonify([_serialize_run(r) for r in rows])
