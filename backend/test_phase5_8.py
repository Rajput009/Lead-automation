"""Phase 5.8 tests: automation monitoring, failure recovery, webhooks, restart durability & pause controls."""
from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

from .app import SCHEMA_VERSION, create_app, initialize_database
from .monitoring import classify_error, run_with_db_retry


class Phase58MonitoringTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db_path = str(Path(folder.name) / "phase58.db")
        self.app = create_app({
            "TESTING": True,
            "DATABASE": self.db_path,
            "AUTOMATION_ENABLED": True,
            "AUTO_MESSAGING_ENABLED": True,
            "MESSAGING_WEBHOOK_SECRET": "mon-secret",
            "CHANNEL_ADAPTERS": {},
        })
        self.client = self.app.test_client()
        self.login("admin@estateiq.com", "Admin@123")
        leads = [l for l in self.client.get("/api/leads").get_json() if not l["doNotContact"] and not l["status"].startswith("Closed")]
        self.lead = leads[0]

    def login(self, email: str, password: str):
        res = self.client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(res.status_code, 200, res.get_data(as_text=True))

    def _signed_webhook(self, payload: dict):
        body = json.dumps(payload).encode()
        ts = str(int(time.time()))
        sig = hmac.new(b"mon-secret", ts.encode() + b"." + body, hashlib.sha256).hexdigest()
        return self.client.post(
            "/api/webhooks/provider", data=body, content_type="application/json",
            headers={"X-EstateIQ-Timestamp": ts, "X-EstateIQ-Signature": sig},
        )

    def test_worker_crash_during_execution_detected_and_recovered_safely(self):
        # Insert a stale auto_message_queue row stuck in Processing for 60 minutes.
        with closing(sqlite3.connect(self.db_path)) as db:
            db.execute(
                """INSERT INTO auto_message_queue
                   (id,rule_id,lead_id,agent_id,channel,template_id,subject,body,mode,status,dedupe_key,scheduled_at,attempts,reason,created_at,updated_at)
                   VALUES ('amq_stuck',NULL,?,?,'WhatsApp',NULL,'','Hi','automatic','Processing','dk_stuck','2026-12-01T00:00:00.000Z',1,'','2026-12-01T00:00:00.000Z','2026-12-01T00:00:00.000Z')""",
                (self.lead["id"], self.lead["agentId"]),
            )
            db.commit()
        rec = self.client.post("/api/automation/monitoring/detect-stuck", json={"now": "2026-12-01T02:00:00.000Z"}).get_json()
        self.assertEqual(rec["recoveredMessages"], 1)
        # Must move to NeedsReconciliation (never blind auto-resent!).
        items = self.client.get("/api/automation/messaging/queue", query_string={"status": "NeedsReconciliation"}).get_json()
        self.assertTrue(any(i["id"] == "amq_stuck" for i in items))
        alerts = self.client.get("/api/automation/monitoring/alerts", query_string={"openOnly": "1"}).get_json()
        self.assertTrue(any(a["kind"] == "stuck_worker" and a["severity"] == "Critical" for a in alerts))

    def test_database_temporarily_unavailable_retries_cleanly(self):
        calls = {"n": 0}
        sleeps = []

        def flaky():
            calls["n"] += 1
            if calls["n"] < 3:
                raise sqlite3.OperationalError("database is locked")
            return "ok"

        self.assertEqual(run_with_db_retry(flaky, retries=2, delay_s=0.01, sleep_fn=sleeps.append), "ok")
        self.assertEqual(calls["n"], 3)
        self.assertEqual(len(sleeps), 2)
        info = classify_error(sqlite3.OperationalError("database is locked"))
        self.assertEqual(info["kind"], "DbUnavailable")
        self.assertFalse(info["ambiguous"])

    def test_provider_rate_limiting_and_expired_credentials(self):
        rl = self.client.post("/api/automation/monitoring/providers/event", json={
            "provider": "twilio_wa", "ok": False, "error": "HTTP 429 Too Many Requests",
            "errorCode": "429", "subsystem": "auto_messaging", "entityId": "amq_rl",
        }).get_json()
        self.assertEqual(rl["status"], "RateLimited")
        self.assertFalse(rl["classification"]["ambiguous"])
        self.assertFalse(rl["classification"]["haltAutoRetry"])

        auth = self.client.post("/api/automation/monitoring/providers/event", json={
            "provider": "openai", "ok": False, "error": "401 Unauthorized: expired API key",
            "errorCode": "401", "subsystem": "replies", "entityId": "rep_auth",
        }).get_json()
        self.assertEqual(auth["status"], "AuthError")
        self.assertTrue(auth["classification"]["haltAutoRetry"])
        retries = self.client.get("/api/automation/monitoring/retries").get_json()
        self.assertEqual(next(r for r in retries if r["id"] == auth["retryId"])["status"], "Halted")
        self.assertEqual(next(r for r in retries if r["id"] == rl["retryId"])["status"], "Pending")

    def test_duplicate_and_out_of_order_webhook_delivery(self):
        self.client.patch(f"/api/leads/{self.lead['id']}", json={"phone": "+923007778899"})
        # Duplicate inbound webhook -> single communication record.
        inbound = {
            "provider": "mock", "providerMessageId": "wh_dup_1", "status": "Received",
            "channel": "WhatsApp", "sender": "+923007778899", "body": "Hello there",
        }
        self.assertEqual(self._signed_webhook(inbound).status_code, 200)
        self.assertEqual(self._signed_webhook(inbound).status_code, 200)
        with closing(sqlite3.connect(self.db_path)) as db:
            cnt = db.execute("SELECT COUNT(*) FROM communications WHERE provider_message_id='wh_dup_1'").fetchone()[0]
            self.assertEqual(cnt, 1)
            # Insert an outbound message already Sent with provider_message_id='wh_out_1'.
            db.execute(
                """INSERT INTO communications
                   (id,lead_id,agent_id,channel,direction,status,subject,body,provider,provider_message_id,queued_at,occurred_at,created_at,updated_at)
                   VALUES ('comm_ooo',?,?,'WhatsApp','Outbound','Sent','','Test','mock','wh_out_1','2026-12-01T00:00:00.000Z','2026-12-01T00:00:00.000Z','2026-12-01T00:00:00.000Z','2026-12-01T00:00:00.000Z')""",
                (self.lead["id"], self.lead["agentId"]),
            )
            db.commit()
        # Deliver first, then send a late out-of-order Failed webhook -> MUST remain Delivered!
        self.assertEqual(self._signed_webhook({
            "provider": "mock", "providerMessageId": "wh_out_1", "status": "Delivered", "channel": "WhatsApp",
        }).status_code, 200)
        self.assertEqual(self._signed_webhook({
            "provider": "mock", "providerMessageId": "wh_out_1", "status": "Failed", "channel": "WhatsApp",
        }).status_code, 200)
        with closing(sqlite3.connect(self.db_path)) as db:
            st = db.execute("SELECT status FROM communications WHERE id='comm_ooo'").fetchone()[0]
            self.assertEqual(st, "Delivered")

    def test_network_interruption_and_manual_retry_after_investigation(self):
        ev = self.client.post("/api/automation/monitoring/providers/event", json={
            "provider": "twilio_sms", "ok": False, "error": "Network timeout during POST",
            "subsystem": "auto_messaging", "entityId": "amq_net",
        }).get_json()
        rid = ev["retryId"]
        self.assertTrue(ev["classification"]["ambiguous"])
        # Blind retry MUST be rejected with 409!
        blocked = self.client.post(f"/api/automation/monitoring/retries/{rid}/retry", json={})
        self.assertEqual(blocked.status_code, 409)
        # After confirming not delivered, manual retry succeeds cleanly.
        ok = self.client.post(f"/api/automation/monitoring/retries/{rid}/retry", json={"confirmedNotDelivered": True})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.get_json()["status"], "Pending")
        self.assertFalse(ok.get_json()["ambiguous"])

    def test_server_restart_preserves_controls_alerts_and_ai_spend(self):
        # Engage global pause & log AI spend exceeding budget.
        self.client.patch("/api/automation/monitoring/controls", json={"globalPause": True, "dailyAiBudgetUsd": 0.50})
        self.client.post("/api/automation/monitoring/ai-spend", json={
            "subsystem": "replies", "provider": "openai", "model": "gpt-mini",
            "inputTokens": 500, "outputTokens": 200, "costUsd": 0.75,
        })
        # Simulate full server restart with a fresh Flask app instance on the same DB file.
        restarted = create_app({"TESTING": True, "DATABASE": self.db_path, "AUTOMATION_ENABLED": True})
        c2 = restarted.test_client()
        c2.post("/api/auth/login", json={"email": "admin@estateiq.com", "password": "Admin@123"})
        summary = c2.get("/api/automation/monitoring/summary").get_json()
        self.assertTrue(summary["controls"]["globalPause"])
        self.assertEqual(summary["aiSpendToday"]["spendUsd"], 0.75)
        self.assertGreaterEqual(summary["openAlerts"], 1)
        # Verify global pause also engaged the Phase 5.3 outbound kill switch.
        self.assertTrue(c2.get("/api/automation/messaging/settings").get_json()["killSwitch"])

    def test_partial_workflow_failure_rolls_back_and_appears_in_monitoring(self):
        from unittest.mock import patch

        wf = self.client.post("/api/workflows", json={
            "name": "Partial Fail WF",
            "triggerType": "manual",
            "condition": {},
            "actions": [
                {"action": "notify", "title": "Rolled back"},
                {"action": "recommend_properties", "limit": 3},
            ],
            "isActive": True,
        }).get_json()
        with patch("backend.workflows.match_properties", side_effect=RuntimeError("Inventory DB down")):
            res = self.client.post(f"/api/workflows/{wf['id']}/execute", json={"leadId": self.lead["id"]}).get_json()
        self.assertEqual(res["failed"], 1)
        with closing(sqlite3.connect(self.db_path)) as db:
            # First notify action MUST have been rolled back by SAVEPOINT.
            n_cnt = db.execute("SELECT COUNT(*) FROM notifications WHERE title='Rolled back'").fetchone()[0]
            self.assertEqual(n_cnt, 0)
        actions = self.client.get("/api/automation/monitoring/actions", query_string={"subsystem": "workflows", "status": "Failed"}).get_json()
        self.assertTrue(any(wf["id"] in a["detail"] for a in actions))

    def test_agent_forbidden_and_v16_to_v17_migration(self):
        agent = next(u for u in self.client.get("/api/users").get_json() if u["role"] == "agent")
        self.login(agent["email"], "Agent@123")
        self.assertEqual(self.client.get("/api/automation/monitoring/summary").status_code, 403)
        self.assertEqual(self.client.patch("/api/automation/monitoring/controls", json={"globalPause": True}).status_code, 403)

        with closing(sqlite3.connect(self.db_path)) as db:
            for tbl in ("automation_alerts", "retry_queue", "ai_usage_ledger", "provider_health", "automation_traces", "automation_controls"):
                db.execute(f"DROP TABLE {tbl}")
            db.execute("DELETE FROM schema_migrations WHERE version >= 17")
            db.execute("INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES (16,'2026-12-01T00:00:00.000Z')")
            db.commit()
        initialize_database(self.app)
        with closing(sqlite3.connect(self.db_path)) as db:
            versions = [r[0] for r in db.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()]
            self.assertIn(SCHEMA_VERSION, versions)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM automation_controls").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
