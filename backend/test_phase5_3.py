"""Phase 5.3 tests: controlled automatic messaging, templates, guardrails, concurrency & reconciliation."""
from __future__ import annotations

import hmac
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from .app import SCHEMA_VERSION, create_app, initialize_database, iso_datetime, utc_now
from .auto_messaging import _is_quiet_hours, process_queue
from .automation import run as run_automation
from .channels.base import Message
from .db import get_db


class RecordingAdapter:
    name = "fake"

    def __init__(self, handler=None):
        self.calls: list[Message] = []
        self.lock = threading.Lock()
        self.handler = handler

    def send(self, message: Message) -> str:
        with self.lock:
            self.calls.append(message)
            idx = len(self.calls)
        if self.handler:
            return self.handler(message, idx)
        return f"fake-{message.id}"


class Phase53AutoMessagingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.adapter = RecordingAdapter()
        self.app = create_app({
            "TESTING": True,
            "DATABASE": str(Path(folder.name) / "phase53.db"),
            "AUTOMATION_ENABLED": True,
            "AUTO_MESSAGING_ENABLED": True,
            "MESSAGING_WEBHOOK_SECRET": "phase53-secret",
            "CHANNEL_ADAPTERS": {ch: self.adapter for ch in ("WhatsApp", "SMS", "Email")},
        })
        self.client = self.app.test_client()
        self.login("admin@estateiq.com", "Admin@123")
        leads = self.client.get("/api/leads").get_json()
        self.lead = next(l for l in leads if not l["doNotContact"] and not l["status"].startswith("Closed"))
        self.lead_path = "/api/leads/" + self.lead["id"]
        self.client.patch(self.lead_path, json={
            "name": "Tariq Mahmood",
            "location": "DHA Phase 6",
            "propertyType": "House",
            "phone": "03001234567",
            "email": "tariq@example.com",
            "doNotContact": False,
        })
        self.lead = self.client.get(self.lead_path).get_json()

    def login(self, email: str, password: str):
        res = self.client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(res.status_code, 200, res.get_data(as_text=True))

    def configure(self, **overrides):
        payload = {
            "killSwitch": False,
            "mode": "automatic",
            "quietStartHour": 0,
            "quietEndHour": 0,
            "timezone": "UTC",
            "dailyLimit": 50,
            "perLeadDailyLimit": 5,
        }
        payload.update(overrides)
        res = self.client.patch("/api/automation/messaging/settings", json=payload)
        self.assertEqual(res.status_code, 200, res.get_data(as_text=True))
        return res.get_json()

    def create_template(self, channel="WhatsApp", body="Hi {{name}}, regarding {{location}} with {{agent_name}}.", approved=True, name="WA Welcome", subject=""):
        res = self.client.post("/api/automation/messaging/templates", json={
            "name": name, "channel": channel, "subject": subject, "body": body, "isApproved": approved,
        })
        return res

    def create_send_rule(self, template_id: str, channel="WhatsApp", trigger="stage_changed", mode="automatic", next_action=None):
        action = {"action": "send_message", "channel": channel, "templateId": template_id, "mode": mode}
        if next_action:
            action["nextAction"] = next_action
        res = self.client.post("/api/automation/rules", json={
            "name": f"Auto {channel}", "triggerType": trigger, "condition": {}, "action": action, "isActive": True,
        })
        self.assertEqual(res.status_code, 201, res.get_data(as_text=True))
        return res.get_json()

    def consent(self, channel="WhatsApp", status="Granted"):
        res = self.client.post(self.lead_path + "/consents", json={"channel": channel, "status": status})
        self.assertEqual(res.status_code, 201, res.get_data(as_text=True))

    def webhook(self, event):
        body = json.dumps(event).encode()
        stamp = str(int(time.time()))
        sig = hmac.digest(b"phase53-secret", stamp.encode() + b"." + body, "sha256").hex()
        return self.client.post("/api/webhooks/provider", data=body, content_type="application/json",
                                headers={"X-EstateIQ-Timestamp": stamp, "X-EstateIQ-Signature": sig})

    def next_stage(self):
        return "Contacted" if self.lead["status"] == "New" else "New"

    def test_consented_whatsapp_lead_submits_approved_message_and_next_action(self):
        self.configure()
        tpl = self.create_template().get_json()
        self.consent("WhatsApp", "Granted")
        self.create_send_rule(tpl["id"], next_action={"action": "create_followup", "type": "Call", "dueHours": 24})
        stage = self.next_stage()
        res = self.client.patch(self.lead_path, json={"status": stage, "allowDuplicate": True})
        self.assertEqual(res.status_code, 200, res.get_data(as_text=True))

        queue = self.client.get("/api/automation/messaging/queue").get_json()
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]["status"], "Sent" if False else "Queued")
        self.assertIn("Tariq Mahmood", queue[0]["body"])
        self.assertIn("DHA Phase 6", queue[0]["body"])

        result = self.client.post("/api/automation/messaging/queue/process", json={}).get_json()
        self.assertEqual(result["sent"], 1)
        self.assertEqual(len(self.adapter.calls), 1)
        self.assertEqual(self.adapter.calls[0].channel, "WhatsApp")
        self.assertEqual(self.adapter.calls[0].recipient, "+923001234567")

        comms = self.client.get(self.lead_path + "/communications").get_json()
        sent_comm = next(c for c in comms if c["provider"] == "fake")
        self.assertEqual(sent_comm["status"], "Sent")
        self.assertTrue(sent_comm["providerMessageId"].startswith("fake-"))

        followups = self.client.get("/api/followups?leadId=" + self.lead["id"]).get_json()
        self.assertTrue(any(f["type"] == "Call" and f["status"] == "Pending" for f in followups))

        runs = self.client.get("/api/automation/runs").get_json()
        self.assertTrue(any(r["status"] == "Executed" for r in runs))

    def test_missing_whatsapp_and_email_only_consent_block_whatsapp(self):
        self.configure()
        tpl = self.create_template().get_json()
        self.create_send_rule(tpl["id"])
        self.client.patch(self.lead_path, json={"status": self.next_stage(), "allowDuplicate": True})
        self.assertEqual(self.client.get("/api/automation/messaging/queue").get_json(), [])
        self.assertEqual(len(self.adapter.calls), 0)

        # Grant Email consent only: WhatsApp must still be blocked.
        self.consent("Email", "Granted")
        with self.app.app_context():
            db = get_db()
            run_automation(db, "stage_changed", self.lead["id"], event_ref="email-only-check")
            db.commit()
        self.assertEqual(self.client.get("/api/automation/messaging/queue").get_json(), [])
        self.assertEqual(len(self.adapter.calls), 0)

    def test_dnc_enabled_blocks_all_outreach(self):
        self.configure()
        self.consent("WhatsApp", "Granted")
        self.consent("Email", "Granted")
        self.client.patch(self.lead_path, json={"doNotContact": True})
        wa = self.create_template("WhatsApp", "Hi {{name}}", name="WA").get_json()
        em = self.create_template("Email", "Hi {{name}}", name="EM", subject="Hello").get_json()
        self.create_send_rule(wa["id"], channel="WhatsApp")
        self.create_send_rule(em["id"], channel="Email")
        self.client.patch(self.lead_path, json={"status": self.next_stage(), "allowDuplicate": True})
        self.assertEqual(self.client.get("/api/automation/messaging/queue").get_json(), [])
        self.assertEqual(len(self.adapter.calls), 0)

    def test_consent_revoked_while_queued_cancels_message(self):
        self.configure()
        tpl = self.create_template().get_json()
        self.consent("WhatsApp", "Granted")
        self.create_send_rule(tpl["id"])
        self.client.patch(self.lead_path, json={"status": self.next_stage(), "allowDuplicate": True})
        self.assertEqual(self.client.get("/api/automation/messaging/queue").get_json()[0]["status"], "Queued")

        self.consent("WhatsApp", "OptedOut")
        queue = self.client.get("/api/automation/messaging/queue").get_json()
        self.assertEqual(queue[0]["status"], "Cancelled")
        self.client.post("/api/automation/messaging/queue/process", json={})
        self.assertEqual(len(self.adapter.calls), 0)

    def test_duplicate_event_creates_one_message(self):
        self.configure()
        tpl = self.create_template().get_json()
        self.consent("WhatsApp", "Granted")
        self.create_send_rule(tpl["id"])
        stage = self.next_stage()
        with self.app.app_context():
            db = get_db()
            db.execute("UPDATE leads SET status=? WHERE id=?", (stage, self.lead["id"]))
            run_automation(db, "stage_changed", self.lead["id"], event_ref="dup-event-1")
            run_automation(db, "stage_changed", self.lead["id"], event_ref="dup-event-1")
            db.commit()
        queue = self.client.get("/api/automation/messaging/queue").get_json()
        self.assertEqual(len(queue), 1)
        runs = self.client.get("/api/automation/runs").get_json()
        self.assertIn("Duplicate event", [r["detail"] for r in runs])

    def test_two_workers_processing_same_message_submits_once(self):
        self.configure()
        tpl = self.create_template().get_json()
        self.consent("WhatsApp", "Granted")
        self.create_send_rule(tpl["id"])
        self.client.patch(self.lead_path, json={"status": self.next_stage(), "allowDuplicate": True})

        entered = threading.Event()
        release = threading.Event()

        def slow_send(msg, idx):
            entered.set()
            release.wait(timeout=3)
            return f"slow-{msg.id}"

        self.adapter.handler = slow_send
        results = []

        def run_worker(name):
            with self.app.app_context():
                results.append(process_queue(worker_id=name))

        t1 = threading.Thread(target=run_worker, args=("w1",))
        t2 = threading.Thread(target=run_worker, args=("w2",))
        t1.start()
        self.assertTrue(entered.wait(timeout=3))
        t2.start()
        time.sleep(0.1)
        release.set()
        t1.join(timeout=5)
        t2.join(timeout=5)

        self.assertEqual(len(self.adapter.calls), 1)
        self.assertEqual(sum(r["sent"] for r in results), 1)
        self.assertEqual(self.client.get("/api/automation/messaging/queue").get_json()[0]["status"], "Sent")

    def test_quiet_hours_defers_message(self):
        # Set quiet window to cover the entire current UTC hour.
        now_hour = utc_now().hour
        self.configure(quietStartHour=now_hour, quietEndHour=(now_hour + 2) % 24, timezone="UTC")
        tpl = self.create_template().get_json()
        self.consent("WhatsApp", "Granted")
        self.create_send_rule(tpl["id"])
        self.client.patch(self.lead_path, json={"status": self.next_stage(), "allowDuplicate": True})

        queue = self.client.get("/api/automation/messaging/queue").get_json()
        self.assertEqual(queue[0]["status"], "Deferred")
        self.assertEqual(queue[0]["reason"], "Quiet hours")
        self.client.post("/api/automation/messaging/queue/process", json={})
        self.assertEqual(len(self.adapter.calls), 0)

        # Verify overnight window helper directly.
        fake_settings = {"quiet_start_hour": 21, "quiet_end_hour": 8, "timezone": "Asia/Karachi"}
        night_utc = datetime(2026, 12, 25, 18, 0, tzinfo=timezone.utc)  # 23:00 PKT
        quiet, reopen = _is_quiet_hours(night_utc, fake_settings)
        self.assertTrue(quiet)
        self.assertEqual(reopen, datetime(2026, 12, 26, 3, 0, tzinfo=timezone.utc))  # 08:00 PKT

    def test_daily_and_per_lead_limits_defer_messages(self):
        self.configure(dailyLimit=1, perLeadDailyLimit=5)
        tpl = self.create_template().get_json()
        self.consent("WhatsApp", "Granted")
        self.create_send_rule(tpl["id"])
        self.client.patch(self.lead_path, json={"status": self.next_stage(), "allowDuplicate": True})
        self.assertEqual(self.client.post("/api/automation/messaging/queue/process", json={}).get_json()["sent"], 1)

        with self.app.app_context():
            db = get_db()
            run_automation(db, "stage_changed", self.lead["id"], event_ref="second-send")
            db.commit()
        items = self.client.get("/api/automation/messaging/queue").get_json()
        deferred = next(i for i in items if i["status"] == "Deferred")
        self.assertEqual(deferred["reason"], "Daily limit reached")

        # Now raise global limit, restrict per-lead limit to 1.
        self.configure(dailyLimit=50, perLeadDailyLimit=1)
        with self.app.app_context():
            db = get_db()
            run_automation(db, "stage_changed", self.lead["id"], event_ref="third-send")
            db.commit()
        items = self.client.get("/api/automation/messaging/queue").get_json()
        self.assertTrue(any(i["reason"] == "Per-lead daily limit reached" for i in items))

    def test_invalid_template_variable_and_unapproved_template_block_submission(self):
        self.assertEqual(self.create_template(body="Hi {{secret_token}}", name="Bad1").status_code, 400)
        self.assertEqual(self.create_template(body="Hi {name}", name="Bad2").status_code, 400)
        self.assertEqual(self.create_template(body="Hi {{name", name="Bad3").status_code, 400)

        self.configure()
        draft_tpl = self.create_template(approved=False, name="Unapproved").get_json()
        self.consent("WhatsApp", "Granted")
        rule = self.create_send_rule(draft_tpl["id"])
        self.assertFalse(rule["executionEnabled"])
        self.assertEqual(rule["blockedReason"], "Template not approved")
        self.client.patch(self.lead_path, json={"status": self.next_stage(), "allowDuplicate": True})
        self.assertEqual(len(self.adapter.calls), 0)

        # Missing lead variable blocks submission.
        self.client.patch(self.lead_path, json={"propertyTitle": ""})
        missing_var_tpl = self.create_template(body="Hi {{name}} about {{property_title}}", approved=True, name="NeedsTitle").get_json()
        with self.app.app_context():
            db = get_db()
            db.execute("UPDATE leads SET property_title='' WHERE id=?", (self.lead["id"],))
            db.commit()
        r2 = self.create_send_rule(missing_var_tpl["id"], trigger="lead_created")
        with self.app.app_context():
            db = get_db()
            run_automation(db, "lead_created", self.lead["id"], event_ref="missing-var")
            db.commit()
        self.assertEqual(self.client.get("/api/automation/messaging/queue").get_json(), [])
        runs = self.client.get("/api/automation/runs?ruleId=" + r2["id"]).get_json()
        self.assertIn("Missing template variable: property_title", [r["detail"] for r in runs])

    def test_provider_timeout_reconciles_before_retry_and_webhook_resolves(self):
        self.configure()
        tpl = self.create_template().get_json()
        self.consent("WhatsApp", "Granted")
        self.create_send_rule(tpl["id"])
        self.client.patch(self.lead_path, json={"status": self.next_stage(), "allowDuplicate": True})

        def timeout_send(msg, idx):
            raise TimeoutError("Provider timed out")

        self.adapter.handler = timeout_send
        res = self.client.post("/api/automation/messaging/queue/process", json={}).get_json()
        self.assertEqual(res["needsReconciliation"], 1)
        item = self.client.get("/api/automation/messaging/queue").get_json()[0]
        self.assertEqual(item["status"], "NeedsReconciliation")
        self.assertEqual(item["communicationStatus"], "Draft")

        # Worker must NOT retry a NeedsReconciliation item.
        self.adapter.handler = None
        res2 = self.client.post("/api/automation/messaging/queue/process", json={}).get_json()
        self.assertEqual(res2["processed"], 0)
        self.assertEqual(len(self.adapter.calls), 1)

        # Requeue must require explicit confirmation.
        rec_path = f"/api/automation/messaging/queue/{item['id']}/reconcile"
        self.assertEqual(self.client.post(rec_path, json={"resolution": "requeue"}).status_code, 400)

        # Delayed signed webhook resolves both communication and queue item.
        wh = self.webhook({
            "provider": "fake",
            "providerMessageId": "fake-late-1",
            "communicationId": item["communicationId"],
            "channel": "WhatsApp",
            "status": "Delivered",
        })
        self.assertEqual(wh.status_code, 200, wh.get_data(as_text=True))
        item_after = self.client.get("/api/automation/messaging/queue").get_json()[0]
        self.assertEqual(item_after["status"], "Sent")
        self.assertEqual(item_after["communicationStatus"], "Delivered")

    def test_provider_rejection_records_failure(self):
        self.configure()
        tpl = self.create_template().get_json()
        self.consent("WhatsApp", "Granted")
        self.create_send_rule(tpl["id"])
        self.client.patch(self.lead_path, json={"status": self.next_stage(), "allowDuplicate": True})

        def reject_send(msg, idx):
            raise ValueError("Invalid WhatsApp template window")

        self.adapter.handler = reject_send
        res = self.client.post("/api/automation/messaging/queue/process", json={}).get_json()
        self.assertEqual(res["failed"], 1)
        item = self.client.get("/api/automation/messaging/queue").get_json()[0]
        self.assertEqual(item["status"], "Failed")
        self.assertIn("Provider rejected", item["reason"])
        self.assertEqual(item["communicationStatus"], "Failed")

    def test_kill_switch_stops_all_submissions(self):
        self.configure(killSwitch=False)
        tpl = self.create_template().get_json()
        self.consent("WhatsApp", "Granted")
        self.create_send_rule(tpl["id"])
        self.client.patch(self.lead_path, json={"status": self.next_stage(), "allowDuplicate": True})

        # Flip emergency kill switch ON before processing.
        self.configure(killSwitch=True)
        self.assertEqual(self.client.post("/api/automation/messaging/queue/process", json={}).status_code, 409)
        with self.app.app_context():
            self.assertEqual(process_queue()["sent"], 0)
        self.assertEqual(len(self.adapter.calls), 0)

    def test_human_approval_mode_waits_for_admin_approval(self):
        self.configure(killSwitch=False, mode="approval")
        tpl = self.create_template().get_json()
        self.consent("WhatsApp", "Granted")
        self.create_send_rule(tpl["id"], mode="automatic")  # Global approval mode wins!
        self.client.patch(self.lead_path, json={"status": self.next_stage(), "allowDuplicate": True})

        item = self.client.get("/api/automation/messaging/queue").get_json()[0]
        self.assertEqual(item["status"], "PendingApproval")
        self.client.post("/api/automation/messaging/queue/process", json={})
        self.assertEqual(len(self.adapter.calls), 0)

        approved = self.client.post(f"/api/automation/messaging/queue/{item['id']}/approve", json={"sendNow": True})
        self.assertEqual(approved.status_code, 200, approved.get_data(as_text=True))
        self.assertEqual(approved.get_json()["status"], "Sent")
        self.assertEqual(len(self.adapter.calls), 1)

    def test_dry_run_generates_no_external_communication(self):
        self.configure()
        tpl = self.create_template().get_json()
        self.consent("WhatsApp", "Granted")
        rule = self.create_send_rule(tpl["id"])
        preview = self.client.post(f"/api/automation/rules/{rule['id']}/dry-run", json={"leadId": self.lead["id"]}).get_json()
        self.assertEqual(preview["matched"], 1)
        self.assertEqual(self.client.get("/api/automation/messaging/queue").get_json(), [])
        self.assertEqual(len(self.adapter.calls), 0)

    def test_unauthorized_agent_cannot_modify_phase53_resources(self):
        tpl = self.create_template().get_json()
        users = self.client.get("/api/users").get_json()
        agent = next(u for u in users if u["role"] == "agent")
        self.login(agent["email"], "Agent@123")
        for method, url, payload in (
            ("GET", "/api/automation/messaging/settings", None),
            ("PATCH", "/api/automation/messaging/settings", {"killSwitch": False}),
            ("GET", "/api/automation/messaging/templates", None),
            ("POST", "/api/automation/messaging/templates", {"name": "X", "channel": "SMS", "body": "Hi"}),
            ("PATCH", f"/api/automation/messaging/templates/{tpl['id']}", {"isApproved": True}),
            ("DELETE", f"/api/automation/messaging/templates/{tpl['id']}", None),
            ("GET", "/api/automation/messaging/queue", None),
            ("POST", "/api/automation/messaging/queue/process", {}),
            ("POST", "/api/automation/rules", {"name": "Hack", "triggerType": "lead_created", "action": {"action": "notify"}}),
        ):
            fn = getattr(self.client, method.lower())
            res = fn(url, json=payload) if payload is not None else fn(url)
            self.assertEqual(res.status_code, 403, f"{method} {url} -> {res.status_code}")

    def test_upgrade_v11_to_v12_adds_phase53_tables_safely(self):
        with closing(sqlite3.connect(self.app.config["DATABASE"])) as db:
            db.execute("DROP TABLE auto_message_queue")
            db.execute("DROP TABLE auto_message_settings")
            db.execute("DROP TABLE message_templates")
            db.execute("DELETE FROM schema_migrations WHERE version >= 12")
            db.execute("INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES (11,'2026-12-01T00:00:00.000Z')")
            db.commit()
        initialize_database(self.app)
        with closing(sqlite3.connect(self.app.config["DATABASE"])) as db:
            versions = [r[0] for r in db.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()]
            self.assertIn(SCHEMA_VERSION, versions)
            kill_switch, mode = db.execute("SELECT kill_switch, mode FROM auto_message_settings WHERE id='default'").fetchone()
            self.assertEqual((kill_switch, mode), (1, "approval"))
            approved_count = db.execute("SELECT COUNT(*) FROM message_templates WHERE is_approved=1").fetchone()[0]
            self.assertEqual(approved_count, 0)


if __name__ == "__main__":
    unittest.main()
