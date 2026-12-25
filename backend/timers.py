"""Minute-based internal automation. Each source event has one durable audit key."""
from collections import Counter, defaultdict
from datetime import timedelta
import hashlib
import threading
import time

from flask import current_app, jsonify

from .app import ApiError, create_notification, iso_datetime, serialize_automation_rule, utc_now
from .auth_routes import require_admin, require_auth
from .automation import LEADS, evaluate, execute, invalid
from .messaging import transaction

TIMERS = ("no_response", "sla_breach")


def incidents(conn, now, policy):
    due = defaultdict(list)
    if not policy:
        return due
    cutoff = iso_datetime(now - timedelta(hours=policy["followup_overdue_hours"]))
    for table, kind, field, states in (
        ("tasks", "task", "title", ("Pending", "InProgress")),
        ("followups", "followup", "type", ("Pending", "Pending")),
    ):
        for row in conn.execute(f"""SELECT id,lead_id,due_at,{field} AS label FROM {table}
                WHERE status IN (?,?) AND due_at<=?""", (*states, cutoff)):
            due[row["lead_id"]].append(dict(kind=kind, ref=row["id"], at=row["due_at"],
                title="Overdue task" if kind == "task" else "Overdue follow-up", label=row["label"]))
    return due


def unanswered(conn, lead, rule, now):
    sent = lead["last_outbound_at"]
    if not sent:
        return "No outbound contact"
    if sent < (lead["stage_entered_at"] or lead["created_at"]):
        return "Previous stage"
    if (lead["last_inbound_at"] or "") >= sent:
        return "Reply received"
    if sent > iso_datetime(now - timedelta(hours=rule["condition"].get("hours", 48))):
        return "Waiting for reply"
    if conn.execute("""SELECT 1 FROM followups WHERE lead_id=? AND completed_at>=?
        AND (customer_response NOT IN ('','Pending Response') OR outcome IN
        ('Interested','Not Interested','Callback Scheduled'))""", (lead["id"], sent)).fetchone():
        return "Response logged"
    if conn.execute("SELECT 1 FROM followups WHERE lead_id=? AND status='Pending'", (lead["id"],)).fetchone():
        return "Follow-up already scheduled"
    return ""


def inspect_rule(conn, rule, lead_id=None, *, commit=False):
    now = utc_now()
    reasons = Counter()
    matched = failed = 0
    sla = rule["triggerType"] == "sla_breach"
    policy = conn.execute("SELECT * FROM sla_policies WHERE is_active=1 ORDER BY created_at LIMIT 1").fetchone() if sla else None
    due = incidents(conn, now, policy)
    rows = conn.execute(LEADS + " WHERE l.id=?", (lead_id,)) if lead_id else conn.execute(LEADS)
    for lead in rows:
        reason = evaluate(rule, lead)
        if reason:
            reasons[reason] += 1
            continue
        lid = lead["id"]
        if sla:
            if not policy:
                reasons["No active SLA policy"] += 1
                continue
            events = due[lid]
            entered = lead["stage_entered_at"] or lead["created_at"]
            if (entered <= iso_datetime(now - timedelta(hours=policy["first_response_hours"]))
                    and (lead["last_outbound_at"] or "") < entered):
                events.append(dict(kind="first", ref=lid, at=entered, title="First response SLA breached",
                                   label=lead["status"]))
            if not events:
                reasons["Within SLA"] += 1
                continue
        else:
            reason = unanswered(conn, lead, rule, now)
            if reason:
                reasons[reason] += 1
                continue
            events = [dict(kind="unanswered", ref=lid, at=lead["last_outbound_at"])]
        for event in events:
            key = "|".join((rule["id"], lid, event["kind"], event["ref"], event["at"]))
            run_id = "run_" + hashlib.sha256(key.encode()).hexdigest()
            if conn.execute("SELECT 1 FROM automation_runs WHERE id=?", (run_id,)).fetchone():
                reasons["Already processed"] += 1
                continue
            if not commit and rule["action"].get("action") == "send_message":
                from .auto_messaging import check_lead_message_eligibility
                res = check_lead_message_eligibility(conn, rule, lead, now=now)
                if not res["ok"]:
                    reasons[res["reason"]] += 1
                    continue
                if res["outcome"] != "Queued" and res["reason"]:
                    reasons[res["reason"]] += 1
            matched += 1
            if commit:
                if sla:
                    event["admin"] = policy["escalate_to_admin"]
                if execute(conn, rule, lead, run_id, event if sla else None,
                           event_ref=event["ref"] + "|" + event["at"]) == "Failed":
                    failed += 1
    return dict(matched=matched, skipped=sum(reasons.values()), reasons=dict(reasons), failed=failed,
                executionEnabled=rule.get("executionEnabled", False), action=rule["action"].get("action"))


