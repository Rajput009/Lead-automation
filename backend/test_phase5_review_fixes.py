"""Regression tests for all 10 PR #7 review findings (schema v18)."""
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
from .messaging import transaction
from .nurturing import process_nurture
from .scheduling import process_due_reminders
from .workflows import process_due_workflow_actions


class FakeChannel:
    name = "fake"

    def __init__(self):
        self.sent = []
        self._seq = 0

    def send(self, message):
        self._seq += 1
        pid = f"fake_msg_{self._seq}"
        self.sent.append({"id": pid, "recipient": message.recipient, "body": message.body, "channel": message.channel})
        return pid


class Phase5ReviewFixTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db_path = str(Path(folder.name) / "review_fixes.db")
        self.wa = FakeChannel()
        self.app = create_app({
            "TESTING": True,
            "DATABASE": self.db_path,
            "AUTOMATION_ENABLED": True,
            "AUTO_MESSAGING_ENABLED": True,
            "MESSAGING_WEBHOOK_SECRET": "review-secret",
            "CHANNEL_ADAPTERS": {"WhatsApp": self.wa},
        })
        self.client = self.app.test_client()
        self.assertEqual(self.client.post("/api/auth/login", json={"email": "admin@estateiq.com", "password": "Admin@123"}).status_code, 200)
        self.leads = [l for l in self.client.get("/api/leads").get_json() if not l["doNotContact"] and not l["status"].startswith("Closed")]
        self.lead_a = self.leads[0]
        self.lead_b = self.leads[1]
        self.target_stage = "Qualified" if self.lead_a["status"] != "Qualified" else "Contacted"
        self.client.patch(f"/api/leads/{self.lead_a['id']}", json={"phone": "+923001112233"})
        self.client.patch(f"/api/leads/{self.lead_b['id']}", json={"phone": "+923004445566"})
        self.client.patch("/api/automation/messaging/settings", json={
            "killSwitch": False, "mode": "automatic", "quietStartHour": 0, "quietEndHour": 0,
            "dailyLimit": 100, "perLeadDailyLimit": 10,
        })
        self.tpl = self.client.post("/api/automation/messaging/templates", json={
            "name": "Review Tpl", "channel": "WhatsApp", "body": "Hello {{name}}, thanks!", "isApproved": True,
        }).get_json()
        self.client.post(f"/api/leads/{self.lead_a['id']}/consents", json={
            "channel": "WhatsApp", "status": "Granted", "source": "Form", "notes": "Opted in",
        })

    def _signed_webhook(self, payload: dict):
        body = json.dumps(payload).encode()
        ts = str(int(time.time()))
        sig = hmac.new(b"review-secret", ts.encode() + b"." + body, hashlib.sha256).hexdigest()
        return self.client.post(
            "/api/webhooks/provider", data=body, content_type="application/json",
            headers={"X-EstateIQ-Timestamp": ts, "X-EstateIQ-Signature": sig},
        )

    def _stage_rule(self, mode="automatic", target=None):
        stage = target or self.target_stage
        return self.client.post("/api/automation/rules", json={
            "name": f"Send {stage}", "triggerType": "stage_changed",
            "condition": {"stage": stage},
            "action": {"action": "send_message", "channel": "WhatsApp", "templateId": self.tpl["id"], "mode": mode},
            "isActive": True,
        }).get_json()

    def test_issue1_phone_change_cancels_queued_message(self):
        self._stage_rule()
        self.client.patch(f"/api/leads/{self.lead_a['id']}", json={"status": self.target_stage})
        queued = self.client.get("/api/automation/messaging/queue", query_string={"leadId": self.lead_a["id"]}).get_json()
        self.assertEqual(queued[0]["status"], "Queued")
        self.assertEqual(queued[0]["recipient"], "+923001112233")

        # Change phone -> queued message MUST be cancelled and never sent to the new number.
        self.client.patch(f"/api/leads/{self.lead_a['id']}", json={"phone": "+923009998877"})
        res = self.client.post("/api/automation/messaging/queue/process").get_json()
        self.assertEqual(res["sent"], 0)
        self.assertEqual(len(self.wa.sent), 0)
        after = self.client.get("/api/automation/messaging/queue", query_string={"leadId": self.lead_a["id"]}).get_json()
        self.assertEqual(after[0]["status"], "Cancelled")

    def test_issue2_global_emergency_pause_cannot_be_overridden(self):
        self._stage_rule()
        self.client.patch(f"/api/leads/{self.lead_a['id']}", json={"status": self.target_stage})
        self.assertEqual(self.client.patch("/api/automation/monitoring/controls", json={"globalPause": True}).status_code, 200)

        # Trying to disable kill_switch while global pause is active MUST return 409.
        override = self.client.patch("/api/automation/messaging/settings", json={"killSwitch": False})
        self.assertEqual(override.status_code, 409)
        self.assertEqual(self.client.post("/api/automation/messaging/queue/process").status_code, 409)
        self.assertEqual(len(self.wa.sent), 0)

        # Routing assign is blocked while global pause is active.
        self.assertEqual(self.client.post(f"/api/routing/leads/{self.lead_a['id']}/assign", json={}).status_code, 409)

        # Routing intake holds lead in ReviewQueue instead of auto-assigning.
        intake = self.client.post("/api/routing/intake", json={
            "name": "Paused Intake Lead", "email": "paused-intake@example.com", "phone": "+923005551122",
            "location": "DHA", "propertyType": "House", "purpose": "Buy", "source": "Website",
            "timeline": "Immediate", "budgetMin": 10000000, "budgetMax": 15000000,
        })
        self.assertEqual(intake.status_code, 202, intake.get_data(as_text=True))
        self.assertEqual(intake.get_json()["status"], "ReviewQueue")

        # Nurturing refuses to advance while global pause is active.
        with self.app.app_context():
            stats = process_nurture()
        self.assertEqual(stats["processed"], 0)

    def test_issue3_confirmation_idempotency_key_isolated_per_lead(self):
        ra = self.client.post(f"/api/leads/{self.lead_a['id']}/scheduling/requests", json={"text": "tomorrow at 3pm"}).get_json()
        rb = self.client.post(f"/api/leads/{self.lead_b['id']}/scheduling/requests", json={"text": "tomorrow at 4pm"}).get_json()
        ca = self.client.post(f"/api/leads/{self.lead_a['id']}/scheduling/requests/{ra['id']}/confirm", json={
            "slotId": ra["offeredSlots"][0]["id"], "confirmed": True, "idempotencyKey": "shared-key-123",
        })
        self.assertEqual(ca.status_code, 201)
        cb = self.client.post(f"/api/leads/{self.lead_b['id']}/scheduling/requests/{rb['id']}/confirm", json={
            "slotId": rb["offeredSlots"][0]["id"], "confirmed": True, "idempotencyKey": "shared-key-123",
        })
        # MUST reject with 409 instead of returning lead A's booking!
        self.assertEqual(cb.status_code, 409)

    def test_issue4_switching_to_approval_mode_holds_queued_automatic_messages(self):
        self._stage_rule(mode="automatic")
        self.client.patch(f"/api/leads/{self.lead_a['id']}", json={"status": self.target_stage})
        self.assertEqual(self.client.get("/api/automation/messaging/queue", query_string={"leadId": self.lead_a["id"]}).get_json()[0]["status"], "Queued")

        # Switch global mode to approval -> previously queued automatic message demoted to PendingApproval.
        self.client.patch("/api/automation/messaging/settings", json={"mode": "approval"})
        res = self.client.post("/api/automation/messaging/queue/process").get_json()
        self.assertEqual(res["sent"], 0)
        self.assertEqual(len(self.wa.sent), 0)
        q = self.client.get("/api/automation/messaging/queue", query_string={"leadId": self.lead_a["id"]}).get_json()
        self.assertEqual(q[0]["status"], "PendingApproval")

    def test_issue5_deactivating_rule_cancels_queued_messages(self):
        rule = self._stage_rule()
        self.client.patch(f"/api/leads/{self.lead_a['id']}", json={"status": self.target_stage})
        self.assertEqual(self.client.get("/api/automation/messaging/queue", query_string={"leadId": self.lead_a["id"]}).get_json()[0]["status"], "Queued")

        self.client.patch(f"/api/automation/rules/{rule['id']}", json={"isActive": False})
        res = self.client.post("/api/automation/messaging/queue/process").get_json()
        self.assertEqual(res["sent"], 0)
        q = self.client.get("/api/automation/messaging/queue", query_string={"leadId": self.lead_a["id"]}).get_json()
        self.assertEqual(q[0]["status"], "Cancelled")

    def test_issue6_and_issue9_workflow_messaging_fk_and_delays(self):
        wf = self.client.post("/api/workflows", json={
            "name": "WF Msg + Delayed Notify", "triggerType": "manual", "condition": {}, "delayHours": 4,
            "actions": [
                {"action": "send_message", "channel": "WhatsApp", "templateId": self.tpl["id"], "mode": "automatic"},
                {"action": "notify", "title": "Delayed Check-in"},
            ],
            "isActive": True,
        }).get_json()
        exec_res = self.client.post(f"/api/workflows/{wf['id']}/execute", json={"leadId": self.lead_a["id"]}).get_json()
        self.assertEqual(exec_res["executed"], 1)
        self.assertEqual(exec_res["failed"], 0)

        # Message queued with workflow_id set and rule_id NULL (no FK error!).
        q = self.client.get("/api/automation/messaging/queue", query_string={"leadId": self.lead_a["id"]}).get_json()
        self.assertEqual(len(q), 1)
        self.assertEqual(q[0]["workflowId"], wf["id"])
        self.assertIsNone(q[0]["ruleId"])

        # Delayed message MUST NOT send before its delay expires!
        self.assertEqual(self.client.post("/api/automation/messaging/queue/process").get_json()["sent"], 0)

        # Delayed notify MUST NOT exist yet, and executes once due_at arrives!
        with closing(sqlite3.connect(self.db_path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM notifications WHERE title='Delayed Check-in'").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM scheduled_workflow_actions WHERE status='Pending'").fetchone()[0], 1)
        with self.app.app_context():
            with transaction() as conn:
                due_res = process_due_workflow_actions(conn, now="2099-01-01T00:00:00Z")
        self.assertEqual(due_res["executed"], 1)
        with closing(sqlite3.connect(self.db_path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM notifications WHERE title='Delayed Check-in'").fetchone()[0], 1)

    def test_issue7_failed_delivery_webhook_updates_queue_status(self):
        self._stage_rule()
        self.client.patch(f"/api/leads/{self.lead_a['id']}", json={"status": self.target_stage})
        self.assertEqual(self.client.post("/api/automation/messaging/queue/process").get_json()["sent"], 1)
        pid = self.wa.sent[0]["id"]
        wh = self._signed_webhook({
            "provider": "fake", "providerMessageId": pid, "status": "Failed", "channel": "WhatsApp",
        })
        self.assertEqual(wh.status_code, 200)
        q = self.client.get("/api/automation/messaging/queue", query_string={"leadId": self.lead_a["id"]}).get_json()
        self.assertEqual(q[0]["status"], "Failed")
        self.assertEqual(q[0]["communicationStatus"], "Failed")

    def test_issue8_and_issue10_reminders_queued_not_sent_until_dispatched(self):
        ra = self.client.post(f"/api/leads/{self.lead_a['id']}/scheduling/requests", json={"text": "tomorrow at 3pm"}).get_json()
        booked = self.client.post(f"/api/leads/{self.lead_a['id']}/scheduling/requests/{ra['id']}/confirm", json={
            "slotId": ra["offeredSlots"][0]["id"], "confirmed": True,
        }).get_json()
        with self.app.app_context():
            with transaction() as conn:
                proc = process_due_reminders(conn, now="2099-01-01T00:00:00Z")
        self.assertGreaterEqual(proc["queued"], 1)
        self.assertEqual(proc["sent"], 0)
        with closing(sqlite3.connect(self.db_path)) as db:
            rows = db.execute(
                """SELECT r.status, c.status, r.sent_at
                   FROM appointment_reminders r JOIN communications c ON c.id=r.communication_id
                   WHERE r.appointment_id=?""",
                (booked["appointmentId"],),
            ).fetchall()
            self.assertTrue(len(rows) >= 1)
            for r_st, c_st, sent_at in rows:
                self.assertEqual(r_st, "Queued")
                self.assertEqual(c_st, "Draft")
                self.assertIsNone(sent_at)

    def test_v17_to_v18_migration_upgrades_cleanly(self):
        with closing(sqlite3.connect(self.db_path)) as db:
            db.execute("DROP TABLE scheduled_workflow_actions")
            db.execute("DELETE FROM schema_migrations WHERE version >= 18")
            db.execute("INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES (17,'2026-12-01T00:00:00.000Z')")
            db.commit()
        initialize_database(self.app)
        with closing(sqlite3.connect(self.db_path)) as db:
            versions = [r[0] for r in db.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()]
            self.assertIn(SCHEMA_VERSION, versions)
            cols = {r[1] for r in db.execute("PRAGMA table_info(auto_message_queue)").fetchall()}
            self.assertIn("workflow_id", cols)
            self.assertIn("recipient", cols)


if __name__ == "__main__":
    unittest.main()
