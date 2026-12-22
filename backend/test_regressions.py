"""Regression tests for confirmed reported bugs; all data is synthetic."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from .app import create_app, iso_datetime, scrub_log_path
from .matching import score_property


class ReportedBugRegressionTests(unittest.TestCase):
    def make_app(self, **config):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        db_path = Path(self.temp_dir.name) / "regressions.sqlite3"
        os.environ["ESTATEIQ_DEMO_RESET"] = "0"
        app = create_app(
            {
                "DATABASE": str(db_path),
                "TESTING": True,
                "DEMO_RESET_ENABLED": False,
                "PASSWORD_ITERATIONS": 10_000,
                "FORGOT_RATE_LIMIT_ATTEMPTS": 100,
                "RESET_RATE_LIMIT_ATTEMPTS": 100,
                "LOGIN_RATE_LIMIT_ATTEMPTS": 100,
                **config,
            }
        )
        return app

    def auth(self, client, email="admin@estateiq.com", password="Admin@123") -> dict[str, str]:
        response = client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        token = response.get_json()["token"]
        client.delete_cookie("estateiq_session", path="/")
        return {"Authorization": f"Bearer {token}"}

    def test_password_reset_code_is_not_disclosed_or_redeemable_by_default(self) -> None:
        app = self.make_app()
        client = app.test_client()
        with patch("backend.auth_routes.secrets.token_urlsafe", return_value="known-synthetic-reset-code"):
            issued = client.post("/api/auth/forgot", json={"email": "admin@estateiq.com"})
        self.assertEqual(issued.status_code, 200)
        self.assertNotIn("devCode", issued.get_json())
        self.assertNotIn("known-synthetic-reset-code", issued.get_data(as_text=True))

        rejected = client.post(
            "/api/auth/reset",
            json={"email": "admin@estateiq.com", "code": "not-the-reset-code", "newPassword": "ChangedPassword123"},
        )
        self.assertEqual(rejected.status_code, 400)
        original = client.post("/api/auth/login", json={"email": "admin@estateiq.com", "password": "Admin@123"})
        self.assertEqual(original.status_code, 200, original.get_data(as_text=True))

    def test_password_reset_code_can_be_returned_only_in_explicit_demo_mode(self) -> None:
        app = self.make_app(DEMO_RESET_ENABLED=True)
        client = app.test_client()
        issued = client.post("/api/auth/forgot", json={"email": "admin@estateiq.com"})
        code = issued.get_json()["devCode"]
        self.assertTrue(code)
        reset = client.post(
            "/api/auth/reset",
            json={"email": "admin@estateiq.com", "code": code, "newPassword": "ChangedPassword123"},
        )
        self.assertEqual(reset.status_code, 200, reset.get_data(as_text=True))
        login = client.post("/api/auth/login", json={"email": "admin@estateiq.com", "password": "ChangedPassword123"})
        self.assertEqual(login.status_code, 200, login.get_data(as_text=True))

    def test_reset_password_is_rate_limited(self) -> None:
        app = self.make_app(RESET_RATE_LIMIT_ATTEMPTS=2)
        client = app.test_client()
        payload = {"email": "admin@estateiq.com", "code": "wrong", "newPassword": "ChangedPassword123"}
        self.assertEqual(client.post("/api/auth/reset", json=payload).status_code, 400)
        self.assertEqual(client.post("/api/auth/reset", json=payload).status_code, 400)
        limited = client.post("/api/auth/reset", json=payload)
        self.assertEqual(limited.status_code, 429, limited.get_data(as_text=True))
        self.assertIn("Retry-After", limited.headers)

    def test_successful_logins_do_not_consume_failed_attempt_limit(self) -> None:
        app = self.make_app(LOGIN_RATE_LIMIT_ATTEMPTS=5)
        client = app.test_client()
        for _ in range(6):
            response = client.post("/api/auth/login", json={"email": "admin@estateiq.com", "password": "Admin@123"})
            self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
            client.delete_cookie("estateiq_session", path="/")

    def test_failed_attempts_are_counted_per_client_when_proxy_is_trusted(self) -> None:
        app = self.make_app(LOGIN_RATE_LIMIT_ATTEMPTS=5, TRUSTED_PROXY_COUNT=1)
        client = app.test_client()
        for _ in range(5):
            rejected = client.post(
                "/api/auth/login",
                json={"email": "admin@estateiq.com", "password": "wrong"},
                headers={"X-Forwarded-For": "203.0.113.10"},
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )
            self.assertEqual(rejected.status_code, 401)
        blocked = client.post(
            "/api/auth/login",
            json={"email": "admin@estateiq.com", "password": "Admin@123"},
            headers={"X-Forwarded-For": "203.0.113.10"},
            environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
        )
        self.assertEqual(blocked.status_code, 429, blocked.get_data(as_text=True))

        other_client = client.post(
            "/api/auth/login",
            json={"email": "admin@estateiq.com", "password": "Admin@123"},
            headers={"X-Forwarded-For": "203.0.113.11"},
            environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
        )
        self.assertEqual(other_client.status_code, 200, other_client.get_data(as_text=True))

    def test_query_credentials_are_redacted_from_request_log_paths(self) -> None:
        original = "/api/leads?eq_token=full-secret&q=Ahmed&code=reset-secret&password=nope"
        scrubbed = scrub_log_path(original)
        self.assertNotIn("full-secret", scrubbed)
        self.assertNotIn("reset-secret", scrubbed)
        self.assertNotIn("nope", scrubbed)
        self.assertIn("q=Ahmed", scrubbed)
        self.assertIn("eq_token=[REDACTED]", scrubbed)

    def test_current_user_endpoint_returns_safe_current_role(self) -> None:
        app = self.make_app()
        client = app.test_client()
        headers = self.auth(client)
        response = client.get("/api/auth/me", headers=headers)
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(body["role"], "admin")
        self.assertNotIn("password_hash", body)
        self.assertNotIn("password", body)

    def lead_payload(self, name="Matching Customer", email="matching@example.com", phone="+92 300 1234567") -> dict:
        return {
            "name": name,
            "email": email,
            "phone": phone,
            "source": "Referral",
            "propertyType": "Flat",
            "propertyTitle": "Synthetic flat",
            "location": "Chakwal City",
            "budgetMin": 1_000_000,
            "budgetMax": 20_000_000,
            "purpose": "Buy",
            "timeline": "Immediate",
            "status": "New",
            "notes": "Synthetic regression",
            "allowDuplicate": True,
        }

    def test_lost_reason_is_blank_unless_closed_lost(self) -> None:
        app = self.make_app()
        client = app.test_client()
        headers = self.auth(client)
        incidental = client.post(
            "/api/leads", json={**self.lead_payload(), "lostReason": "Budget"}, headers=headers
        ).get_json()
        self.assertEqual(incidental["lostReason"], "")

        lost = client.post(
            "/api/leads",
            json={**self.lead_payload(name="Lost customer", email="lost@example.com"), "status": "Closed Lost", "lostReason": "Budget"},
            headers=headers,
        ).get_json()
        self.assertEqual(lost["lostReason"], "Budget")

    def test_closed_won_lead_cannot_be_deleted_or_unsell_property(self) -> None:
        app = self.make_app()
        client = app.test_client()
        admin = self.auth(client)
        property_response = client.post(
            "/api/properties",
            json={
                "propertyTitle": "Won flat",
                "location": "Chakwal City",
                "propertyType": "Flat",
                "purpose": "Buy",
                "price": 10_000_000,
                "size": 1000,
                "sizeUnit": "sqft",
                "bedrooms": 3,
                "features": [],
                "status": "Available",
            },
            headers=admin,
        )
        self.assertEqual(property_response.status_code, 201, property_response.get_data(as_text=True))
        prop = property_response.get_json()
        lead = client.post("/api/leads", json=self.lead_payload(), headers=admin).get_json()
        created = client.post(
            "/api/deals", json={"leadId": lead["id"], "propertyId": prop["id"], "agreedPrice": 10_000_000}, headers=admin
        )
        self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
        deal = created.get_json()
        updated = client.patch(f"/api/deals/{deal['id']}", json={"stage": "Closed Won"}, headers=admin)
        self.assertEqual(updated.status_code, 200, updated.get_data(as_text=True))
        self.assertEqual(client.get(f"/api/properties/{prop['id']}", headers=admin).get_json()["status"], "Sold")

        deleted = client.delete(f"/api/leads/{lead['id']}", headers=admin)
        self.assertEqual(deleted.status_code, 409, deleted.get_data(as_text=True))
        self.assertEqual(client.get(f"/api/properties/{prop['id']}", headers=admin).get_json()["status"], "Sold")
        self.assertTrue(any(item["id"] == lead["id"] for item in client.get("/api/leads", headers=admin).get_json()))

    def test_reschedule_can_change_lead_and_keeps_destination_owner(self) -> None:
        app = self.make_app()
        client = app.test_client()
        admin = self.auth(client)
        first = client.post("/api/leads", json=self.lead_payload(name="First", email="first@example.com"), headers=admin).get_json()
        second = client.post(
            "/api/leads", json=self.lead_payload(name="Second", email="second@example.com", phone="+92 300 1234568"), headers=admin
        ).get_json()
        created = client.post(
            "/api/followups", json={"leadId": first["id"], "type": "Call", "dueAt": "2027-01-01T10:00:00Z"}, headers=admin
        ).get_json()
        changed = client.patch(
            f"/api/followups/{created['id']}",
            json={"leadId": second["id"], "type": "Meeting", "dueAt": "2027-01-02T10:00:00Z", "notes": "Moved"},
            headers=admin,
        )
        self.assertEqual(changed.status_code, 200, changed.get_data(as_text=True))
        body = changed.get_json()
        self.assertEqual(body["leadId"], second["id"])
        self.assertEqual(body["agentId"], second["agentId"])


    def test_matching_summary_batches_counts_and_preserves_agent_scope(self) -> None:
        app = self.make_app()
        client = app.test_client()
        admin = self.auth(client)
        initial = sum(client.get("/api/matching-summary", headers=admin).get_json().values())

        prop_response = client.post(
            "/api/properties",
            json={
                "propertyTitle": "Summary Flat",
                "location": "Chakwal City",
                "propertyType": "Flat",
                "purpose": "Buy",
                "price": 1_000_000,
                "size": 1000,
                "bedrooms": 2,
                "features": [],
                "status": "Available",
            },
            headers=admin,
        )
        self.assertEqual(prop_response.status_code, 201, prop_response.get_data(as_text=True))
        lead = client.post(
            "/api/leads",
            json={**self.lead_payload(name="Summary Lead", email="summary@example.com"), "propertyType": "Flat", "location": "Chakwal City", "agentId": "u_ayesha"},
            headers=admin,
        ).get_json()
        self.assertTrue(lead)
        summary = client.get("/api/matching-summary", headers=admin).get_json()
        self.assertEqual(sum(summary.values()), min(50, initial + 1))

        agent = self.auth(client, email="ayesha@estateiq.com", password="Agent@123")
        own_summary = client.get("/api/matching-summary", headers=agent).get_json()
        self.assertGreaterEqual(sum(own_summary.values()), 1)

    def test_bootstrap_returns_shell_counts_in_one_scoped_request(self) -> None:
        app = self.make_app()
        admin_client = app.test_client()
        admin = self.auth(admin_client)
        agent_client = app.test_client()
        agent = self.auth(agent_client, email="ayesha@estateiq.com", password="Agent@123")

        admin_before = admin_client.get("/api/bootstrap", headers=admin).get_json()
        agent_before = agent_client.get("/api/bootstrap", headers=agent).get_json()
        self.assertEqual(admin_before["user"]["id"], "u_admin")
        self.assertNotIn("password_hash", admin_before["user"])
        self.assertGreaterEqual(admin_before["unreadCount"], 0)

        lead_response = admin_client.post(
            "/api/leads",
            json={
                **self.lead_payload(name="Bootstrap Lead", email="bootstrap@example.com"),
                "agentId": "u_ayesha",
            },
            headers=admin,
        )
        self.assertEqual(lead_response.status_code, 201, lead_response.get_data(as_text=True))
        lead = lead_response.get_json()
        for due_at in (iso_datetime(), "2020-01-01T10:00:00Z"):
            created = admin_client.post(
                "/api/followups",
                json={"leadId": lead["id"], "type": "Call", "dueAt": due_at},
                headers=admin,
            )
            self.assertEqual(created.status_code, 201, created.get_data(as_text=True))

        admin_after = admin_client.get("/api/bootstrap", headers=admin).get_json()
        agent_after = agent_client.get("/api/bootstrap", headers=agent).get_json()
        self.assertEqual(admin_after["followupCounts"]["today"], admin_before["followupCounts"]["today"] + 1)
        self.assertEqual(admin_after["followupCounts"]["overdue"], admin_before["followupCounts"]["overdue"] + 1)
        self.assertEqual(agent_after["followupCounts"]["today"], agent_before["followupCounts"]["today"] + 1)
        self.assertEqual(agent_after["followupCounts"]["overdue"], agent_before["followupCounts"]["overdue"] + 1)

    def test_demo_reset_reseeds_campaigns_without_integrity_conflict(self) -> None:
        # Phase 1 seeds campaigns with fixed ids; the reset must clear that
        # table too (it neither cascades from leads nor is deleted otherwise).
        app = self.make_app(DEMO_RESET_ENABLED=True)
        client = app.test_client()
        headers = self.auth(client)
        reset = client.post("/api/demo/reset", headers=headers, json={})
        self.assertEqual(reset.status_code, 200, reset.get_data(as_text=True))
        leads = client.get("/api/leads", headers=headers).get_json()
        self.assertEqual(len(leads), 60, "reset must restore the seeded lead set")
        campaigns = client.get("/api/campaigns", headers=headers).get_json()
        campaign_count = len(campaigns) if isinstance(campaigns, list) else len(campaigns["items"])
        self.assertGreaterEqual(campaign_count, 1, "seeded campaign must exist after reset")
        # Users survive the reset (seed_users=False), so auth still works.
        self.auth(client)


class MatchingRoundingRegressionTests(unittest.TestCase):
    def test_half_scores_round_half_up_like_mock_mode(self) -> None:
        lead = {"location": "Lahore", "propertyType": "Flat", "budgetMin": 1, "budgetMax": 2}
        prop = {"id": "p1", "location": "Lahore", "propertyType": "Flat", "price": 3, "status": "Available"}
        self.assertEqual(score_property(lead, prop)["matchScore"], 63)  # raw score 62.5
