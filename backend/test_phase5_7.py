"""Phase 5.7 tests: automatic lead qualification, explainable routing, capacity, deactivation & access revocation."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from .app import SCHEMA_VERSION, create_app, initialize_database


class Phase57RoutingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db_path = str(Path(folder.name) / "phase57.db")
        self.app = create_app({
            "TESTING": True,
            "DATABASE": self.db_path,
        })
        self.client = self.app.test_client()
        self.login("admin@estateiq.com", "Admin@123")
        users = self.client.get("/api/users").get_json()
        self.agents = sorted([u for u in users if u["role"] == "agent" and u["active"]], key=lambda u: u["id"])
        self.assertGreaterEqual(len(self.agents), 2)
        self.a1, self.a2 = self.agents[0], self.agents[1]

    def login(self, email: str, password: str):
        res = self.client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(res.status_code, 200, res.get_data(as_text=True))

    def _intake(self, **overrides):
        payload = {
            "name": "Routing Test Lead",
            "phone": "03009998877",
            "email": "routing.test@example.com",
            "source": "Website",
            "propertyType": "House",
            "location": "DHA Phase 6",
            "budgetMin": 8_000_000,
            "budgetMax": 12_000_000,
            "purpose": "Buy",
            "timeline": "1-3 Months",
        }
        payload.update(overrides)
        return self.client.post("/api/routing/intake", json=payload)

    def _set_profile(self, agent_id, **kwargs):
        res = self.client.patch(f"/api/routing/profiles/{agent_id}", json=kwargs)
        self.assertEqual(res.status_code, 200, res.get_data(as_text=True))
        return res.get_json()

    def test_high_value_lead_assigned_to_senior_agent(self):
        # Set policy threshold to 20M; make only a2 senior.
        self.client.patch("/api/routing/policy", json={"highValueThreshold": 20_000_000})
        self._set_profile(self.a1["id"], isSenior=False, maxActiveLeads=200, languages=["English", "Urdu"], locations=["DHA Phase 6"])
        self._set_profile(self.a2["id"], isSenior=True, maxActiveLeads=200, languages=["English", "Urdu"], locations=["DHA Phase 6"])
        for other in self.agents[2:]:
            self._set_profile(other["id"], isAvailable=False)

        res = self._intake(phone="03001000001", email="hv@example.com", budgetMin=20_000_000, budgetMax=35_000_000)
        self.assertEqual(res.status_code, 201, res.get_data(as_text=True))
        body = res.get_json()
        self.assertEqual(body["lead"]["agentId"], self.a2["id"])
        self.assertEqual(body["decision"]["qualificationTier"], "Premium")
        self.assertIn("senior_premium", body["decision"]["explanation"])

    def test_urdu_speaking_customer_routed_to_matching_agent(self):
        self._set_profile(self.a1["id"], languages=["English"], maxActiveLeads=200)
        self._set_profile(self.a2["id"], languages=["Urdu", "English"], maxActiveLeads=200)
        for other in self.agents[2:]:
            self._set_profile(other["id"], isAvailable=False)

        res = self._intake(phone="03001000002", email="urdu@example.com", preferredLanguage="Urdu")
        self.assertEqual(res.status_code, 201)
        body = res.get_json()
        self.assertEqual(body["lead"]["agentId"], self.a2["id"])
        self.assertIn("language:urdu", body["decision"]["explanation"])

    def test_agent_at_capacity_skips_to_alternative(self):
        self._set_profile(self.a1["id"], maxActiveLeads=0, isAvailable=True)
        self._set_profile(self.a2["id"], maxActiveLeads=200, isAvailable=True)
        for other in self.agents[2:]:
            self._set_profile(other["id"], isAvailable=False)

        res = self._intake(phone="03001000003", email="cap@example.com")
        self.assertEqual(res.status_code, 201)
        body = res.get_json()
        self.assertEqual(body["lead"]["agentId"], self.a2["id"])
        a1_cand = next(c for c in body["decision"]["candidates"] if c["agentId"] == self.a1["id"])
        self.assertFalse(a1_cand["eligible"])
        self.assertTrue(any("at_capacity" in r for r in a1_cand["rejectReasons"]))

    def test_deactivated_agent_receives_no_new_assignments(self):
        for other in self.agents[2:]:
            self._set_profile(other["id"], isAvailable=False)
        self._set_profile(self.a1["id"], maxActiveLeads=200, isSenior=True)
        self._set_profile(self.a2["id"], maxActiveLeads=200, isSenior=False)

        # Deactivate a1 via team endpoint -> open leads reassigned/escalated and no new leads go to a1.
        deact = self.client.patch(f"/api/team/{self.a1['id']}", json={"active": False})
        self.assertEqual(deact.status_code, 200)

        res = self._intake(phone="03001000004", email="deact@example.com", budgetMin=25_000_000, budgetMax=30_000_000)
        self.assertEqual(res.status_code, 201)
        body = res.get_json()
        self.assertEqual(body["lead"]["agentId"], self.a2["id"])
        a1_cand = next(c for c in body["decision"]["candidates"] if c["agentId"] == self.a1["id"])
        self.assertIn("inactive", a1_cand["rejectReasons"])

    def test_no_suitable_agent_routes_to_admin_review_queue(self):
        for a in self.agents:
            self._set_profile(a["id"], isAvailable=False)

        res = self._intake(phone="03001000005", email="review@example.com")
        self.assertEqual(res.status_code, 202)
        body = res.get_json()
        self.assertEqual(body["status"], "ReviewQueue")
        queue = self.client.get("/api/routing/review-queue").get_json()
        self.assertTrue(any(q["leadId"] == body["lead"]["id"] and q["status"] == "Open" for q in queue))

        # Re-enable a2 and resolve the review item manually.
        self._set_profile(self.a2["id"], isAvailable=True, maxActiveLeads=200)
        item = next(q for q in queue if q["leadId"] == body["lead"]["id"])
        resolved = self.client.post(f"/api/routing/review-queue/{item['id']}/resolve", json={"agentId": self.a2["id"]})
        self.assertEqual(resolved.status_code, 200)
        self.assertEqual(self.client.get(f"/api/leads/{body['lead']['id']}").get_json()["agentId"], self.a2["id"])

    def test_duplicate_lead_handled_before_assignment(self):
        for other in self.agents[2:]:
            self._set_profile(other["id"], isAvailable=False)
        self._set_profile(self.a1["id"], maxActiveLeads=200)
        self._set_profile(self.a2["id"], maxActiveLeads=200)

        first = self._intake(phone="03001000006", email="dup@example.com")
        self.assertEqual(first.status_code, 201)
        dup = self._intake(phone="+92 300 1000006", email="other@example.com")
        self.assertEqual(dup.status_code, 409)
        self.assertEqual(dup.get_json()["status"], "DuplicateBlocked")
        self.assertEqual(dup.get_json()["duplicateLeadId"], first.get_json()["lead"]["id"])

    def test_reassignment_transfers_children_and_revokes_previous_agent_access(self):
        for other in self.agents[2:]:
            self._set_profile(other["id"], isAvailable=False)
        self._set_profile(self.a1["id"], maxActiveLeads=200, isSenior=False)
        self._set_profile(self.a2["id"], maxActiveLeads=200, isSenior=True)

        created = self._intake(phone="03001000007", email="xfer@example.com", budgetMin=5_000_000, budgetMax=8_000_000).get_json()
        lead_id = created["lead"]["id"]
        # Explicitly put on a1 first.
        self.client.patch(f"/api/leads/{lead_id}", json={"agentId": self.a1["id"]})
        # Create a task and a scheduled appointment under a1.
        task_res = self.client.post("/api/tasks", json={
            "leadId": lead_id, "title": "Follow-up call", "type": "Call", "dueAt": "2027-01-05T10:00:00Z",
        })
        self.assertEqual(task_res.status_code, 201, task_res.get_data(as_text=True))
        task_id = task_res.get_json()["id"]
        self.assertEqual(self.client.post(f"/api/leads/{lead_id}/appointments", json={
            "startsAt": "2027-01-06T10:00:00Z", "minutes": 60,
        }).status_code, 201)

        # Upgrade budget to high-value and reassign via routing engine to senior a2.
        self.client.patch(f"/api/leads/{lead_id}", json={"budgetMax": 30_000_000})
        reassigned = self.client.post(f"/api/routing/leads/{lead_id}/assign", json={})
        self.assertEqual(reassigned.status_code, 200)
        self.assertEqual(reassigned.get_json()["lead"]["agentId"], self.a2["id"])

        # Task ownership transferred to a2.
        tasks = self.client.get("/api/tasks", query_string={"leadId": lead_id}).get_json()
        self.assertEqual(next(t for t in tasks if t["id"] == task_id)["agentId"], self.a2["id"])

        # Previous agent (a1) loses access immediately (404/403)!
        self.login(self.a1["email"], "Agent@123")
        self.assertIn(self.client.get(f"/api/leads/{lead_id}").status_code, (403, 404))
        self.assertIn(self.client.get(f"/api/leads/{lead_id}/appointments").status_code, (403, 404))

    def test_active_conversation_blocks_conflicting_reassignment(self):
        for other in self.agents[2:]:
            self._set_profile(other["id"], isAvailable=False)
        self._set_profile(self.a1["id"], maxActiveLeads=200, isSenior=False)
        self._set_profile(self.a2["id"], maxActiveLeads=200, isSenior=True)

        created = self._intake(phone="03001000008", email="conv@example.com").get_json()
        lead_id = created["lead"]["id"]
        self.client.patch(f"/api/leads/{lead_id}", json={"agentId": self.a1["id"]})
        # Log a recent outbound/inbound communication so lead has an active conversation.
        self.client.post(f"/api/leads/{lead_id}/communications", json={
            "channel": "WhatsApp", "direction": "Outbound", "body": "Sent brochures",
        })
        # Routing attempt must NOT reassign away from active owner a1.
        res = self.client.post(f"/api/routing/leads/{lead_id}/assign", json={})
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.get_json()["status"], "ConversationProtected")
        self.assertEqual(self.client.get(f"/api/leads/{lead_id}").get_json()["agentId"], self.a1["id"])

    def test_agent_cannot_access_routing_admin_api_and_v15_to_v16_migration(self):
        self.login(self.a1["email"], "Agent@123")
        self.assertEqual(self.client.get("/api/routing/policy").status_code, 403)
        self.assertEqual(self.client.get("/api/routing/profiles").status_code, 403)
        self.assertEqual(self.client.get("/api/routing/review-queue").status_code, 403)

        with closing(sqlite3.connect(self.db_path)) as db:
            for tbl in ("routing_review_queue", "routing_decisions", "agent_routing_profiles", "routing_policies"):
                db.execute(f"DROP TABLE {tbl}")
            db.execute("DELETE FROM schema_migrations WHERE version >= 16")
            db.execute("INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES (15,'2026-12-01T00:00:00.000Z')")
            db.commit()
        initialize_database(self.app)
        with closing(sqlite3.connect(self.db_path)) as db:
            versions = [r[0] for r in db.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()]
            self.assertIn(SCHEMA_VERSION, versions)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM routing_policies").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
