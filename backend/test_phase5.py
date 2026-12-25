import unittest
import tempfile
from pathlib import Path

from .app import create_app


class AutomationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = create_app({"TESTING":True, "DATABASE":str(Path(folder.name)/"pilot.db"),
                               "AUTOMATION_ENABLED":True})
        self.client = self.app.test_client()
        self.client.post("/api/auth/login", json={"email":"admin@estateiq.com","password":"Admin@123"})
        self.rules = "/api/automation/rules"
        self.lead = next(l for l in self.client.get("/api/leads").get_json()
                         if not l["doNotContact"] and not l["status"].startswith("Closed"))
        self.path = "/api/leads/" + self.lead["id"]

    def create(self, kind, trigger="stage_changed", **options):
        response = self.client.post(self.rules, json=dict(name="Pilot "+kind, triggerType=trigger,
            action=dict(action=kind, **options), isActive=True))
        self.assertEqual(response.status_code,201,response.data)
        return response.get_json()

    def runs(self):
        return self.client.get("/api/automation/runs").get_json()

    def test_preview_and_actions(self):
        task = self.create("create_task", taskType="Call", dueHours=2)
        self.assertTrue(task["executionEnabled"])
        self.create("create_draft",channel="SMS",body="Review me")
        self.create("notify")
        self.assertFalse(self.create("send")["executionEnabled"])
        preview = self.client.post(self.rules+"/"+task["id"]+"/dry-run",json={"leadId":self.lead["id"]})
        self.assertEqual(preview.get_json()["matched"],1)
        self.assertEqual(self.runs(),[])
        stage = "Contacted" if self.lead["status"]=="New" else "New"
        for _ in range(2):
            result = self.client.patch(self.path,json={"status":stage,"allowDuplicate":True})
            self.assertEqual(result.status_code,200,result.data)
        self.assertCountEqual([r["status"] for r in self.runs()],["Executed"]*3+["Skipped"])
        rows = self.client.get(self.path+"/communications").get_json()
        self.assertEqual([r["status"] for r in rows if r["body"]=="Review me"],["Draft"])
        tasks = self.client.get("/api/tasks").get_json()
        self.assertEqual(sum(r["title"]=="Pilot create_task" for r in tasks),1)

    def test_switch_and_optout(self):
        self.create("set_dnc","opt_out")
        self.create("create_draft","opt_out",channel="SMS")
        self.client.post(self.path+"/consents",json=dict(channel="Call",status="OptedOut"))
        self.assertCountEqual([r["status"] for r in self.runs()],["Executed","Skipped"])
        self.app.config["AUTOMATION_ENABLED"] = False
        self.client.post(self.path+"/consents",json=dict(channel="Call",status="OptedOut"))
        self.assertEqual(len(self.runs()),2)
        self.assertFalse(any(r["executionEnabled"] for r in self.client.get(self.rules).get_json()))

    def test_lead_creation(self):
        self.create("create_task","lead_created")
        result = self.client.post("/api/leads",json=dict(self.lead,allowDuplicate=True,status="New"))
        self.assertEqual(result.status_code,201,result.data)
        self.assertEqual(self.runs()[0]["status"],"Executed")

    def test_scheduled_followups_and_escalation(self):
        from .db import get_db
        from .app import iso_datetime, utc_now
        from datetime import timedelta
        old = iso_datetime(utc_now() - timedelta(days=5))
        sent = iso_datetime(utc_now() - timedelta(days=3))
        lid = self.lead["id"]
        endpoint = "/api/automation/check-due"
        with self.app.app_context():
            db = get_db()
            db.execute("UPDATE leads SET do_not_contact=1 WHERE id<>?", (lid,))
            db.execute("DELETE FROM followups WHERE lead_id=?", (lid,))
            db.execute("UPDATE tasks SET status='Completed' WHERE lead_id=?", (lid,))
            db.execute("UPDATE leads SET stage_entered_at=?,last_outbound_at=?,last_inbound_at=? WHERE id=?",
                       (old, sent, iso_datetime(), lid))
            db.commit()
            rule = self.create("create_followup","no_response",type="Email",dueHours=3)
            self.assertTrue(rule["executionEnabled"])
            preview = self.rules+"/"+rule["id"]+"/dry-run"
            self.assertEqual(self.client.post(preview,json={}).get_json()["matched"],0)
            db.execute("UPDATE leads SET last_inbound_at=NULL WHERE id=?", (lid,))
            db.commit()
            self.assertEqual(self.client.post(preview,json={}).get_json()["matched"],1)
            self.assertEqual(self.runs(),[])
            def check(n):
                response = self.client.post(endpoint,json={})
                self.assertEqual(response.get_json(),dict(executed=n,failed=0),response.data)
            check(1)
            check(0)
            fu = db.execute("SELECT * FROM followups WHERE lead_id=?", (lid,)).fetchone()
            self.assertEqual(fu["type"],"Email")
            self.assertEqual(fu["agent_id"], self.lead["agentId"])
            self.assertGreater(fu["due_at"], iso_datetime())
            db.execute("UPDATE followups SET due_at=? WHERE id=?", (old,fu["id"]))
            db.commit()
            self.create("notify","sla_breach")
            check(1)
            check(0)
            self.assertTrue(db.execute("SELECT 1 FROM notifications WHERE id LIKE 'fu_escal_%_a%'").fetchone())
            db.execute("UPDATE followups SET status='Completed' WHERE id=?", (fu["id"],))
            db.commit()
            check(0)
            alerts = self.client.get("/api/notifications").get_json()["items"]
            self.assertTrue(any(n["id"].startswith("fu_escal_") and n["readAt"] for n in alerts))
            db.execute("UPDATE leads SET last_outbound_at=NULL WHERE id=?", (lid,))
            db.execute("UPDATE sla_policies SET escalate_to_admin=0")
            db.commit()
            check(1)
            self.assertFalse(db.execute("SELECT 1 FROM notifications WHERE id LIKE ?",
                            ("sla_first_"+lid+"_a%",)).fetchone())
            self.app.config["AUTOMATION_ENABLED"] = False
            self.assertEqual(self.client.post(endpoint,json={}).status_code,409)
