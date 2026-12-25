"""Phase 5.1–5.3: transactional CRM automation and guarded outbound message enqueueing."""
import sqlite3
from datetime import timedelta

from flask import current_app

from .app import (ApiError, create_notification, iso_datetime, make_id, record_activity,
                  serialize_automation_rule, utc_now)

EVENTS = {"lead_created", "stage_changed", "opt_out", "no_response", "sla_breach"}
TASK_TYPES = {"Call", "WhatsApp", "SMS", "Email", "Meeting", "Site Visit", "Document", "Escalation", "General"}


def invalid(rule):
    event, condition, action = rule["triggerType"], rule["condition"], rule["action"]
    if event not in EVENTS:
        return "Trigger not available yet"
    allowed = {"stage", "minScore"}
    if event == "no_response":
        allowed.add("hours")
    if not isinstance(condition, dict) or condition.keys() - allowed:
        return "Unsupported condition"
    threshold = condition.get("minScore", 0)
    if type(threshold) is not int or not 0 <= threshold <= 100:
        return "Minimum score must be an integer from 0 to 100"
    if not isinstance(action, dict):
        return "Invalid action"
    kind = action.get("action")
    if event == "no_response":
        wait = condition.get("hours", 48)
        if type(wait) is not int or not 1 <= wait <= 8760:
            return "Wait must be 1 to 8760 hours"
    if event == "sla_breach" and kind != "notify":
        return "SLA escalation requires notify"
    if kind in ("create_task", "create_followup"):
        hours = action.get("dueHours", 24)
        if type(hours) is not int or not 1 <= hours <= 8760:
            return "Invalid deadline"
        if kind == "create_followup" and action.get("type", "Call") not in ("Call", "WhatsApp", "Email"):
            return "Choose Call, WhatsApp or Email"
        if action.get("taskType", "General") not in tuple(TASK_TYPES):
            return "Invalid task type"
    elif kind == "create_draft":
        if action.get("channel") not in ("Email", "SMS", "WhatsApp"):
            return "Choose a draft channel"
    elif kind == "set_dnc":
        if event != "opt_out":
            return "Contact blocking requires an opt-out event"
    elif kind == "send_message":
        if event in ("opt_out", "sla_breach"):
            return "Cannot send automated messages on this event"
        from .auto_messaging import validate_send_action
        err = validate_send_action(action)
        if err:
            return err
    elif kind != "notify":
        return "Action disabled or unsupported"
    for key, limit in (("title", 200), ("body", 4000)):
        if key in action and (not isinstance(action[key], str) or not action[key].strip() or len(action[key]) > limit):
            return "Invalid " + key
    return ""


def describe(conn, row):
    rule = serialize_automation_rule(row)
    blocked = invalid(rule)
    if not blocked and rule["action"].get("action") == "send_message":
        from .auto_messaging import check_template_for_rule, get_settings, _effective_mode
        _, tpl_err = check_template_for_rule(conn, rule["action"])
        if tpl_err:
            blocked = tpl_err
        else:
            settings = get_settings(conn)
            if _effective_mode(rule["action"], settings) == "automatic":
                if settings["kill_switch"] or not current_app.config.get("AUTO_MESSAGING_ENABLED"):
                    blocked = "Kill switch active or auto-messaging disabled"
    rule["blockedReason"] = blocked
    rule["engineEnabled"] = current_app.config["AUTOMATION_ENABLED"]
    rule["executionEnabled"] = bool(rule["isActive"] and rule["engineEnabled"] and not rule["blockedReason"])
    last = conn.execute("""SELECT status,detail,created_at AS createdAt FROM automation_runs
                          WHERE rule_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1""", (row["id"],)).fetchone()
    rule["lastRun"] = dict(last) if last else None
    return rule


def evaluate(rule, lead):
    reason = invalid(rule)
    if reason:
        return reason
    cond = rule["condition"]
    if cond.get("stage", lead["status"]) != lead["status"]:
        return "Stage does not match"
    if lead["score"] < cond.get("minScore", 0):
        return "Score below threshold"
    if rule["triggerType"] in ("no_response", "sla_breach") or rule["action"]["action"] in (
            "create_task", "create_draft", "create_followup"):
        if lead["do_not_contact"] or rule["triggerType"] == "opt_out":
            return "Contact blocked"
        if lead["closed"]:
            return "Lead closed"
    return ""


LEADS = """SELECT l.*,coalesce(p.is_won OR p.is_lost,0) AS closed FROM leads l
           LEFT JOIN pipeline_stages p ON p.name=l.status"""