def escalate(conn, lead, event):
    # Share notification IDs with the existing on-demand SLA reminders.
    owner, lid = lead["agent_id"], lead["id"]
    body = lead["name"] + " · " + event["label"]
    prefix = {"first":"sla_first_", "task":"task_escal_", "followup":"fu_escal_"}[event["kind"]]
    base = prefix + event["ref"]
    if event["kind"] == "first":
        base += "_" + event["at"]
    owner_id = "task_due_" + event["ref"] if event["kind"] == "task" else base
    create_notification(conn, owner, lid, "sla", event["title"], body, notification_id=owner_id)
    if event["admin"]:
        for admin in conn.execute("SELECT id FROM users WHERE active=1 AND role='admin' AND id<>?", (owner,)):
            create_notification(conn, admin["id"], lid, "sla", event["title"] + " (escalated)", body,
                                notification_id=base + "_a" + admin["id"])


def sweep():
    if not current_app.config["AUTOMATION_ENABLED"]:
        return dict(executed=0, failed=0)
    executed = failed = 0
    with transaction() as conn:
        from .monitoring import is_subsystem_paused
        if is_subsystem_paused(conn, "global"):
            return dict(executed=0, failed=0, paused=True)
        rows = conn.execute("""SELECT * FROM automation_rules WHERE is_active=1
                            AND trigger_type IN (?,?) ORDER BY created_at,id""", TIMERS).fetchall()
        for row in rows:
            rule = serialize_automation_rule(row)
            if invalid(rule):
                continue
            result = inspect_rule(conn, rule, commit=True)
            executed += result["matched"] - result["failed"]
            failed += result["failed"]
    return dict(executed=executed, failed=failed)


def worker(app):
    while True:
        with app.app_context():
            try:
                sweep()
            except Exception:
                app.logger.exception("Automation timer check failed")
            if app.config.get("AUTO_MESSAGING_ENABLED"):
                try:
                    from .auto_messaging import process_queue
                    process_queue()
                except Exception:
                    app.logger.exception("Auto-messaging queue check failed")
            if app.config.get("AUTOMATION_ENABLED"):
                try:
                    from .nurturing import process_nurture
                    process_nurture()
                except Exception:
                    app.logger.exception("Nurture sequence check failed")
                try:
                    from .workflows import process_due_workflow_actions
                    with transaction() as conn:
                        process_due_workflow_actions(conn)
                except Exception:
                    app.logger.exception("Delayed workflow action check failed")
                try:
                    from .scheduling import process_due_reminders
                    with transaction() as conn:
                        process_due_reminders(conn)
                except Exception:
                    app.logger.exception("Appointment reminder check failed")
        time.sleep(60)


def start_scheduler(app):
    if app.config["AUTOMATION_ENABLED"]:
        threading.Thread(target=worker, args=(app,), daemon=True, name="automation-timers").start()


def register_timers(app):
    @app.cli.command("automation-worker")
    def automation_worker():
        if not app.config["AUTOMATION_ENABLED"]:
            raise RuntimeError("Set ESTATEIQ_AUTOMATION_ENABLED=1 before starting the worker.")
        worker(app)

    @app.post("/api/automation/check-due")
    @require_auth
    def check_due():
        require_admin()
        if not app.config["AUTOMATION_ENABLED"]:
            raise ApiError("Automation is disabled.", 409)
        return jsonify(sweep())
