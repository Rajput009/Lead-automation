"""Phase 5.8 — Central automation monitoring, traces, provider health, AI spend, retries & recovery."""
from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from flask import jsonify, request

from .app import ApiError, clean_text, iso_datetime, make_id, parse_integer, parse_json_object
from .auth_routes import current_user, require_admin, require_auth
from .db import get_db
from .messaging import transaction


def _ensure_controls(conn: sqlite3.Connection) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM automation_controls WHERE id='default'").fetchone()
    if row is None:
        now = iso_datetime()
        conn.execute(
            """INSERT OR IGNORE INTO automation_controls
               (id,global_pause,auto_messaging_paused,nurturing_paused,workflows_paused,
                scheduling_reminders_paused,routing_paused,daily_ai_budget_usd,stuck_threshold_minutes,
                updated_by,updated_at)
               VALUES ('default',0,0,0,0,0,0,25.0,15,NULL,?)""",
            (now,),
        )
        row = conn.execute("SELECT * FROM automation_controls WHERE id='default'").fetchone()
    return row


def serialize_controls(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "globalPause": bool(row["global_pause"]),
        "autoMessagingPaused": bool(row["auto_messaging_paused"]),
        "nurturingPaused": bool(row["nurturing_paused"]),
        "workflowsPaused": bool(row["workflows_paused"]),
        "schedulingRemindersPaused": bool(row["scheduling_reminders_paused"]),
        "routingPaused": bool(row["routing_paused"]),
        "dailyAiBudgetUsd": float(row["daily_ai_budget_usd"]),
        "stuckThresholdMinutes": int(row["stuck_threshold_minutes"]),
        "updatedBy": row["updated_by"],
        "updatedAt": row["updated_at"],
    }


def is_subsystem_paused(conn: sqlite3.Connection, subsystem: str) -> bool:
    ctrl = _ensure_controls(conn)
    if ctrl["global_pause"]:
        return True
    col = {
        "auto_messaging": "auto_messaging_paused",
        "nurturing": "nurturing_paused",
        "workflows": "workflows_paused",
        "scheduling": "scheduling_reminders_paused",
        "routing": "routing_paused",
    }.get(subsystem)
    return bool(ctrl[col]) if col else False


def classify_error(error: str | BaseException, *, code: str = "") -> dict[str, Any]:
    """Classify provider/runtime failures into health status, alert severity, ambiguity & backoff."""
    text = f"{code} {type(error).__name__ if isinstance(error, BaseException) else ''} {error}".lower()
    if isinstance(error, sqlite3.OperationalError) or "database is locked" in text or "db_locked" in text:
        return {"kind": "DbUnavailable", "healthStatus": "Degraded", "errorCode": "db_locked",
                "severity": "Warning", "ambiguous": False, "haltAutoRetry": False, "backoffSeconds": 15}
    if "429" in text or "rate limit" in text or "too many requests" in text:
        return {"kind": "RateLimited", "healthStatus": "RateLimited", "errorCode": "429",
                "severity": "Warning", "ambiguous": False, "haltAutoRetry": False, "backoffSeconds": 60}
    if any(tok in text for tok in ("401", "403", "expired", "invalid api key", "unauthorized", "invalid_credentials")):
        return {"kind": "AuthError", "healthStatus": "AuthError", "errorCode": "401",
                "severity": "Critical", "ambiguous": False, "haltAutoRetry": True, "backoffSeconds": 0}
    if any(tok in text for tok in ("timeout", "timed out", "connection reset", "network", "eof", "502", "503", "504", "ambiguous")):
        return {"kind": "NetworkAmbiguous", "healthStatus": "Down", "errorCode": "network_timeout",
                "severity": "Critical", "ambiguous": True, "haltAutoRetry": True, "backoffSeconds": 0}
    return {"kind": "Error", "healthStatus": "Degraded", "errorCode": code or "unknown",
            "severity": "Warning", "ambiguous": False, "haltAutoRetry": False, "backoffSeconds": 30}


