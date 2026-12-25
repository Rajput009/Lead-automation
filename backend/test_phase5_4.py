"""Phase 5.4 tests: multi-step lead nurturing with simulated 14-day clock, branching, retries & restarts."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .app import SCHEMA_VERSION, create_app, initialize_database, iso_datetime
from .db import get_db
from .nurturing import enroll_lead, process_nurture


class Phase54NurturingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db_path = str(Path(folder.name) / "phase54.db")
        self.app_cfg = {
            "TESTING": True,
            "DATABASE": self.db_path,
            "AUTOMATION_ENABLED": True,
            "AUTO_MESSAGING_ENABLED": True,
            "CHANNEL_ADAPTERS": {},
        }
        self.app = create_app(self.app_cfg)
        self.client = self.app.test_client()
        self.login("admin@estateiq.com", "Admin@123")
        leads = self.client.get("/api/leads").get_json()
        self.lead = next(l for l in leads if not l["doNotContact"] and not l["status"].startswith("Closed"))
        self.lead_path = "/api/leads/" + self.lead["id"]
        self.client.patch(self.lead_path, json={
            "name": "Usman Qureshi",
            "location": "DHA Phase 6",
            "propertyType": "House",
            "preferredChannel": "Email",
            "phone": "03001234567",
            "email": "usman@example.com",
            "doNotContact": False,
        })
        self.lead = self.client.get(self.lead_path).get_json()
        self.client.post(self.lead_path + "/consents", json={"channel": "Email", "status": "Granted"})

    def login(self, email: str, password: str):
        res = self.client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(res.status_code, 200, res.get_data(as_text=True))

    def create_approved_template(self, channel="Email", name="Nurture Email"):
        res = self.client.post("/api/automation/messaging/templates", json={
            "name": name,
            "channel": channel,
            "subject": "Inquiry for {{location}}",
            "body": "Hello {{name}}, {{agent_name}} is here to help with {{property_type}} in {{location}}.",
            "isApproved": True,
        })
        self.assertEqual(res.status_code, 201, res.get_data(as_text=True))
        return res.get_json()

    def create_sequence(self, *, name="Test 14d", status="Active", campaign_id=None, steps=None, stop_on_reply=True, max_retries=2, retry_delay=30):
        payload = {
            "name": name,
            "status": status,
            "campaignId": campaign_id,
            "stopOnReply": stop_on_reply,
            "maxRetries": max_retries,
            "retryDelayMinutes": retry_delay,
            "steps": steps or [
                {"stepOrder": 1, "delayHours": 0, "actionType": "create_followup", "channel": "Call", "title": "First call"},
                {"stepOrder": 2, "delayHours": 24, "actionType": "notify", "title": "Day 1 check"},
            ],
        }
        res = self.client.post("/api/nurture/sequences", json=payload)
        self.assertEqual(res.status_code, 201, res.get_data(as_text=True))
        return res.get_json()

    def enroll_at(self, seq_id: str, lead_id: str, start_dt: datetime):
        with self.app.app_context():
            db = get_db()
            db.execute("BEGIN IMMEDIATE")
            row = enroll_lead(db, seq_id, lead_id, enrolled_at=start_dt)
            db.commit()
            return dict(row)

    def test_sequence_starts_once_and_prevents_overlapping_sequences(self):
        s1 = self.create_sequence(name="Seq One")
        s2 = self.create_sequence(name="Seq Two")
        r1 = self.client.post(f"/api/nurture/sequences/{s1['id']}/enroll", json={"leadId": self.lead["id"]})
        self.assertEqual(r1.status_code, 201, r1.get_data(as_text=True))
        # Duplicate enroll in same sequence blocked.
        r_dup = self.client.post(f"/api/nurture/sequences/{s1['id']}/enroll", json={"leadId": self.lead["id"]})
        self.assertEqual(r_dup.status_code, 409)
        # Overlapping enroll in another sequence blocked.
        r_overlap = self.client.post(f"/api/nurture/sequences/{s2['id']}/enroll", json={"leadId": self.lead["id"]})
        self.assertEqual(r_overlap.status_code, 409)

    def test_complete_14_day_sequence_with_simulated_clock(self):
        # Ensure an available property matches the lead's location and type.
        prop = self.client.post("/api/properties", json={
            "title": "DHA Phase 6 Corner House",
            "location": "DHA Phase 6",
            "propertyType": "House",
            "purpose": "Buy",
            "price": self.lead["budgetMax"],
            "status": "Available",
        })
        self.assertEqual(prop.status_code, 201, prop.get_data(as_text=True))

        tpl = self.create_approved_template(channel="Email")
        # Enable approval-mode messaging so Step 1 queues cleanly without external send.
        self.client.patch("/api/automation/messaging/settings", json={"killSwitch": True, "mode": "approval"})
        seq = self.create_sequence(
            name="Full 14-day pilot",
            steps=[
                {"stepOrder": 1, "delayHours": 0, "actionType": "send_message", "templateId": tpl["id"], "title": "Welcome", "config": {"mode": "approval"}},
                {"stepOrder": 2, "delayHours": 24, "actionType": "check_response", "title": "Check response"},
                {"stepOrder": 3, "delayHours": 48, "actionType": "create_followup", "title": "Follow-up reminder", "config": {"dueHours": 24}},
                {"stepOrder": 4, "delayHours": 72, "actionType": "recommend_properties", "title": "Recommend properties", "config": {"limit": 3}},
                {"stepOrder": 5, "delayHours": 120, "actionType": "create_followup", "channel": "Call", "title": "Propose callback"},
                {"stepOrder": 6, "delayHours": 168, "actionType": "escalate", "title": "Escalate to agent"},
                {"stepOrder": 7, "delayHours": 336, "actionType": "move_to_nurture", "title": "Long-term nurture"},
            ],
        )
        t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
        enr = self.enroll_at(seq["id"], self.lead["id"], t0)

        with self.app.app_context():
            # Step 1 (Day 0): Welcome message queued for approval on lead's preferred channel (Email).
            s1 = process_nurture(now=t0)
            self.assertEqual(s1["executed"], 1)
            # Future step (24h) must remain pending before due time.
            self.assertEqual(process_nurture(now=t0 + timedelta(hours=23))["processed"], 0)
            # Step 2 (24h): Check response.
            self.assertEqual(process_nurture(now=t0 + timedelta(hours=24))["executed"], 1)
            # Step 3 (48h): Follow-up reminder.
            self.assertEqual(process_nurture(now=t0 + timedelta(hours=48))["executed"], 1)
            # Step 4 (Day 3 / 72h): Recommend properties.
            self.assertEqual(process_nurture(now=t0 + timedelta(hours=72))["executed"], 1)
            # Step 5 (Day 5 / 120h): Propose callback.
            self.assertEqual(process_nurture(now=t0 + timedelta(hours=120))["executed"], 1)
            # Step 6 (Day 7 / 168h): Escalate to agent.
            self.assertEqual(process_nurture(now=t0 + timedelta(hours=168))["executed"], 1)
            # Before Day 14: still pending.
            self.assertEqual(process_nurture(now=t0 + timedelta(hours=335))["processed"], 0)
            # Step 7 (Day 14 / 336h): Move to long-term nurturing & complete!
            s7 = process_nurture(now=t0 + timedelta(hours=336))
            self.assertEqual(s7["completed"], 1)

        detail = self.client.get(f"/api/nurture/enrollments/{enr['id']}").get_json()
        self.assertEqual(detail["status"], "Completed")
        self.assertEqual([r["stepOrder"] for r in detail["runs"]], [1, 2, 3, 4, 5, 6, 7])
        self.assertTrue(all(r["status"] == "Executed" for r in detail["runs"]))

        # Verify side effects: Email message queued on preferred channel, internal property note, escalation task, Long-term Nurture tag.
        q = self.client.get("/api/automation/messaging/queue?leadId=" + self.lead["id"]).get_json()
        self.assertEqual(len(q), 1)
        self.assertEqual(q[0]["channel"], "Email")
        comms = self.client.get(self.lead_path + "/communications").get_json()
        self.assertTrue(any(c["direction"] == "Internal" and "DHA Phase 6 Corner House" in c["body"] for c in comms))
        tasks = self.client.get("/api/tasks?leadId=" + self.lead["id"]).get_json()
        self.assertTrue(any(t["type"] == "Escalation" for t in tasks))
        lead_after = self.client.get(self.lead_path).get_json()
        self.assertEqual(lead_after["nextAction"], "Long-term nurturing")

    def test_customer_reply_pauses_sequence_and_cancels_pending_messages(self):
        tpl = self.create_approved_template(channel="Email")
        self.client.patch("/api/automation/messaging/settings", json={"killSwitch": True, "mode": "approval"})
        seq = self.create_sequence(steps=[
            {"stepOrder": 1, "delayHours": 0, "actionType": "send_message", "templateId": tpl["id"], "title": "Welcome"},
            {"stepOrder": 2, "delayHours": 24, "actionType": "notify", "title": "Follow-up"},
        ])
        t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
        enr = self.enroll_at(seq["id"], self.lead["id"], t0)
        with self.app.app_context():
            process_nurture(now=t0)
        # Inbound reply arrives.
        res = self.client.post(self.lead_path + "/communications", json={
            "channel": "Email", "direction": "Inbound", "status": "Received", "body": "Yes, send me floor plans."
        })
        self.assertEqual(res.status_code, 201, res.get_data(as_text=True))

        detail = self.client.get(f"/api/nurture/enrollments/{enr['id']}").get_json()
        self.assertEqual(detail["status"], "Paused")
        self.assertEqual(detail["exitReason"], "Customer replied")
        q = self.client.get("/api/automation/messaging/queue?leadId=" + self.lead["id"]).get_json()
        self.assertEqual(q[0]["status"], "Cancelled")

    def test_opt_out_immediately_stops_sequence(self):
        seq = self.create_sequence()
        t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
        enr = self.enroll_at(seq["id"], self.lead["id"], t0)
        self.client.post(self.lead_path + "/consents", json={"channel": "Email", "status": "OptedOut"})
        detail = self.client.get(f"/api/nurture/enrollments/{enr['id']}").get_json()
        self.assertEqual(detail["status"], "Cancelled")
        with self.app.app_context():
            self.assertEqual(process_nurture(now=t0 + timedelta(days=3))["processed"], 0)

    def test_closed_and_converted_leads_exit_sequence(self):
        seq = self.create_sequence()
        t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
        enr = self.enroll_at(seq["id"], self.lead["id"], t0)
        self.client.patch(self.lead_path, json={"status": "Closed Won", "allowDuplicate": True})
        detail = self.client.get(f"/api/nurture/enrollments/{enr['id']}").get_json()
        self.assertEqual(detail["status"], "Exited")
        self.assertEqual(detail["exitReason"], "Lead converted")

    def test_lead_reassignment_transfers_responsibility(self):
        users = self.client.get("/api/users").get_json()
        other_agent = next(u for u in users if u["role"] == "agent" and u["id"] != self.lead["agentId"])
        old_agent = next(u for u in users if u["id"] == self.lead["agentId"])

        seq = self.create_sequence(steps=[
            {"stepOrder": 1, "delayHours": 0, "actionType": "create_task", "title": "Transferred task"},
        ])
        t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
        enr = self.enroll_at(seq["id"], self.lead["id"], t0)
        self.client.patch(self.lead_path, json={"agentId": other_agent["id"], "allowDuplicate": True})

        detail = self.client.get(f"/api/nurture/enrollments/{enr['id']}").get_json()
        self.assertEqual(detail["agentId"], other_agent["id"])
        with self.app.app_context():
            process_nurture(now=t0)
        tasks = self.client.get("/api/tasks?leadId=" + self.lead["id"]).get_json()
        created = next(t for t in tasks if t["title"] == "Transferred task")
        self.assertEqual(created["agentId"], other_agent["id"])

        # Previous agent can no longer view the enrollment.
        self.login(old_agent["email"], "Agent@123")
        self.assertEqual(self.client.get(f"/api/nurture/enrollments/{enr['id']}").status_code, 404)

    def test_server_restart_preserves_sequence_progress(self):
        seq = self.create_sequence(steps=[
            {"stepOrder": 1, "delayHours": 0, "actionType": "notify", "title": "Step one"},
            {"stepOrder": 2, "delayHours": 24, "actionType": "notify", "title": "Step two"},
        ])
        t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
        enr = self.enroll_at(seq["id"], self.lead["id"], t0)
        with self.app.app_context():
            self.assertEqual(process_nurture(now=t0)["executed"], 1)

        # Simulate full server restart with a fresh Flask app instance on the same SQLite DB.
        restarted = create_app(self.app_cfg)
        with restarted.app_context():
            self.assertEqual(process_nurture(now=t0 + timedelta(hours=1))["processed"], 0)
            self.assertEqual(process_nurture(now=t0 + timedelta(hours=24))["executed"], 1)
            db = get_db()
            runs = db.execute("SELECT step_order, status FROM nurture_step_runs WHERE enrollment_id=? ORDER BY step_order", (enr["id"],)).fetchall()
            self.assertEqual([(r["step_order"], r["status"]) for r in runs], [(1, "Executed"), (2, "Executed")])
            status = db.execute("SELECT status FROM nurture_enrollments WHERE id=?", (enr["id"],)).fetchone()[0]
            self.assertEqual(status, "Completed")

    def test_failed_step_follows_retry_policy_then_pauses(self):
        seq = self.create_sequence(max_retries=2, retry_delay=30)
        t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
        enr = self.enroll_at(seq["id"], self.lead["id"], t0)

        def boom(*args):
            raise RuntimeError("Transient outage")

        with self.app.app_context():
            # Attempt 1 -> Retrying (+30m)
            self.assertEqual(process_nurture(now=t0, step_executor=boom)["retrying"], 1)
            # Not due before +30m
            self.assertEqual(process_nurture(now=t0 + timedelta(minutes=29), step_executor=boom)["processed"], 0)
            # Attempt 2 -> Retrying (+30m)
            self.assertEqual(process_nurture(now=t0 + timedelta(minutes=30), step_executor=boom)["retrying"], 1)
            # Attempt 3 (> max_retries=2) -> Failed & Paused
            self.assertEqual(process_nurture(now=t0 + timedelta(minutes=60), step_executor=boom)["failed"], 1)

        detail = self.client.get(f"/api/nurture/enrollments/{enr['id']}").get_json()
        self.assertEqual(detail["status"], "Paused")
        self.assertEqual([r["status"] for r in detail["runs"]], ["Retrying", "Retrying", "Failed"])

    def test_paused_sequence_and_paused_campaign_perform_no_actions(self):
        camp = self.client.post("/api/campaigns", json={"name": "Spring Promo", "status": "Paused"}).get_json()
        seq_paused_camp = self.create_sequence(name="Paused Campaign Seq", status="Active", campaign_id=camp["id"])
        seq_paused = self.create_sequence(name="Paused Seq", status="Paused")
        t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
        self.enroll_at(seq_paused_camp["id"], self.lead["id"], t0)
        with self.app.app_context():
            self.assertEqual(process_nurture(now=t0 + timedelta(days=5))["processed"], 0)
        # Switch lead to paused sequence check.
        enr = self.client.get("/api/nurture/enrollments?leadId=" + self.lead["id"]).get_json()[0]
        self.client.post(f"/api/nurture/enrollments/{enr['id']}/exit", json={"reason": "Switch"})
        self.enroll_at(seq_paused["id"], self.lead["id"], t0)
        with self.app.app_context():
            self.assertEqual(process_nurture(now=t0 + timedelta(days=5))["processed"], 0)

    def test_branch_condition_based_on_customer_interest(self):
        seq = self.create_sequence(steps=[
            {"stepOrder": 1, "delayHours": 0, "actionType": "notify", "title": "Interested offer", "branchCondition": "interested"},
            {"stepOrder": 2, "delayHours": 1, "actionType": "notify", "title": "Soft re-engage", "branchCondition": "not_interested"},
        ])
        self.client.patch(self.lead_path, json={"outcome": "Interested"})
        t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
        enr = self.enroll_at(seq["id"], self.lead["id"], t0)
        with self.app.app_context():
            self.assertEqual(process_nurture(now=t0)["executed"], 1)
            self.assertEqual(process_nurture(now=t0 + timedelta(hours=1))["skipped"], 1)
        runs = self.client.get(f"/api/nurture/enrollments/{enr['id']}").get_json()["runs"]
        self.assertEqual([r["status"] for r in runs], ["Executed", "Skipped"])

    def test_unauthorized_agent_cannot_modify_sequences(self):
        seq = self.create_sequence()
        users = self.client.get("/api/users").get_json()
        agent = next(u for u in users if u["role"] == "agent")
        self.login(agent["email"], "Agent@123")
        self.assertEqual(self.client.post("/api/nurture/sequences", json={"name": "X", "steps": [{"actionType": "notify"}]}).status_code, 403)
        self.assertEqual(self.client.patch(f"/api/nurture/sequences/{seq['id']}", json={"status": "Paused"}).status_code, 403)
        self.assertEqual(self.client.delete(f"/api/nurture/sequences/{seq['id']}").status_code, 403)
        self.assertEqual(self.client.post("/api/nurture/process", json={}).status_code, 403)

    def test_upgrade_v12_to_v13_adds_nurture_tables_and_default_sequence(self):
        with closing(sqlite3.connect(self.db_path)) as db:
            for tbl in ("nurture_step_runs", "nurture_enrollments", "nurture_steps", "nurture_sequences"):
                db.execute(f"DROP TABLE {tbl}")
            db.execute("DELETE FROM schema_migrations WHERE version >= 13")
            db.execute("INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES (12,'2026-12-01T00:00:00.000Z')")
            db.commit()
        initialize_database(self.app)
        with closing(sqlite3.connect(self.db_path)) as db:
            versions = [r[0] for r in db.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()]
            self.assertIn(SCHEMA_VERSION, versions)
            seq = db.execute("SELECT id, name, status FROM nurture_sequences").fetchone()
            self.assertIsNotNone(seq)
            self.assertEqual(seq[2], "Paused")
            step_count = db.execute("SELECT COUNT(*) FROM nurture_steps WHERE sequence_id=?", (seq[0],)).fetchone()[0]
            self.assertEqual(step_count, 7)


if __name__ == "__main__":
    unittest.main()
