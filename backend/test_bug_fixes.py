"""Regressions for defects found during a post-hardening audit.

Every record created here is synthetic test data.
"""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from .app import create_app


class BugFixTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.app = create_app(
            {
                "DATABASE": str(Path(self.temp_dir.name) / "fixes.sqlite3"),
                "TESTING": True,
                "PASSWORD_ITERATIONS": 10_000,
                "LOGIN_RATE_LIMIT_ATTEMPTS": 100,
                "REGISTER_RATE_LIMIT_ATTEMPTS": 100,
            }
        )
        self.client = self.app.test_client()
        self.admin = self._auth("admin@estateiq.com", "Admin@123")
        self.ayesha = self._auth("ayesha@estateiq.com", "Agent@123")
        self.hamza = self._auth("hamza@estateiq.com", "Agent@123")

    def _auth(self, email: str, password: str) -> dict[str, str]:
        response = self.client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        token = response.get_json()["token"]
        self.client.delete_cookie("estateiq_session", path="/")
        return {"Authorization": f"Bearer {token}"}

    def _lead_payload(self, **overrides) -> dict:
        payload = {
            "name": "Fix Test Lead",
            "phone": "+92 300 0000000",
            "email": "fix.test@example.com",
            "source": "Referral",
            "propertyType": "House",
            "location": "Lahore",
            "budgetMin": 1_000_000,
            "budgetMax": 10_000_000,
            "purpose": "Buy",
            "timeline": "Immediate",
        }
        payload.update(overrides)
        return payload

    # --- 1. cross-agent duplicate disclosure -------------------------------------------------
    def test_agent_cannot_learn_another_agents_lead_through_duplicate_errors(self) -> None:
        hamza_lead = self.client.post("/api/leads", json=self._lead_payload(), headers=self.hamza).get_json()
        attempt = self.client.post(
            "/api/leads",
            json=self._lead_payload(name="Ayesha Prospect", email="other@example.com", phone=hamza_lead["phone"]),
            headers=self.ayesha,
        )
        # Ayesha must not be able to see (or fetch) Hamza's lead at all.
        self.assertEqual(self.client.get(f"/api/leads/{hamza_lead['id']}", headers=self.ayesha).status_code, 404)
        # With owner-scoped duplicate detection the record is invisible to her, so
        # creation succeeds — and no name or date of Hamza's lead is ever disclosed.
        self.assertEqual(attempt.status_code, 201, attempt.get_data(as_text=True))
        self.assertNotIn("Fix Test Lead", attempt.get_data(as_text=True))

        # A genuine duplicate within her own book is still blocked, without leaking others' data.
        own = self.client.post("/api/leads", json=self._lead_payload(phone="+92 300 1111111"), headers=self.ayesha).get_json()
        duplicate = self.client.post(
            "/api/leads", json=self._lead_payload(name="Other", phone="+92 300 1111111"), headers=self.ayesha
        )
        self.assertEqual(duplicate.status_code, 409)
        self.assertIn("A lead you own", duplicate.get_json()["message"])
        self.assertNotIn(own["name"], duplicate.get_json()["message"])

    def test_admin_still_gets_duplicate_detail(self) -> None:
        created = self.client.post("/api/leads", json=self._lead_payload(), headers=self.admin).get_json()
        duplicate = self.client.post(
            "/api/leads", json=self._lead_payload(name="Dup", phone=created["phone"]), headers=self.admin
        )
        self.assertEqual(duplicate.status_code, 409)
        self.assertIn(created["name"], duplicate.get_json()["message"])

    # --- 2. a completed sale cannot be reopened ----------------------------------------------
    def test_closed_won_deal_cannot_be_reopened_or_unsell_the_property(self) -> None:
        prop = self.client.post(
            "/api/properties",
            json={"propertyTitle": "Won House", "location": "Lahore", "propertyType": "House", "price": 9_000_000},
            headers=self.admin,
        ).get_json()
        lead = self.client.post("/api/leads", json=self._lead_payload(email="buyer@example.com"), headers=self.admin).get_json()
        deal = self.client.post(
            "/api/deals", json={"leadId": lead["id"], "propertyId": prop["id"], "agreedPrice": 9_000_000}, headers=self.admin
        ).get_json()
        self.assertEqual(self.client.patch(f"/api/deals/{deal['id']}", json={"stage": "Closed Won"}, headers=self.admin).status_code, 200)
        self.assertEqual(self.client.get(f"/api/properties/{prop['id']}", headers=self.admin).get_json()["status"], "Sold")

        reopened = self.client.patch(f"/api/deals/{deal['id']}", json={"stage": "Booking"}, headers=self.admin)
        self.assertEqual(reopened.status_code, 409, reopened.get_data(as_text=True))
        self.assertEqual(self.client.get(f"/api/properties/{prop['id']}", headers=self.admin).get_json()["status"], "Sold")

        # The lead's status cannot be used as a side door either.
        via_lead = self.client.patch(f"/api/leads/{lead['id']}", json={"status": "Booking"}, headers=self.admin)
        self.assertEqual(via_lead.status_code, 409, via_lead.get_data(as_text=True))
        self.assertEqual(self.client.get(f"/api/properties/{prop['id']}", headers=self.admin).get_json()["status"], "Sold")

        # Marking the sale lost is equally destructive: it would release a unit
        # that has already been sold, so every non-Won transition must fail.
        lost = self.client.patch(f"/api/deals/{deal['id']}", json={"stage": "Closed Lost"}, headers=self.admin)
        self.assertEqual(lost.status_code, 409, lost.get_data(as_text=True))
        via_lead_lost = self.client.patch(f"/api/leads/{lead['id']}", json={"status": "Closed Lost"}, headers=self.admin)
        self.assertEqual(via_lead_lost.status_code, 409, via_lead_lost.get_data(as_text=True))
        self.assertEqual(self.client.get(f"/api/properties/{prop['id']}", headers=self.admin).get_json()["status"], "Sold")
        self.assertEqual(self.client.get(f"/api/leads/{lead['id']}", headers=self.admin).get_json()["status"], "Closed Won")

    # --- 3. open self-registration -----------------------------------------------------------
    def test_self_registration_is_disabled_by_default(self) -> None:
        outsider = self.app.test_client()
        response = outsider.post(
            "/api/auth/register",
            json={"name": "Outside Person", "email": "outsider@example.com", "password": "Quartz-Meadow-42"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()["code"], "registration_disabled")
        conn = sqlite3.connect(self.app.config["DATABASE"])
        try:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM users WHERE email='outsider@example.com'").fetchone()[0], 0
            )
        finally:
            conn.close()

    def test_production_refuses_open_self_registration(self) -> None:
        with self.assertRaises(RuntimeError) as ctx:
            create_app(
                {
                    "DATABASE": str(Path(self.temp_dir.name) / "prod.sqlite3"),
                    "ENV": "production",
                    "SEED_DEMO_DATA": False,
                    "SESSION_COOKIE_SECURE": True,
                    "AUTH_RATE_LIMIT_HASH_SECRET": "a-real-unique-secret",
                    "ALLOW_SELF_REGISTRATION": True,
                }
            )
        self.assertIn("ESTATEIQ_ALLOW_SELF_REGISTRATION", str(ctx.exception))

    # --- 4. inquiry distribution ------------------------------------------------------------
    def test_public_inquiries_are_spread_across_active_agents(self) -> None:
        assigned = []
        for index in range(4):
            created = self.client.post(
                "/api/inquiries",
                json={
                    "name": f"Buyer {index}",
                    "email": f"buyer{index}@example.com",
                    "location": "Lahore",
                    "budgetMax": 5_000_000,
                    "consent": True,
                },
            )
            self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
            lead = self.client.get(f"/api/leads/{created.get_json()['id']}", headers=self.admin).get_json()
            assigned.append(lead["agentId"])
        # Distribution is least-loaded-first, so with four agents of varying
        # starting workload the inquiries must not pile onto one of them.
        self.assertGreaterEqual(len(set(assigned)), 3, f"inquiries stacked on agents: {assigned}")
        self.assertLessEqual(max(assigned.count(agent) for agent in set(assigned)), 2, assigned)
        self.assertGreater(len(set(assigned)), 1, assigned)

    # --- 5. agent directory least privilege --------------------------------------------------
    def test_agent_directory_hides_contact_details_but_keeps_assignment_data(self) -> None:
        for directory in (self.client.get("/api/users", headers=self.ayesha).get_json(),
                          self.client.get("/api/users?page=1&pageSize=50", headers=self.ayesha).get_json()["items"]):
            self.assertTrue(directory)
            for user in directory:
                self.assertEqual(set(user), {"id", "name", "role", "title", "active"})
        admin_directory = self.client.get("/api/users", headers=self.admin).get_json()
        self.assertIn("email", admin_directory[0])
        # The assignment pickers still see every active teammate.
        self.assertGreaterEqual(len(self.client.get("/api/users", headers=self.ayesha).get_json()), 5)

    # --- 6. GET requests are read-only -------------------------------------------------------
    def test_matching_endpoints_do_not_write_on_get(self) -> None:
        lead = self.client.post("/api/leads", json=self._lead_payload(), headers=self.admin).get_json()
        self.client.post(
            "/api/properties",
            json={"propertyTitle": "Match House", "location": "Lahore", "propertyType": "House", "price": 8_000_000},
            headers=self.admin,
        )
        conn = sqlite3.connect(self.app.config["DATABASE"])
        try:
            before = conn.execute("SELECT COUNT(*) FROM property_matches").fetchone()[0]
        finally:
            conn.close()

        first = self.client.get(f"/api/leads/{lead['id']}/matches", headers=self.admin)
        self.assertEqual(first.status_code, 200)
        self.assertTrue(first.get_json()["matches"], "a GET should still return matches")

        conn = sqlite3.connect(self.app.config["DATABASE"])
        try:
            after = conn.execute("SELECT COUNT(*) FROM property_matches").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(after, before, "GET /matches must not persist anything")

        refreshed = self.client.post(f"/api/leads/{lead['id']}/matches/refresh", headers=self.admin)
        self.assertEqual(refreshed.status_code, 200)
        conn = sqlite3.connect(self.app.config["DATABASE"])
        try:
            self.assertGreater(conn.execute("SELECT COUNT(*) FROM property_matches").fetchone()[0], before)
        finally:
            conn.close()

        # A later GET returns the persisted snapshot in the same response shape
        # as a live computation (the UI keys its status pill off these fields).
        stored = self.client.get(f"/api/leads/{lead['id']}/matches", headers=self.admin)
        self.assertEqual(stored.status_code, 200)
        body = stored.get_json()
        self.assertEqual(body["status"], "exact_match", body)
        self.assertEqual(len(body["items"]), len(body["matches"]))
        self.assertEqual(body["alternatives"], [])
        self.assertTrue(body["message"])
        self.assertIn("generatedAt", body)

    # --- 7. strict request fields and prediction inputs -------------------------------------
    def test_unknown_lead_fields_are_rejected_instead_of_silently_dropped(self) -> None:
        payload = self._lead_payload(budgetMinimum=5)  # typo for budgetMin
        response = self.client.post("/api/leads", json=payload, headers=self.admin)
        self.assertEqual(response.status_code, 400)
        self.assertIn("budgetMinimum", response.get_json()["message"])

        lead = self.client.post("/api/leads", json=self._lead_payload(), headers=self.admin).get_json()
        patched = self.client.patch(f"/api/leads/{lead['id']}", json={"budgetMinimum": 5}, headers=self.admin)
        self.assertEqual(patched.status_code, 400)

    def test_import_skips_rows_with_unknown_fields(self) -> None:
        rows = [
            self._lead_payload(name="Good Import", email="good-import@example.com", phone="+92 300 7000001"),
            self._lead_payload(
                name="Bad Import", email="bad-import@example.com", phone="+92 300 7000002", budgetMinimum=5
            ),
        ]
        response = self.client.post("/api/leads/import", json={"rows": rows}, headers=self.admin)
        self.assertEqual(response.status_code, 201, response.get_data(as_text=True))
        body = response.get_json()
        self.assertEqual(body["imported"], 1)
        self.assertEqual(body["skippedCount"], 1)
        self.assertEqual(body["skipped"][0]["index"], 1)
        self.assertIn("budgetMinimum", body["skipped"][0]["reason"])

    def test_prediction_rejects_non_text_categories_but_allows_unseen_ones(self) -> None:
        # Non-string values used to be stringified into a meaningless category and
        # scored as 0% "Cold"; they are now rejected as invalid requests.
        for payload in ({"source": ["Referral"]}, {"propertyType": 12345}, {"purpose": {"a": 1}}):
            response = self.client.post("/api/ml/predict", json=payload, headers=self.ayesha)
            self.assertEqual(response.status_code, 400, payload)
            self.assertEqual(response.get_json()["code"], "invalid_request")

        # Unseen *string* categories remain a supported what-if preview.
        unseen = self.client.post(
            "/api/ml/predict", json={"source": "TikTok", "propertyType": "Penthouse"}, headers=self.ayesha
        )
        self.assertEqual(unseen.status_code, 200, unseen.get_data(as_text=True))
        valid = self.client.post(
            "/api/ml/predict", json={"source": "Referral", "propertyType": "House"}, headers=self.ayesha
        )
        self.assertEqual(valid.status_code, 200)


if __name__ == "__main__":
    unittest.main()