def run_with_db_retry(fn: Callable[[], Any], *, retries: int = 2, delay_s: float = 0.05, sleep_fn: Callable[[float], None] = time.sleep) -> Any:
    """Retry transient SQLite OperationalError locks before surfacing a clean failure."""
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            return fn()
        except sqlite3.OperationalError as exc:
            last_exc = exc
            if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                raise
            if attempt < retries:
                sleep_fn(delay_s * (attempt + 1))
    assert last_exc is not None
    raise last_exc


def record_trace(
    conn: sqlite3.Connection,
    *,
    trace_id: str,
    subsystem: str,
    stage: str,
    status: str,
    entity_id: str = "",
    lead_id: str | None = None,
    error_code: str = "",
    detail: str = "",
    duration_ms: int = 0,
    now: str | None = None,
) -> str:
    row_id = make_id("trc")
    conn.execute(
        """INSERT INTO automation_traces
           (id,trace_id,subsystem,entity_id,lead_id,stage,status,error_code,detail,duration_ms,created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (row_id, trace_id, subsystem, entity_id, lead_id, stage, status, error_code, detail[:500], int(duration_ms), now or iso_datetime()),
    )
    return row_id


def raise_alert(
    conn: sqlite3.Connection,
    *,
    severity: str,
    kind: str,
    subsystem: str,
    message: str,
    entity_id: str = "",
    now: str | None = None,
) -> str:
    aid = make_id("alt")
    conn.execute(
        """INSERT INTO automation_alerts(id,severity,kind,subsystem,entity_id,message,acknowledged_by,acknowledged_at,created_at)
           VALUES (?,?,?,?,?,?,NULL,NULL,?)""",
        (aid, severity, kind, subsystem, entity_id, message[:500], now or iso_datetime()),
    )
    return aid


def record_provider_event(
    conn: sqlite3.Connection,
    provider: str,
    *,
    ok: bool,
    error: str | BaseException = "",
    error_code: str = "",
    subsystem: str = "provider",
    entity_id: str = "",
    lead_id: str | None = None,
    now: str | None = None,
) -> dict[str, Any]:
    """Update durable provider health, raise alerts, and optionally enqueue a safe retry item."""
    now_iso = now or iso_datetime()
    now_dt = datetime.fromisoformat(now_iso.replace("Z", "+00:00"))
    cur = conn.execute("SELECT * FROM provider_health WHERE provider=?", (provider,)).fetchone()
    if ok:
        conn.execute(
            """INSERT INTO provider_health(provider,status,error_count,last_error_code,last_error,last_success_at,last_failure_at,cooldown_until,updated_at)
               VALUES (?,'Healthy',0,'','',?,NULL,NULL,?)
               ON CONFLICT(provider) DO UPDATE SET status='Healthy', error_count=0, last_error_code='',
                   last_error='', last_success_at=excluded.last_success_at, cooldown_until=NULL, updated_at=excluded.updated_at""",
            (provider, now_iso, now_iso),
        )
        return {"provider": provider, "status": "Healthy"}

    info = classify_error(error, code=error_code)
    err_text = str(error)[:300]
    err_count = int(cur["error_count"]) + 1 if cur else 1
    cooldown = iso_datetime(now_dt + timedelta(seconds=info["backoffSeconds"])) if info["backoffSeconds"] > 0 else None
    conn.execute(
        """INSERT INTO provider_health(provider,status,error_count,last_error_code,last_error,last_success_at,last_failure_at,cooldown_until,updated_at)
           VALUES (?,?,?,?,?,NULL,?,?,?)
           ON CONFLICT(provider) DO UPDATE SET status=excluded.status, error_count=excluded.error_count,
               last_error_code=excluded.last_error_code, last_error=excluded.last_error,
               last_failure_at=excluded.last_failure_at, cooldown_until=excluded.cooldown_until, updated_at=excluded.updated_at""",
        (provider, info["healthStatus"], err_count, info["errorCode"], err_text, now_iso, cooldown, now_iso),
    )
    raise_alert(
        conn, severity=info["severity"], kind=info["kind"], subsystem=subsystem,
        entity_id=entity_id or provider,
        message=f"Provider {provider} reported {info['kind']} ({info['errorCode']}): {err_text}",
        now=now_iso,
    )
    retry_id = None
    if entity_id:
        retry_status = "NeedsReview" if info["ambiguous"] else ("Halted" if info["haltAutoRetry"] else "Pending")
        next_at = cooldown or now_iso
        retry_id = make_id("rty")
        conn.execute(
            """INSERT INTO retry_queue
               (id,subsystem,entity_id,lead_id,status,attempt,max_attempts,next_retry_at,ambiguous,error_code,last_error,payload_json,created_at,updated_at)
               VALUES (?,?,?,?,?,1,3,?,?,?,?,?,?,?)""",
            (retry_id, subsystem, entity_id, lead_id, retry_status, next_at,
             int(info["ambiguous"]), info["errorCode"], err_text,
             json.dumps({"provider": provider}), now_iso, now_iso),
        )
        record_trace(
            conn, trace_id=f"{subsystem}:{entity_id}", subsystem=subsystem, stage="provider_call",
            status="NeedsReconciliation" if info["ambiguous"] else "Failed",
            entity_id=entity_id, lead_id=lead_id, error_code=info["errorCode"], detail=err_text, now=now_iso,
        )
    return {"provider": provider, "status": info["healthStatus"], "classification": info, "retryId": retry_id}


def record_ai_usage(
    conn: sqlite3.Connection,
    *,
    subsystem: str,
    provider: str,
    model: str = "",
    input_tokens: int = 0,
    output_tokens: int = 0,
    cost_usd: float = 0.0,
    lead_id: str | None = None,
    trace_id: str = "",
    now: str | None = None,
) -> dict[str, Any]:
    now_iso = now or iso_datetime()
    uid = make_id("aiu")
    conn.execute(
        """INSERT INTO ai_usage_ledger(id,subsystem,provider,model,input_tokens,output_tokens,cost_usd,lead_id,trace_id,created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (uid, subsystem, provider, model, int(input_tokens), int(output_tokens), float(cost_usd), lead_id, trace_id, now_iso),
    )
    ctrl = _ensure_controls(conn)
    today = now_iso[:10]
    total_today = float(
        conn.execute("SELECT COALESCE(SUM(cost_usd),0) FROM ai_usage_ledger WHERE substr(created_at,1,10)=?", (today,)).fetchone()[0]
    )
    budget = float(ctrl["daily_ai_budget_usd"])
    if budget > 0 and total_today >= budget:
        raise_alert(
            conn, severity="Critical", kind="ai_budget_exceeded", subsystem="ai_spend",
            entity_id=today, message=f"Daily AI spend (${total_today:.4f}) reached budget (${budget:.2f}).",
            now=now_iso,
        )
    return {"id": uid, "todaySpendUsd": round(total_today, 6), "dailyBudgetUsd": budget}


def detect_stuck_items(conn: sqlite3.Connection, *, now: str | None = None) -> dict[str, Any]:
    """Recover stale Processing items safely into NeedsReconciliation (never blind auto-resend)."""
    now_iso = now or iso_datetime()
    now_dt = datetime.fromisoformat(now_iso.replace("Z", "+00:00"))
    ctrl = _ensure_controls(conn)
    threshold_min = int(ctrl["stuck_threshold_minutes"])
    cutoff = iso_datetime(now_dt - timedelta(minutes=threshold_min))

    stuck_queue = conn.execute(
        "SELECT * FROM auto_message_queue WHERE status='Processing' AND updated_at<=?",
        (cutoff,),
    ).fetchall()
    recovered_queue = 0
    for item in stuck_queue:
        conn.execute(
            """UPDATE auto_message_queue
               SET status='NeedsReconciliation', reason='Worker interrupted during Processing — reconcile before retrying', updated_at=?
               WHERE id=? AND status='Processing'""",
            (now_iso, item["id"]),
        )
        conn.execute(
            """INSERT INTO retry_queue
               (id,subsystem,entity_id,lead_id,status,attempt,max_attempts,next_retry_at,ambiguous,error_code,last_error,payload_json,created_at,updated_at)
               VALUES (?,'auto_messaging',?,?,'NeedsReview',1,3,?,1,'worker_crash','Worker crashed while Processing','{}',?,?)""",
            (make_id("rty"), item["id"], item["lead_id"], now_iso, now_iso, now_iso),
        )
        record_trace(
            conn, trace_id=f"auto_messaging:{item['id']}", subsystem="auto_messaging", stage="worker_crash_recovery",
            status="NeedsReconciliation", entity_id=item["id"], lead_id=item["lead_id"],
            error_code="worker_crash", detail=f"Stale Processing item older than {threshold_min}m moved to NeedsReconciliation",
            now=now_iso,
        )
        raise_alert(
            conn, severity="Critical", kind="stuck_worker", subsystem="auto_messaging",
            entity_id=item["id"],
            message=f"Queued message {item['id']} was stuck in Processing for >{threshold_min}m; moved to NeedsReconciliation.",
            now=now_iso,
        )
        recovered_queue += 1

    stuck_retries = conn.execute(
        "SELECT * FROM retry_queue WHERE status='Running' AND updated_at<=?",
        (cutoff,),
    ).fetchall()
    recovered_retries = 0
    for r in stuck_retries:
        target_status = "NeedsReview" if r["ambiguous"] else "Pending"
        conn.execute("UPDATE retry_queue SET status=?, updated_at=? WHERE id=?", (target_status, now_iso, r["id"]))
        raise_alert(
            conn, severity="Warning", kind="stuck_retry", subsystem=r["subsystem"],
            entity_id=r["entity_id"], message=f"Retry job {r['id']} stuck in Running; moved to {target_status}.",
            now=now_iso,
        )
        recovered_retries += 1

    return {"stuckThresholdMinutes": threshold_min, "recoveredMessages": recovered_queue, "recoveredRetries": recovered_retries}


def _dashboard_summary(conn: sqlite3.Connection) -> dict[str, Any]:
    ctrl = serialize_controls(_ensure_controls(conn))
    today = iso_datetime()[:10]
    counts = {
        "pending": (
            int(conn.execute("SELECT COUNT(*) FROM auto_message_queue WHERE status IN ('PendingApproval','Queued','Deferred')").fetchone()[0])
            + int(conn.execute("SELECT COUNT(*) FROM appointment_reminders WHERE status='Pending'").fetchone()[0])
            + int(conn.execute("SELECT COUNT(*) FROM retry_queue WHERE status='Pending'").fetchone()[0])
        ),
        "running": (
            int(conn.execute("SELECT COUNT(*) FROM auto_message_queue WHERE status='Processing'").fetchone()[0])
            + int(conn.execute("SELECT COUNT(*) FROM retry_queue WHERE status='Running'").fetchone()[0])
        ),
        "completed": (
            int(conn.execute("SELECT COUNT(*) FROM auto_message_queue WHERE status='Sent'").fetchone()[0])
            + int(conn.execute("SELECT COUNT(*) FROM workflow_runs WHERE status='Executed'").fetchone()[0])
            + int(conn.execute("SELECT COUNT(*) FROM nurture_step_runs WHERE status='Executed'").fetchone()[0])
        ),
        "failed": (
            int(conn.execute("SELECT COUNT(*) FROM auto_message_queue WHERE status='Failed'").fetchone()[0])
            + int(conn.execute("SELECT COUNT(*) FROM workflow_runs WHERE status='Failed'").fetchone()[0])
            + int(conn.execute("SELECT COUNT(*) FROM nurture_step_runs WHERE status='Failed'").fetchone()[0])
            + int(conn.execute("SELECT COUNT(*) FROM calendar_sync_events WHERE status='Failed'").fetchone()[0])
        ),
        "needsReconciliation": (
            int(conn.execute("SELECT COUNT(*) FROM auto_message_queue WHERE status='NeedsReconciliation'").fetchone()[0])
            + int(conn.execute("SELECT COUNT(*) FROM retry_queue WHERE status IN ('NeedsReview','Halted')").fetchone()[0])
        ),
    }
    spend_row = conn.execute(
        """SELECT COALESCE(SUM(cost_usd),0) AS spend, COALESCE(SUM(input_tokens),0) AS tin,
                  COALESCE(SUM(output_tokens),0) AS tout, COUNT(*) AS calls
           FROM ai_usage_ledger WHERE substr(created_at,1,10)=?""",
        (today,),
    ).fetchone()
    providers = [
        {
            "provider": r["provider"], "status": r["status"], "errorCount": int(r["error_count"]),
            "lastErrorCode": r["last_error_code"], "lastError": r["last_error"],
            "lastSuccessAt": r["last_success_at"], "lastFailureAt": r["last_failure_at"],
            "cooldownUntil": r["cooldown_until"],
        }
        for r in conn.execute("SELECT * FROM provider_health ORDER BY provider").fetchall()
    ]
    open_alerts = int(conn.execute("SELECT COUNT(*) FROM automation_alerts WHERE acknowledged_at IS NULL").fetchone()[0])
    return {
        "controls": ctrl,
        "counts": counts,
        "aiSpendToday": {
            "date": today,
            "spendUsd": round(float(spend_row["spend"] or 0), 6),
            "budgetUsd": ctrl["dailyAiBudgetUsd"],
            "inputTokens": int(spend_row["tin"] or 0),
            "outputTokens": int(spend_row["tout"] or 0),
            "calls": int(spend_row["calls"] or 0),
        },
        "providers": providers,
        "openAlerts": open_alerts,
    }


def _unified_actions(conn: sqlite3.Connection, *, status: str = "", subsystem: str = "") -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for r in conn.execute("SELECT id,lead_id,channel,status,reason,updated_at FROM auto_message_queue ORDER BY updated_at DESC LIMIT 100").fetchall():
        items.append({"subsystem": "auto_messaging", "id": r["id"], "leadId": r["lead_id"], "status": r["status"], "detail": r["reason"] or r["channel"], "at": r["updated_at"]})
    for r in conn.execute("SELECT id,workflow_id,lead_id,status,detail,created_at FROM workflow_runs ORDER BY created_at DESC LIMIT 100").fetchall():
        items.append({"subsystem": "workflows", "id": r["id"], "leadId": r["lead_id"], "status": r["status"], "detail": f"{r['workflow_id']}: {r['detail']}", "at": r["created_at"]})
    for r in conn.execute("SELECT id,lead_id,step_order,status,detail,executed_at FROM nurture_step_runs ORDER BY executed_at DESC LIMIT 100").fetchall():
        items.append({"subsystem": "nurturing", "id": r["id"], "leadId": r["lead_id"], "status": r["status"], "detail": f"step {r['step_order']}: {r['detail']}", "at": r["executed_at"]})
    for r in conn.execute("SELECT id,appointment_id,provider,action,status,error,created_at FROM calendar_sync_events ORDER BY created_at DESC LIMIT 50").fetchall():
        items.append({"subsystem": "calendar", "id": r["id"], "leadId": None, "status": r["status"], "detail": f"{r['provider']} {r['action']} {r['error']}".strip(), "at": r["created_at"]})
    for r in conn.execute("SELECT id,lead_id,subsystem,entity_id,status,error_code,last_error,updated_at FROM retry_queue ORDER BY updated_at DESC LIMIT 100").fetchall():
        items.append({"subsystem": "retry_queue", "id": r["id"], "leadId": r["lead_id"], "status": r["status"], "detail": f"{r['subsystem']}/{r['entity_id']} {r['error_code']} {r['last_error']}".strip(), "at": r["updated_at"]})
    if subsystem:
        items = [x for x in items if x["subsystem"] == subsystem]
    if status:
        items = [x for x in items if x["status"].lower() == status.lower()]
    items.sort(key=lambda x: x["at"] or "", reverse=True)
    return items[:200]


def _serialize_retry(r: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": r["id"], "subsystem": r["subsystem"], "entityId": r["entity_id"], "leadId": r["lead_id"],
        "status": r["status"], "attempt": int(r["attempt"]), "maxAttempts": int(r["max_attempts"]),
        "nextRetryAt": r["next_retry_at"], "ambiguous": bool(r["ambiguous"]),
        "errorCode": r["error_code"], "lastError": r["last_error"],
        "createdAt": r["created_at"], "updatedAt": r["updated_at"],
    }


def _serialize_alert(r: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": r["id"], "severity": r["severity"], "kind": r["kind"], "subsystem": r["subsystem"],
        "entityId": r["entity_id"], "message": r["message"],
        "acknowledgedBy": r["acknowledged_by"], "acknowledgedAt": r["acknowledged_at"],
        "createdAt": r["created_at"],
    }


# ---------------------------------------------------------------------------
# Routes (all admin-only)
# ---------------------------------------------------------------------------

def register_monitoring(app) -> None:
    @app.get("/api/automation/monitoring/summary")
    @require_auth
    def monitoring_summary():
        require_admin()
        return jsonify(_dashboard_summary(get_db()))

    @app.get("/api/automation/monitoring/actions")
    @require_auth
    def monitoring_actions():
        require_admin()
        return jsonify(_unified_actions(get_db(), status=request.args.get("status", ""), subsystem=request.args.get("subsystem", "")))

    @app.get("/api/automation/monitoring/controls")
    @require_auth
    def get_controls():
        require_admin()
        return jsonify(serialize_controls(_ensure_controls(get_db())))

    @app.patch("/api/automation/monitoring/controls")
    @require_auth
    def patch_controls():
        require_admin()
        data = parse_json_object()
        with transaction() as conn:
            cur = _ensure_controls(conn)
            fields = {
                "globalPause": "global_pause",
                "autoMessagingPaused": "auto_messaging_paused",
                "nurturingPaused": "nurturing_paused",
                "workflowsPaused": "workflows_paused",
                "schedulingRemindersPaused": "scheduling_reminders_paused",
                "routingPaused": "routing_paused",
            }
            updates: dict[str, Any] = {}
            for key, col in fields.items():
                if key in data:
                    if not isinstance(data[key], bool):
                        raise ApiError(f"{key} must be true or false.")
                    updates[col] = int(data[key])
            budget = cur["daily_ai_budget_usd"]
            if "dailyAiBudgetUsd" in data:
                try:
                    budget = float(data["dailyAiBudgetUsd"])
                except (TypeError, ValueError):
                    raise ApiError("dailyAiBudgetUsd must be a number.") from None
                if budget < 0:
                    raise ApiError("dailyAiBudgetUsd must be >= 0.")
            stuck_min = parse_integer(data.get("stuckThresholdMinutes", cur["stuck_threshold_minutes"]),
                                      "Stuck threshold minutes", minimum=1, maximum=1440)
            now = iso_datetime()
            conn.execute(
                """UPDATE automation_controls
                   SET global_pause=?, auto_messaging_paused=?, nurturing_paused=?, workflows_paused=?,
                       scheduling_reminders_paused=?, routing_paused=?, daily_ai_budget_usd=?,
                       stuck_threshold_minutes=?, updated_by=?, updated_at=?
                   WHERE id='default'""",
                (
                    updates.get("global_pause", cur["global_pause"]),
                    updates.get("auto_messaging_paused", cur["auto_messaging_paused"]),
                    updates.get("nurturing_paused", cur["nurturing_paused"]),
                    updates.get("workflows_paused", cur["workflows_paused"]),
                    updates.get("scheduling_reminders_paused", cur["scheduling_reminders_paused"]),
                    updates.get("routing_paused", cur["routing_paused"]),
                    budget, stuck_min, current_user()["id"], now,
                ),
            )
            # Global pause immediately engages the Phase 5.3 outbound kill switch too.
            if updates.get("global_pause") == 1 or updates.get("auto_messaging_paused") == 1:
                conn.execute("UPDATE auto_message_settings SET kill_switch=1, updated_by=?, updated_at=? WHERE id='default'",
                             (current_user()["id"], now))
            return jsonify(serialize_controls(_ensure_controls(conn)))

    @app.get("/api/automation/monitoring/providers")
    @require_auth
    def list_providers():
        require_admin()
        rows = get_db().execute("SELECT * FROM provider_health ORDER BY provider").fetchall()
        return jsonify([
            {
                "provider": r["provider"], "status": r["status"], "errorCount": int(r["error_count"]),
                "lastErrorCode": r["last_error_code"], "lastError": r["last_error"],
                "lastSuccessAt": r["last_success_at"], "lastFailureAt": r["last_failure_at"],
                "cooldownUntil": r["cooldown_until"],
            }
            for r in rows
        ])

    @app.post("/api/automation/monitoring/providers/event")
    @require_auth
    def report_provider_event():
        require_admin()
        data = parse_json_object()
        provider = clean_text(data.get("provider"), "Provider", required=True, max_length=60)
        ok = data.get("ok") is True
        with transaction() as conn:
            return jsonify(record_provider_event(
                conn, provider, ok=ok,
                error=str(data.get("error") or ""),
                error_code=clean_text(data.get("errorCode"), "Error code", max_length=40),
                subsystem=clean_text(data.get("subsystem"), "Subsystem", max_length=40) or "provider",
                entity_id=clean_text(data.get("entityId"), "Entity ID", max_length=120),
                lead_id=clean_text(data.get("leadId"), "Lead ID", max_length=100) or None,
            ))

    @app.get("/api/automation/monitoring/ai-spend")
    @require_auth
    def get_ai_spend():
        require_admin()
        conn = get_db()
        date_filter = request.args.get("date") or iso_datetime()[:10]
        rows = conn.execute(
            "SELECT * FROM ai_usage_ledger WHERE substr(created_at,1,10)=? ORDER BY created_at DESC LIMIT 200",
            (date_filter,),
        ).fetchall()
        total = round(sum(float(r["cost_usd"]) for r in rows), 6)
        budget = float(_ensure_controls(conn)["daily_ai_budget_usd"])
        return jsonify({
            "date": date_filter,
            "totalUsd": total,
            "budgetUsd": budget,
            "entries": [
                {
                    "id": r["id"], "subsystem": r["subsystem"], "provider": r["provider"], "model": r["model"],
                    "inputTokens": int(r["input_tokens"]), "outputTokens": int(r["output_tokens"]),
                    "costUsd": float(r["cost_usd"]), "leadId": r["lead_id"], "traceId": r["trace_id"],
                    "createdAt": r["created_at"],
                }
                for r in rows
            ],
        })

    @app.post("/api/automation/monitoring/ai-spend")
    @require_auth
    def log_ai_spend():
        require_admin()
        data = parse_json_object()
        try:
            cost = float(data.get("costUsd", 0))
        except (TypeError, ValueError):
            raise ApiError("costUsd must be a number.") from None
        if cost < 0:
            raise ApiError("costUsd must be >= 0.")
        with transaction() as conn:
            return jsonify(record_ai_usage(
                conn,
                subsystem=clean_text(data.get("subsystem"), "Subsystem", required=True, max_length=60),
                provider=clean_text(data.get("provider"), "Provider", required=True, max_length=60),
                model=clean_text(data.get("model"), "Model", max_length=80),
                input_tokens=parse_integer(data.get("inputTokens", 0), "inputTokens", minimum=0, maximum=10_000_000),
                output_tokens=parse_integer(data.get("outputTokens", 0), "outputTokens", minimum=0, maximum=10_000_000),
                cost_usd=cost,
                lead_id=clean_text(data.get("leadId"), "Lead ID", max_length=100) or None,
                trace_id=clean_text(data.get("traceId"), "Trace ID", max_length=120),
            )), 201

    @app.get("/api/automation/monitoring/traces")
    @require_auth
    def list_traces():
        require_admin()
        clauses: list[str] = []
        params: list[Any] = []
        if request.args.get("traceId"):
            clauses.append("trace_id=?")
            params.append(request.args["traceId"])
        if request.args.get("subsystem"):
            clauses.append("subsystem=?")
            params.append(request.args["subsystem"])
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = get_db().execute(f"SELECT * FROM automation_traces{where} ORDER BY created_at DESC LIMIT 200", params).fetchall()
        return jsonify([
            {
                "id": r["id"], "traceId": r["trace_id"], "subsystem": r["subsystem"], "entityId": r["entity_id"],
                "leadId": r["lead_id"], "stage": r["stage"], "status": r["status"], "errorCode": r["error_code"],
                "detail": r["detail"], "durationMs": int(r["duration_ms"]), "createdAt": r["created_at"],
            }
            for r in rows
        ])

    @app.get("/api/automation/monitoring/retries")
    @require_auth
    def list_retries():
        require_admin()
        status = request.args.get("status", "")
        if status:
            rows = get_db().execute("SELECT * FROM retry_queue WHERE status=? ORDER BY updated_at DESC LIMIT 200", (status,)).fetchall()
        else:
            rows = get_db().execute("SELECT * FROM retry_queue ORDER BY updated_at DESC LIMIT 200").fetchall()
        return jsonify([_serialize_retry(r) for r in rows])

    @app.post("/api/automation/monitoring/retries/<item_id>/retry")
    @require_auth
    def manual_retry(item_id: str):
        require_admin()
        data = parse_json_object() if request.get_data() else {}
        confirmed_not_delivered = data.get("confirmedNotDelivered") is True
        with transaction() as conn:
            row = conn.execute("SELECT * FROM retry_queue WHERE id=?", (item_id,)).fetchone()
            if row is None:
                raise ApiError("Retry item not found.", 404)
            if row["status"] == "Completed":
                raise ApiError("Completed items cannot be retried.", 409)
            if row["ambiguous"] and not confirmed_not_delivered:
                raise ApiError(
                    "Ambiguous external submission must be reconciled as not delivered (confirmedNotDelivered: true) before retrying.",
                    409,
                )
            now = iso_datetime()
            conn.execute(
                "UPDATE retry_queue SET status='Pending', ambiguous=0, next_retry_at=?, updated_at=? WHERE id=?",
                (now, now, item_id),
            )
            record_trace(
                conn, trace_id=f"{row['subsystem']}:{row['entity_id']}", subsystem=row["subsystem"],
                stage="manual_retry", status="Pending", entity_id=row["entity_id"], lead_id=row["lead_id"],
                detail=f"Manually requeued by {current_user()['id']}", now=now,
            )
            return jsonify(_serialize_retry(conn.execute("SELECT * FROM retry_queue WHERE id=?", (item_id,)).fetchone()))

    @app.post("/api/automation/monitoring/retries/<item_id>/resolve")
    @require_auth
    def resolve_retry(item_id: str):
        require_admin()
        data = parse_json_object()
        resolution = data.get("resolution")
        if resolution not in ("completed", "cancelled"):
            raise ApiError("resolution must be 'completed' or 'cancelled'.")
        with transaction() as conn:
            row = conn.execute("SELECT * FROM retry_queue WHERE id=?", (item_id,)).fetchone()
            if row is None:
                raise ApiError("Retry item not found.", 404)
            now = iso_datetime()
            new_status = "Completed" if resolution == "completed" else "Cancelled"
            conn.execute("UPDATE retry_queue SET status=?, updated_at=? WHERE id=?", (new_status, now, item_id))
            record_trace(
                conn, trace_id=f"{row['subsystem']}:{row['entity_id']}", subsystem=row["subsystem"],
                stage="manual_resolve", status="Completed" if new_status == "Completed" else "Skipped",
                entity_id=row["entity_id"], lead_id=row["lead_id"], detail=f"Resolved as {new_status}", now=now,
            )
            return jsonify(_serialize_retry(conn.execute("SELECT * FROM retry_queue WHERE id=?", (item_id,)).fetchone()))

    @app.get("/api/automation/monitoring/alerts")
    @require_auth
    def list_alerts():
        require_admin()
        open_only = request.args.get("openOnly") == "1"
        if open_only:
            rows = get_db().execute("SELECT * FROM automation_alerts WHERE acknowledged_at IS NULL ORDER BY created_at DESC LIMIT 200").fetchall()
        else:
            rows = get_db().execute("SELECT * FROM automation_alerts ORDER BY created_at DESC LIMIT 200").fetchall()
        return jsonify([_serialize_alert(r) for r in rows])

    @app.post("/api/automation/monitoring/alerts/<alert_id>/ack")
    @require_auth
    def ack_alert(alert_id: str):
        require_admin()
        with transaction() as conn:
            row = conn.execute("SELECT * FROM automation_alerts WHERE id=?", (alert_id,)).fetchone()
            if row is None:
                raise ApiError("Alert not found.", 404)
            now = iso_datetime()
            conn.execute("UPDATE automation_alerts SET acknowledged_by=?, acknowledged_at=? WHERE id=?",
                         (current_user()["id"], now, alert_id))
            return jsonify(_serialize_alert(conn.execute("SELECT * FROM automation_alerts WHERE id=?", (alert_id,)).fetchone()))

    @app.post("/api/automation/monitoring/detect-stuck")
    @require_auth
    def detect_stuck_route():
        require_admin()
        data = parse_json_object() if request.get_data() else {}
        with transaction() as conn:
            return jsonify(detect_stuck_items(conn, now=data.get("now")))