def preview(conn, row, lead_id=None):
    rule = describe(conn, row)
    if rule["triggerType"] in ("no_response", "sla_breach"):
        from .timers import inspect_rule
        return inspect_rule(conn, rule, lead_id)
    rows = conn.execute(LEADS + " WHERE l.id=?", (lead_id,)) if lead_id else conn.execute(LEADS)
    reasons, matched = {}, 0
    is_send = rule["action"].get("action") == "send_message"
    check_msg = None
    if is_send:
        from .auto_messaging import check_lead_message_eligibility
        check_msg = check_lead_message_eligibility
    for lead in rows:
        reason = evaluate(rule, lead)
        if reason:
            reasons[reason] = reasons.get(reason, 0) + 1
            continue
        if is_send:
            res = check_msg(conn, rule, lead)
            if not res["ok"]:
                reasons[res["reason"]] = reasons.get(res["reason"], 0) + 1
                continue
            if res["outcome"] != "Queued" and res["reason"]:
                reasons[res["reason"]] = reasons.get(res["reason"], 0) + 1
        matched += 1
    return dict(matched=matched, skipped=sum(reasons.values()), reasons=reasons,
                executionEnabled=rule["executionEnabled"], action=rule["action"].get("action"))


def apply(conn, rule, lead, *, event_ref=None):
    action = rule["action"]
    kind = action["action"]
    lid, owner, now = lead["id"], lead["agent_id"], iso_datetime()
    title = action.get("title", rule["name"])
    if kind == "send_message":
        from .auto_messaging import enqueue_for_rule
        return enqueue_for_rule(conn, rule, lead, event_ref=event_ref)
    if kind == "create_task":
        due = iso_datetime(utc_now() + timedelta(hours=action.get("dueHours", 24)))
        conn.execute("""INSERT INTO tasks(id,lead_id,agent_id,title,type,priority,due_at,created_at,updated_at)
                     VALUES (?,?,?,?,?,?,?,?,?)""", (make_id("task"), lid, owner, title,
                     action.get("taskType", "General"), lead["priority"], due, now, now))
    elif kind == "create_followup":
        due = iso_datetime(utc_now() + timedelta(hours=action.get("dueHours", 24)))
        conn.execute("""INSERT INTO followups(id,lead_id,agent_id,type,due_at,status,notes,created_at)
                     VALUES (?,?,?,?,?,'Pending',?,?)""", (make_id("fu"), lid, owner,
                     action.get("type", "Call"), due, action.get("body", title), now))
    elif kind == "create_draft":
        body = action.get("body", "Thank you for your inquiry. What would you like to know about the property?")
        conn.execute("""INSERT INTO communications(id,lead_id,agent_id,channel,direction,status,subject,body,
                     occurred_at,created_at,updated_at) VALUES (?,?,?,?,'Outbound','Draft',?,?,?,?,?)""",
                     (make_id("comm"), lid, owner, action["channel"], title, body, now, now, now))
    elif kind == "notify":
        create_notification(conn, owner, lid, "automation", title, action.get("body", ""))
    elif kind == "set_dnc":
        conn.execute("UPDATE leads SET do_not_contact=1 WHERE id=?", (lid,))
    else:
        raise ValueError()
    record_activity(conn, lid, owner, "automation", rule["name"] + " · " + kind, at=now)
    return "Executed", kind


def run(conn, event, lead_id, *, event_ref=None):
    if not current_app.config["AUTOMATION_ENABLED"]:
        return
    lead = conn.execute(LEADS + " WHERE l.id=?", (lead_id,)).fetchone()
    rules = conn.execute("SELECT * FROM automation_rules WHERE is_active=1 AND trigger_type=?", (event,)).fetchall()
    for row in rules:
        execute(conn, serialize_automation_rule(row), lead, make_id("run"), event_ref=event_ref)
    from .workflows import run_workflows_for_event
    run_workflows_for_event(conn, event, lead_id)


def execute(conn, rule, lead, run_id, breach=None, *, event_ref=None):
    conn.execute("SAVEPOINT rule_action")
    try:
        reason = evaluate(rule, lead)
        if reason:
            status, detail = "Skipped", reason
        else:
            if breach:
                from .timers import escalate
                escalate(conn, lead, breach)
                status, detail = "Executed", breach["title"]
            else:
                status, detail = apply(conn, rule, lead, event_ref=event_ref)
    except (ApiError, sqlite3.IntegrityError, ValueError, TypeError, KeyError) as error:
        conn.execute("ROLLBACK TO rule_action")
        status, detail = "Failed", type(error).__name__
    finally:
        conn.execute("RELEASE rule_action")
    conn.execute("""INSERT INTO automation_runs(id,rule_id,lead_id,status,detail,created_at)
                 VALUES (?,?,?,?,?,?)""", (run_id, rule["id"], lead["id"], status, detail, iso_datetime()))
    return status
