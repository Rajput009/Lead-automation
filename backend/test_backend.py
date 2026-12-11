"""Integration tests for the EstateIQ Flask + SQLite API and ML scoring."""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from .app import create_app


class EstateIQBackendTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_estateiq.sqlite3"
        os.environ["ESTATEIQ_DEMO_RESET"] = "1"
        self.app = create_app({"DATABASE": str(self.db_path), "TESTING": True, "DEMO_RESET_ENABLED": True})
        self.client = self.app.test_client()
        self.admin = self._auth_headers("admin@estateiq.com", "Admin@123")
        self.agent = self._auth_headers("ayesha@estateiq.com", "Agent@123")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _auth_headers(self, email: str, password: str, remember: bool = True) -> dict[str, str]:
        resp = self.client.post(
            "/api/auth/login",
            json={"email": email, "password": password, "rememberMe": remember},
        )
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        token = resp.get_json()["token"]
        # Keep the cookie jar clean: later tests assert that requests without
        # credentials are rejected, and this login's cookie must not satisfy them.
        self.client.delete_cookie("estateiq_session", path="/")
        return {"Authorization": f"Bearer {token}"}

    def test_session_cookie_authenticates_without_authorization_header(self) -> None:
        login = self.client.post(
            "/api/auth/login",
            json={"email": "admin@estateiq.com", "password": "Admin@123", "rememberMe": True},
        )
        self.assertEqual(login.status_code, 200, login.get_data(as_text=True))
        self.assertIn("estateiq_session=", login.headers.get("Set-Cookie", ""))
        # The test client now carries the HttpOnly cookie exactly like a
        # browser would; this request sends no Authorization header at all.
        resp = self.client.get("/api/leads")
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        # The custom-header channel must authenticate on its own as well.
        token = login.get_json()["token"]
        resp2 = self.client.get("/api/leads", headers={"X-EstateIQ-Token": token})
        self.assertEqual(resp2.status_code, 200, resp2.get_data(as_text=True))
        # Session tokens must never authenticate through a URL query string.
        self.client.delete_cookie("estateiq_session", path="/")
        resp3 = self.client.get(f"/api/leads?eq_token={token}")
        self.assertEqual(resp3.status_code, 401, resp3.get_data(as_text=True))

    def lead_payload(self, **overrides) -> dict:
        base = {
            "name": "QA Synthetic Lead",
            # Tests intentionally create many identical-looking leads; the
            # duplicate guard is exercised separately in test_improvements.
            "allowDuplicate": True,
            "email": "qa.lead@example.com",
            "phone": "+92 300 9998877",
            "source": "Referral",
            "propertyType": "House",
            "propertyTitle": "10 Marla House - Chakwal City",
            "location": "Chakwal City",
            "budgetMin": 18_000_000,
            "budgetMax": 25_000_000,
            "purpose": "Buy",
            "timeline": "1-3 Months",
            "status": "Qualified",
            "notes": "Synthetic test record.",
        }
        base.update(overrides)
        return base

    def create_lead(self, headers: dict[str, str], **overrides) -> dict:
        resp = self.client.post("/api/leads", json=self.lead_payload(**overrides), headers=headers)
        self.assertEqual(resp.status_code, 201, resp.get_data(as_text=True))
        return resp.get_json()

    def test_health_auth_scope_and_metrics(self) -> None:
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)

        unauth = self.client.get("/api/leads")
        self.assertEqual(unauth.status_code, 401)

        with closing(sqlite3.connect(self.db_path)) as db:
            stored_hash = db.execute("SELECT password_hash FROM users WHERE id='u_admin'").fetchone()[0]
        self.assertTrue(stored_hash.startswith("pbkdf2_sha256$"))

        all_leads = self.client.get("/api/leads", headers=self.admin).get_json()
        own_leads = self.client.get("/api/leads", headers=self.agent).get_json()
        forged_filter = self.client.get("/api/leads?agentId=u_admin", headers=self.agent).get_json()
        self.assertEqual(len(all_leads), 60)
        self.assertGreater(len(own_leads), 0)
        self.assertTrue(all(lead["agentId"] == "u_ayesha" for lead in own_leads))
        self.assertTrue(all(lead["agentId"] == "u_ayesha" for lead in forged_filter))

        from .scoring import get_active_model_version

        expected_version = get_active_model_version()
        metrics_data = self.client.get("/api/ml/metrics", headers=self.admin).get_json()
        self.assertEqual(metrics_data["evaluated"], expected_version != "model-unavailable")

    def test_collection_pagination_is_bounded_and_legacy_arrays_remain_compatible(self) -> None:
        legacy = self.client.get("/api/leads", headers=self.admin)
        self.assertIsInstance(legacy.get_json(), list)
        self.assertEqual(len(legacy.get_json()), 60)

        first = self.client.get("/api/leads?page=1&pageSize=7&sort=score", headers=self.admin).get_json()
        second = self.client.get("/api/leads?page=2&pageSize=7&sort=score", headers=self.admin).get_json()
        self.assertEqual(first["pagination"]["totalItems"], 60)
        self.assertEqual(first["pagination"]["pageSize"], 7)
        self.assertEqual(len(first["items"]), 7)
        self.assertNotEqual(first["items"][0]["id"], second["items"][0]["id"])

    def test_create_prediction_filters_validation_and_owner_enforcement(self) -> None:
        from .scoring import get_active_model_version

        expected_version = get_active_model_version()
        lead = self.create_lead(self.agent, agentId="u_admin", status="New")
        self.assertEqual(lead["agentId"], "u_ayesha")
        self.assertEqual(lead["modelVersion"], expected_version)
        self.assertGreaterEqual(lead["score"], 0)
        self.assertLessEqual(lead["score"], 100)
        self.assertEqual(lead["factors"], [])

        prediction = self.client.post(
            "/api/ml/predict",
            json={
                "source": "Referral",
                "propertyType": "House",
                "budget": 25_000_000,
                "purpose": "Buy",
                "timeline": "1-3 Months",
                "hasEmail": 1,
                "hasPhone": 1,
                "followupsDone": 0,
                "daysSinceLastContact": None,
            },
            headers=self.agent,
        )
        self.assertEqual(prediction.status_code, 200)
        self.assertEqual(prediction.get_json()["modelVersion"], expected_version)

        invalid = self.client.post(
            "/api/leads",
            json=self.lead_payload(budgetMin=20_000_000, budgetMax=10_000_000),
            headers=self.agent,
        )
        self.assertEqual(invalid.status_code, 400)

        another_owner = next(
            item for item in self.client.get("/api/leads", headers=self.admin).get_json() if item["agentId"] != "u_ayesha"
        )
        self.assertEqual(
            self.client.patch(f"/api/leads/{another_owner['id']}", json={"status": "New"}, headers=self.agent).status_code,
            404,
        )
        self.assertEqual(
            self.client.patch(f"/api/leads/{lead['id']}", json={"agentId": "u_sara"}, headers=self.agent).status_code,
            403,
        )

    def test_installment_plans_idempotent_payments_and_delete_protection(self) -> None:
        ineligible = self.create_lead(self.agent, status="New")
        bad_plan = self.client.post(
            "/api/installments/plans",
            json={
                "leadId": ineligible["id"],
                "totalAmount": 20_000_000,
                "downPayment": 5_000_000,
                "installmentsCount": 6,
                "frequency": "Monthly",
                "startDate": "2027-01-15",
            },
            headers=self.agent,
        )
        self.assertEqual(bad_plan.status_code, 409)

        lead = self.create_lead(self.agent, status="Qualified")
        plan_resp = self.client.post(
            "/api/installments/plans",
            json={
                "leadId": lead["id"],
                "totalAmount": 20_000_000,
                "downPayment": 5_000_000,
                "installmentsCount": 6,
                "frequency": "Monthly",
                "startDate": "2027-01-15",
            },
            headers=self.agent,
        )
        self.assertEqual(plan_resp.status_code, 201, plan_resp.get_data(as_text=True))
        plan = plan_resp.get_json()
        installments = self.client.get(f"/api/installments?planId={plan['id']}", headers=self.agent).get_json()
        self.assertEqual(len(installments), 7)

        first_inst = installments[0]
        pay_headers = {**self.agent, "Idempotency-Key": "qa-pay-key-001"}
        p1 = self.client.post(
            "/api/payments",
            json={"installmentId": first_inst["id"], "amount": 1_000_000, "method": "Bank Transfer", "reference": "REF-1"},
            headers=pay_headers,
        )
        self.assertEqual(p1.status_code, 201, p1.get_data(as_text=True))
        p2 = self.client.post(
            "/api/payments",
            json={"installmentId": first_inst["id"], "amount": 1_000_000, "method": "Bank Transfer", "reference": "REF-1"},
            headers=pay_headers,
        )
        self.assertEqual(p2.status_code, 200)
        self.assertEqual(p2.headers.get("Idempotent-Replay"), "true")

        conflict = self.client.post(
            "/api/payments",
            json={"installmentId": first_inst["id"], "amount": 1_500_000, "method": "Bank Transfer", "reference": "REF-1"},
            headers=pay_headers,
        )
        self.assertEqual(conflict.status_code, 409)

        removed = self.client.delete(f"/api/leads/{lead['id']}", headers=self.agent)
        self.assertEqual(removed.status_code, 409)

    def test_ml_metrics_require_active_model_artifact(self) -> None:
        from . import scoring

        with patch.object(scoring, "_load_metrics_json", return_value={"evaluated": True}), patch.object(
            scoring, "_load_model_bundle", return_value=None
        ):
            result = scoring.metrics()
        self.assertFalse(result["evaluated"])
        self.assertEqual(result["version"], "model-unavailable")

    def test_ml_trained_model_and_edge_cases(self) -> None:
        from .scoring import get_active_model_version, predict as score_predict

        active_version = get_active_model_version()
        metrics_resp = self.client.get("/api/ml/metrics", headers=self.admin)
        self.assertEqual(metrics_resp.status_code, 200)
        metrics_data = metrics_resp.get_json()
        if active_version != "model-unavailable":
            self.assertTrue(metrics_data["evaluated"])
            self.assertGreater(metrics_data["rocAuc"], 0.7)
            self.assertGreater(metrics_data["trainingRows"], 0)
            self.assertTrue(metrics_data["featureImportance"])

        # API-level edge cases (valid requests with unseen categories, zero budget, missing contact, extreme values)
        api_edge_payloads = [
            {
                "source": "TikTok",
                "propertyType": "Penthouse",
                "purpose": "Lease",
                "timeline": "Next Year",
                "budget": 25_000_000,
            },
            {
                "budget": 0,
                "followupsDone": 0,
                "daysSinceLastContact": None,
                "hasEmail": 0,
                "hasPhone": 0,
            },
            {
                "source": "Referral",
                "propertyType": "Commercial",
                "purpose": "Invest",
                "timeline": "Immediate",
                "budget": 5_000_000_000,
                "hasEmail": 1,
                "hasPhone": 1,
                "followupsDone": 12,
                "daysSinceLastContact": 0,
            },
        ]
        for payload in api_edge_payloads:
            resp = self.client.post("/api/ml/predict", json=payload, headers=self.agent)
            self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
            body = resp.get_json()
            self.assertGreaterEqual(body["probability"], 0.0)
            self.assertLessEqual(body["probability"], 1.0)
            self.assertGreaterEqual(body["score"], 0)
            self.assertLessEqual(body["score"], 100)
            self.assertIn(body["temperature"], {"Hot", "Warm", "Cold"})
            self.assertEqual(body["modelVersion"], active_version)

        # Malformed API values are cleanly rejected with 400
        self.assertEqual(
            self.client.post("/api/ml/predict", json={"budget": -100}, headers=self.agent).status_code,
            400,
        )
        self.assertEqual(
            self.client.post("/api/ml/predict", json={"daysSinceLastContact": "bad"}, headers=self.agent).status_code,
            400,
        )

        # Direct scoring.predict() also handles None, empty dict, and malformed values safely
        for raw in (None, {}, {"budget": -100, "followupsDone": -2, "daysSinceLastContact": "bad"}):
            direct = score_predict(raw)
            self.assertGreaterEqual(direct["probability"], 0.0)
            self.assertLessEqual(direct["probability"], 1.0)
            self.assertEqual(direct["modelVersion"], active_version)

        from .scoring import ModelUnavailableError
        with patch("backend.scoring._load_model_bundle", return_value=None):
            unavailable = self.client.post("/api/ml/predict", json={"source": "Referral"}, headers=self.agent)
            self.assertEqual(unavailable.status_code, 503)
            self.assertEqual(unavailable.get_json()["code"], "model_unavailable")
            before = len(self.client.get("/api/leads", headers=self.agent).get_json())
            rejected_lead = self.client.post("/api/leads", json=self.lead_payload(), headers=self.agent)
            self.assertEqual(rejected_lead.status_code, 503)
            self.assertEqual(len(self.client.get("/api/leads", headers=self.agent).get_json()), before)
            with self.assertRaises(ModelUnavailableError):
                score_predict({"source": "Referral"})

    def test_followup_update_activity_records_acting_admin(self) -> None:
        lead = self.create_lead(self.agent, status="Qualified")
        created = self.client.post(
            "/api/followups",
            json={"leadId": lead["id"], "type": "Call", "dueAt": "2027-01-15T10:00:00+05:00", "notes": ""},
            headers=self.agent,
        )
        self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
        followup_id = created.get_json()["id"]

        updated = self.client.patch(
            f"/api/followups/{followup_id}",
            json={"dueAt": "2027-01-16T10:00:00+05:00"},
            headers=self.admin,
        )
        self.assertEqual(updated.status_code, 200, updated.get_data(as_text=True))

        activities = self.client.get(f"/api/activities?leadId={lead['id']}", headers=self.admin).get_json()
        rescheduled = next(
            item
            for item in activities
            if item["type"] == "followup_scheduled" and item["text"].startswith("Updated the")
        )
        self.assertEqual(rescheduled["agentId"], "u_admin")

        completed = self.client.patch(
            f"/api/followups/{followup_id}/complete",
            json={"outcome": "Admin confirmed completion"},
            headers=self.admin,
        )
        self.assertEqual(completed.status_code, 200, completed.get_data(as_text=True))
        activities = self.client.get(f"/api/activities?leadId={lead['id']}", headers=self.admin).get_json()
        completion = next(item for item in activities if item["type"] == "followup_completed")
        self.assertEqual(completion["agentId"], "u_admin")

    def test_create_plan_validation_rolls_back_partial_work(self) -> None:
        lead = self.create_lead(self.agent, status="Qualified")
        with closing(sqlite3.connect(self.db_path)) as db:
            plans_before = int(db.execute("SELECT COUNT(*) FROM installment_plans").fetchone()[0])
            installments_before = int(db.execute("SELECT COUNT(*) FROM installments").fetchone()[0])

        invalid = self.client.post(
            "/api/installments/plans",
            json={
                "leadId": lead["id"],
                "totalAmount": 1,
                "downPayment": 0,
                "installmentsCount": 2,
                "frequency": "Monthly",
                "startDate": "2027-01-15",
            },
            headers=self.agent,
        )
        self.assertEqual(invalid.status_code, 400, invalid.get_data(as_text=True))

        with closing(sqlite3.connect(self.db_path)) as db:
            self.assertEqual(int(db.execute("SELECT COUNT(*) FROM installment_plans").fetchone()[0]), plans_before)
            self.assertEqual(int(db.execute("SELECT COUNT(*) FROM installments").fetchone()[0]), installments_before)

        valid = self.client.post(
            "/api/installments/plans",
            json={
                "leadId": lead["id"],
                "totalAmount": 1_000_000,
                "downPayment": 0,
                "installmentsCount": 2,
                "frequency": "Monthly",
                "startDate": "2027-01-15",
            },
            headers=self.agent,
        )
        self.assertEqual(valid.status_code, 201, valid.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
