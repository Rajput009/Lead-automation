"""Tests for owner-feedback improvements: duplicate-lead guard, quick-log,
password recovery, backups, CSV import and lost reasons."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from .app import client_ip_address, create_app


class ImprovementTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "improvements.sqlite3"
        os.environ["ESTATEIQ_DEMO_RESET"] = "1"
        self.app = create_app({"DATABASE": str(self.db_path), "TESTING": True, "DEMO_RESET_ENABLED": True})
        self.client = self.app.test_client()
        self.admin = self._auth("admin@estateiq.com", "Admin@123")
        self.agent = self._auth("ayesha@estateiq.com", "Agent@123")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _auth(self, email: str, password: str) -> dict[str, str]:
        resp = self.client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        self.client.delete_cookie("estateiq_session", path="/")
        return {"Authorization": "Bearer " + resp.get_json()["token"]}

    @staticmethod
    def payload(**overrides) -> dict:
        base = {
            "name": "Duplicate Candidate",
            "email": "dup.lead@example.com",
            "phone": "+92 300 1112223",
            "source": "Referral",
            "propertyType": "House",
            "propertyTitle": "Test House",
            "location": "Chakwal City",
            "budgetMin": 10_000_000,
            "budgetMax": 20_000_000,
            "purpose": "Buy",
            "timeline": "1-3 Months",
            "status": "New",
            "notes": "",
        }
        base.update(overrides)
        return base

    def test_duplicate_lead_guard_and_allow_duplicate(self) -> None:
        first = self.client.post("/api/leads", json=self.payload(), headers=self.admin)
        self.assertEqual(first.status_code, 201, first.get_data(as_text=True))

        dup = self.client.post("/api/leads", json=self.payload(name="Copy Cat"), headers=self.admin)
        self.assertEqual(dup.status_code, 409)
        self.assertIn("already exists", dup.get_json()["message"])

        forced = self.client.post(
            "/api/leads",
            json=self.payload(name="Copy Cat", allowDuplicate=True),
            headers=self.admin,
        )
        self.assertEqual(forced.status_code, 201, forced.get_data(as_text=True))

        # The same phone number in a different format still counts as a duplicate.
        other = self.client.post(
            "/api/leads",
            json=self.payload(email="other@example.com", phone="0300-111-2223"),
            headers=self.admin,
        )
        self.assertEqual(other.status_code, 409)

    def test_quick_log_records_contact_and_updates_lead(self) -> None:
        lead = self.client.post("/api/leads", json=self.payload(), headers=self.agent)
        self.assertEqual(lead.status_code, 201, lead.get_data(as_text=True))
        lead_id = lead.get_json()["id"]

        log = self.client.post(
            f"/api/leads/{lead_id}/quick-log",
            json={"channel": "Call", "result": "Interested", "notes": "Wants a site visit on Friday."},
            headers=self.agent,
        )
        self.assertEqual(log.status_code, 201, log.get_data(as_text=True))
        body = log.get_json()
        self.assertEqual(body["status"], "Completed")
        self.assertEqual(body["outcome"], "Interested")

        detail = self.client.get(f"/api/leads/{lead_id}", headers=self.agent).get_json()
        self.assertIsNotNone(detail["lastContactAt"])
        self.assertEqual(detail["followupsDone"], 1)
        self.assertEqual(detail["outcome"], "Interested")

        bad = self.client.post(
            f"/api/leads/{lead_id}/quick-log",
            json={"channel": "Call", "result": "Made up result"},
            headers=self.agent,
        )
        self.assertEqual(bad.status_code, 400)

    def test_reset_token_is_not_exposed_outside_explicit_demo_mode(self) -> None:
        self.app.config["DEMO_RESET_ENABLED"] = False
        response = self.client.post("/api/auth/forgot", json={"email": "admin@estateiq.com"})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertNotIn("devCode", response.get_json())

    def test_auth_rate_limit_counts_failures_and_uses_trusted_proxy_chain(self) -> None:
        self.app.config["LOGIN_RATE_LIMIT_ATTEMPTS"] = 2
        first = self.client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "bad"})
        second = self.client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "bad"})
        limited = self.client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "bad"})
        self.assertEqual(first.status_code, 401)
        self.assertEqual(second.status_code, 401)
        self.assertEqual(limited.status_code, 429)
        self.assertGreaterEqual(int(limited.headers["Retry-After"]), 1)

        self.app.config["TRUSTED_PROXY_COUNT"] = 0
        with self.app.test_request_context("/", headers={"X-Forwarded-For": "198.51.100.20"}, environ_base={"REMOTE_ADDR": "10.0.0.8"}):
            untrusted_header_ignored = client_ip_address()
        self.assertEqual(untrusted_header_ignored, "10.0.0.8")
        self.app.config["TRUSTED_PROXY_COUNT"] = 1
        with self.app.test_request_context("/", headers={"X-Forwarded-For": "198.51.100.20"}, environ_base={"REMOTE_ADDR": "10.0.0.8"}):
            trusted_forwarded_address = client_ip_address()
        self.assertEqual(trusted_forwarded_address, "198.51.100.20")

    def test_password_forgot_and_reset_flow(self) -> None:
        forgot = self.client.post("/api/auth/forgot", json={"email": "admin@estateiq.com"})
        self.assertEqual(forgot.status_code, 200, forgot.get_data(as_text=True))
        code = forgot.get_json()["devCode"]
        self.assertTrue(code)

        wrong = self.client.post(
            "/api/auth/reset",
            json={"email": "admin@estateiq.com", "code": "not-the-code", "newPassword": "NewPass12345"},
        )
        self.assertEqual(wrong.status_code, 400)

        ok = self.client.post(
            "/api/auth/reset",
            json={"email": "admin@estateiq.com", "code": code, "newPassword": "NewPass12345"},
        )
        self.assertEqual(ok.status_code, 200, ok.get_data(as_text=True))

        old = self.client.post("/api/auth/login", json={"email": "admin@estateiq.com", "password": "Admin@123"})
        self.assertEqual(old.status_code, 401)
        new = self.client.post("/api/auth/login", json={"email": "admin@estateiq.com", "password": "NewPass12345"})
        self.assertEqual(new.status_code, 200, new.get_data(as_text=True))

        reuse = self.client.post(
            "/api/auth/reset",
            json={"email": "admin@estateiq.com", "code": code, "newPassword": "AnotherPass123"},
        )
        self.assertEqual(reuse.status_code, 400)

    def test_backup_requires_admin(self) -> None:
        agent_backup = self.client.get("/api/backup", headers=self.agent)
        self.assertEqual(agent_backup.status_code, 403)
        admin_backup = self.client.get("/api/backup", headers=self.admin)
        self.assertEqual(admin_backup.status_code, 200)
        self.assertIn("estateiq-backup-", admin_backup.headers.get("Content-Disposition", ""))
        admin_backup.close()

    def test_csv_import_creates_and_skips_duplicates(self) -> None:
        rows = [
            self.payload(name="Import One", email="import.one@example.com", phone="+92 300 5550001"),
            self.payload(name="Import Dup", email="import.one@example.com", phone="+92 300 5550002"),
            self.payload(name="Import Two", email="import.two@example.com", phone="+92 300 5550003"),
        ]
        resp = self.client.post("/api/leads/import", json={"rows": rows}, headers=self.admin)
        self.assertEqual(resp.status_code, 201, resp.get_data(as_text=True))
        body = resp.get_json()
        self.assertEqual(body["imported"], 2)
        self.assertEqual(body["skippedCount"], 1)
        self.assertIn("Duplicate", body["skipped"][0]["reason"])

        big = self.client.post("/api/leads/import", json={"rows": [self.payload()] * 501}, headers=self.admin)
        self.assertEqual(big.status_code, 400)

    def test_lost_reason_saved_on_closed_lost(self) -> None:
        lead = self.client.post("/api/leads", json=self.payload(), headers=self.admin)
        self.assertEqual(lead.status_code, 201, lead.get_data(as_text=True))
        lead_id = lead.get_json()["id"]

        updated = self.client.patch(
            f"/api/leads/{lead_id}",
            json={"status": "Closed Lost", "lostReason": "Budget"},
            headers=self.admin,
        )
        self.assertEqual(updated.status_code, 200, updated.get_data(as_text=True))
        self.assertEqual(updated.get_json()["lostReason"], "Budget")

        reopened = self.client.patch(f"/api/leads/{lead_id}", json={"status": "New"}, headers=self.admin)
        self.assertEqual(reopened.status_code, 200, reopened.get_data(as_text=True))
        self.assertEqual(reopened.get_json()["lostReason"], "")

        bad = self.client.patch(
            f"/api/leads/{lead_id}",
            json={"lostReason": "Made-up reason"},
            headers=self.admin,
        )
        self.assertEqual(bad.status_code, 400)


if __name__ == "__main__":
    unittest.main()
