"""Phase 5.5 tests: visual AI-assisted workflow builder, validation, cycles, versions & loop caps."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from .app import SCHEMA_VERSION, create_app, initialize_database


class Phase55WorkflowTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db_path = str(Path(folder.name) / "phase55.db")
        self.app = create_app({
            "TESTING": True,
            "DATABASE": self.db_path,
            "AUTOMATION_ENABLED": True,
            "AUTO_MESSAGING_ENABLED": True,
            "CHANNEL_ADAPTERS": {},
        })
        self.client = self.app.test_client()
        self.login("admin@estateiq.com", "Admin@123")
        leads = self.client.get("/api/leads").get_json()
        self.lead = next(l for l in leads if not l["doNotContact"] and not l["status"].startswith("Closed"))
        self.lead_path = "/api/leads/" + self.lead["id"]
        res = self.client.patch(self.lead_path, json={
            "outcome": "Interested",
            "budgetMin": 10_000_000,
            "budgetMax": 25_000_000,
            "location": "DHA Phase 6",
            "propertyType": "House",
            "doNotContact": False,
        })
        self.assertEqual(res.status_code, 200, res.get_data(as_text=True))
        self.client.post(self.lead_path + "/consents", json={"channel": "WhatsApp", "status": "Granted"})

    def login(self, email: str, password: str):
        res = self.client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(res.status_code, 200, res.get_data(as_text=True))

    def make_wf(self, **overrides):
        payload = {
            "name": "High value lead",
            "triggerType": "manual",
            "condition": {
                "logic": "AND",
                "conditions": [
                    {"field": "outcome", "op": "==", "value": "Interested"},
                    {"field": "budgetMax", "op": ">", "value": 20_000_000},
                    {"field": "consent.WhatsApp", "op": "==", "value": "Granted"},
                ],
            },
            "actions": [
                {"action": "create_task", "taskType": "Call", "priority": "High", "dueHours": 24, "title": "VIP call"},
                {"action": "notify", "title": "VIP alert", "body": "Check this lead"},
            ],
            "isActive": True,
        }
        payload.update(overrides)
        return self.client.post("/api/workflows", json=payload)

    def test_invalid_rules_cannot_be_activated(self):
        # Unsupported trigger
        self.assertEqual(self.make_wf(name="BadTrig", triggerType="unknown").status_code, 400)
        # Empty actions
        self.assertEqual(self.make_wf(name="NoAct", actions=[]).status_code, 400)
        # Invalid condition field
        self.assertEqual(self.make_wf(name="BadField", condition={"field": "secret", "op": "==", "value": "x"}).status_code, 400)
        # Saving invalid workflow as INACTIVE draft is allowed for editing, but activating fails.
        draft = self.make_wf(name="BadDraft", isActive=False, actions=[]).get_json()
        self.assertFalse(draft["valid"])
        self.assertEqual(self.client.patch(f"/api/workflows/{draft['id']}", json={"isActive": True}).status_code, 400)

    def test_contradictory_conditions_identified_and_block_activation(self):
        contra = {
            "logic": "AND",
            "conditions": [
                {"field": "score", "op": ">", "value": 80},
                {"field": "score", "op": "<", "value": 50},
            ],
        }
        res = self.make_wf(name="ContraRange", condition=contra, isActive=True)
        self.assertEqual(res.status_code, 400)
        self.assertIn("Contradictory", res.get_json()["message"])

        eq_contra = {
            "logic": "AND",
            "conditions": [
                {"field": "status", "op": "==", "value": "New"},
                {"field": "status", "op": "==", "value": "Qualified"},
            ],
        }
        draft = self.make_wf(name="ContraEq", condition=eq_contra, isActive=False).get_json()
        self.assertFalse(draft["valid"])
        self.assertTrue(len(draft["contradictions"]) >= 1)

    def test_circular_workflows_prevented(self):
        a = self.make_wf(name="WF A", isActive=False).get_json()
        b = self.make_wf(name="WF B", isActive=False, actions=[{"action": "trigger_workflow", "workflowId": a["id"]}]).get_json()
        # Self-loop A -> A blocked
        self.assertEqual(
            self.client.patch(f"/api/workflows/{a['id']}", json={"actions": [{"action": "trigger_workflow", "workflowId": a["id"]}]}).status_code,
            400,
        )
        # 2-cycle A -> B -> A blocked
        r2 = self.client.patch(f"/api/workflows/{a['id']}", json={"actions": [{"action": "trigger_workflow", "workflowId": b["id"]}]})
        self.assertEqual(r2.status_code, 400)
        self.assertIn("Circular", r2.get_json()["message"])
        # 3-cycle C -> B -> A -> C blocked
        c = self.make_wf(name="WF C", isActive=False, actions=[{"action": "trigger_workflow", "workflowId": b["id"]}]).get_json()
        r3 = self.client.patch(f"/api/workflows/{a['id']}", json={"branches": [{"condition": {}, "workflowId": c["id"]}]})
        self.assertEqual(r3.status_code, 400)

    def test_dry_run_matches_actual_execution(self):
        wf = self.make_wf().get_json()
        preview = self.client.post(f"/api/workflows/{wf['id']}/dry-run", json={}).get_json()
        exec_res = self.client.post(f"/api/workflows/{wf['id']}/execute", json={}).get_json()
        self.assertEqual(preview["matched"], exec_res["executed"])
        self.assertEqual(preview["skipped"], exec_res["skipped"])
        runs = self.client.get(f"/api/workflows/{wf['id']}/runs").get_json()
        self.assertEqual(sum(1 for r in runs if r["status"] == "Executed"), preview["matched"])

    def test_editing_preserves_unrelated_settings_and_restores_versions(self):
        wf = self.make_wf(name="Versioned WF", description="Original desc", delayHours=4, maxExecutions=3).get_json()
        self.assertEqual(wf["version"], 1)
        # Partial edit touches only description.
        v2 = self.client.patch(f"/api/workflows/{wf['id']}", json={"description": "Updated desc"}).get_json()
        self.assertEqual(v2["version"], 2)
        self.assertEqual(v2["description"], "Updated desc")
        self.assertEqual(v2["delayHours"], 4)
        self.assertEqual(v2["maxExecutions"], 3)
        self.assertEqual(v2["condition"], wf["condition"])
        # Restore v1 creates v3 with original description.
        versions = self.client.get(f"/api/workflows/{wf['id']}/versions").get_json()
        self.assertEqual([v["version"] for v in versions], [2, 1])
        restored = self.client.post(f"/api/workflows/{wf['id']}/versions/1/restore").get_json()
        self.assertEqual(restored["version"], 3)
        self.assertEqual(restored["description"], "Original desc")

    def test_ai_generated_workflow_requires_admin_confirmation(self):
        prompt = (
            "When lead score exceeds 80 if customer is interested and budget exceeds 20 million "
            "and WhatsApp consent is granted then create high-priority task, recommend matching properties, "
            "prepare WhatsApp message and notify assigned agent"
        )
        draft = self.client.post("/api/workflows/ai-draft", json={"prompt": prompt}).get_json()
        self.assertTrue(draft["aiGenerated"])
        self.assertFalse(draft["aiConfirmed"])
        self.assertFalse(draft["isActive"])
        self.assertTrue(draft["valid"], draft)
        self.assertEqual(len(draft["actions"]), 4)

        # Cannot create active directly without confirmation.
        bad = self.client.post("/api/workflows", json={**draft, "isActive": True})
        self.assertEqual(bad.status_code, 400)
        self.assertIn("confirmation", bad.get_json()["message"].lower())

        # Save inactive, confirm, then activate.
        saved = self.client.post("/api/workflows", json=draft).get_json()
        self.assertEqual(self.client.patch(f"/api/workflows/{saved['id']}", json={"isActive": True}).status_code, 400)
        confirmed = self.client.post(f"/api/workflows/{saved['id']}/confirm-ai").get_json()
        self.assertTrue(confirmed["aiConfirmed"])
        active = self.client.patch(f"/api/workflows/{saved['id']}", json={"isActive": True}).get_json()
        self.assertTrue(active["isActive"])

    def test_execution_limits_prevent_infinite_loops(self):
        wf = self.make_wf(maxExecutions=2).get_json()
        for _ in range(2):
            res = self.client.post(f"/api/workflows/{wf['id']}/execute", json={"leadId": self.lead["id"]}).get_json()
            self.assertEqual(res["executed"], 1)
        # Third execution must be blocked by maxExecutions=2.
        res3 = self.client.post(f"/api/workflows/{wf['id']}/execute", json={"leadId": self.lead["id"]}).get_json()
        self.assertEqual(res3["blocked"], 1)
        runs = self.client.get(f"/api/workflows/{wf['id']}/runs").get_json()
        self.assertIn("Blocked", [r["status"] for r in runs])

    def test_duplicate_and_unauthorized_agent(self):
        wf = self.make_wf(name="Orig WF").get_json()
        dup = self.client.post(f"/api/workflows/{wf['id']}/duplicate").get_json()
        self.assertFalse(dup["isActive"])
        self.assertEqual(dup["version"], 1)
        self.assertIn("(copy)", dup["name"])

        agent = next(u for u in self.client.get("/api/users").get_json() if u["role"] == "agent")
        self.login(agent["email"], "Agent@123")
        for method, url, payload in (
            ("GET", "/api/workflows", None),
            ("POST", "/api/workflows", {"name": "Hack", "triggerType": "manual", "actions": [{"action": "notify"}]}),
            ("PATCH", f"/api/workflows/{wf['id']}", {"isActive": False}),
            ("DELETE", f"/api/workflows/{wf['id']}", None),
            ("POST", "/api/workflows/ai-draft", {"prompt": "Notify agent"}),
        ):
            fn = getattr(self.client, method.lower())
            res = fn(url, json=payload) if payload is not None else fn(url)
            self.assertEqual(res.status_code, 403, f"{method} {url}")

    def test_event_hook_and_disabled_branch_safety(self):
        # Child starts disabled; parent branch/trigger must not execute it while inactive.
        child = self.make_wf(name="Child WF", isActive=False, condition={}, actions=[{"action": "notify", "title": "Child fired"}]).get_json()
        parent = self.make_wf(
            name="Event Parent",
            triggerType="lead_created",
            condition={"logic": "OR", "conditions": [
                {"logic": "AND", "conditions": [{"field": "propertyType", "op": "==", "value": "House"}, {"field": "budgetMax", "op": ">=", "value": 20_000_000}]},
                {"field": "priority", "op": "==", "value": "Urgent"},
            ]},
            actions=[{"action": "trigger_workflow", "workflowId": child["id"]}],
            isActive=True,
        ).get_json()
        created = self.client.post("/api/leads", json={
            "name": "Workflow Hook Lead",
            "phone": "03001112233",
            "source": "Website",
            "propertyType": "House",
            "location": "DHA Phase 6",
            "budgetMin": 15_000_000,
            "budgetMax": 25_000_000,
            "timeline": "Immediate",
            "purpose": "Buy",
        })
        self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
        lead_id = created.get_json()["id"]
        parent_runs = self.client.get(f"/api/workflows/{parent['id']}/runs").get_json()
        self.assertTrue(any(r["leadId"] == lead_id and r["status"] == "Executed" for r in parent_runs))
        # Child was inactive, so it must have zero runs.
        self.assertEqual(self.client.get(f"/api/workflows/{child['id']}/runs").get_json(), [])

        # Enable child and execute parent manually: child now executes at depth 1.
        self.assertEqual(self.client.patch(f"/api/workflows/{child['id']}", json={"isActive": True}).status_code, 200)
        res = self.client.post(f"/api/workflows/{parent['id']}/execute", json={"leadId": lead_id}).get_json()
        self.assertEqual(res["executed"], 1)
        child_runs = self.client.get(f"/api/workflows/{child['id']}/runs").get_json()
        self.assertEqual(len(child_runs), 1)
        self.assertEqual(child_runs[0]["status"], "Executed")
        self.assertEqual(child_runs[0]["depth"], 1)

    def test_upgrade_v13_to_v14_adds_workflow_tables(self):
        with closing(sqlite3.connect(self.db_path)) as db:
            for tbl in ("workflow_runs", "workflow_versions", "workflows"):
                db.execute(f"DROP TABLE {tbl}")
            db.execute("DELETE FROM schema_migrations WHERE version >= 14")
            db.execute("INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES (13,'2026-12-01T00:00:00.000Z')")
            db.commit()
        initialize_database(self.app)
        with closing(sqlite3.connect(self.db_path)) as db:
            versions = [r[0] for r in db.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()]
            self.assertIn(SCHEMA_VERSION, versions)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM workflows").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
