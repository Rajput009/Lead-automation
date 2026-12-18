"""Regressions that protect the performance work.

These do not assert wall-clock times (too brittle for CI). They assert the
*structural* properties that produced the speed-ups: indexed duplicate
detection, batched scoring, bounded list responses and phone-key consistency.
Every record created here is synthetic test data.
"""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from .app import create_app
from .scoring import features_from_lead, predict, predict_many
from .support.core import phone_lookup_key, phone_search_key


class PerformanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database = Path(self.temp_dir.name) / "perf.sqlite3"
        self.app = create_app(
            {
                "DATABASE": str(self.database),
                "TESTING": True,
                "PASSWORD_ITERATIONS": 10_000,
                "LOGIN_RATE_LIMIT_ATTEMPTS": 100,
            }
        )
        self.client = self.app.test_client()
        token = self.client.post(
            "/api/auth/login", json={"email": "admin@estateiq.com", "password": "Admin@123"}
        ).get_json()["token"]
        self.client.delete_cookie("estateiq_session", path="/")
        self.headers = {"Authorization": f"Bearer {token}"}

    def _lead(self, **overrides) -> dict:
        payload = {
            "name": "Perf Prospect",
            "email": "perf.prospect@example.com",
            "phone": "+92 300 5550199",
            "source": "Referral",
            "propertyType": "House",
            "location": "Chakwal City",
            "budgetMax": 15000000,
            "purpose": "Buy",
            "timeline": "Immediate",
        }
        payload.update(overrides)
        return payload

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.database)
        conn.row_factory = sqlite3.Row
        return conn

    # ---- batched scoring -------------------------------------------------
    def test_predict_many_matches_repeated_single_predictions(self) -> None:
        features = [
            features_from_lead(
                {
                    "source": "Referral", "propertyType": "House", "purpose": "Buy", "timeline": "Immediate",
                    "budgetMax": 5_000_000 + index * 1_000_000, "email": "a@b.c" if index % 2 else "",
                    "phone": "+92 300 5550101", "followupsDone": index % 4, "lastContactAt": None,
                }
            )
            for index in range(12)
        ]
        single = [predict(row) for row in features]
        assert predict_many(features) == single
        assert predict_many([]) == []

    # ---- indexed duplicate detection ------------------------------------
    def test_phone_lookup_keys_normalise_local_and_international_forms(self) -> None:
        assert phone_lookup_key("+92 300 5550199") == phone_lookup_key("0300-5550199") == "3005550199"
        assert phone_search_key("0300 5550199") == "3005550199"
        assert phone_search_key("+92 300 5550199") == "3005550199"
        assert phone_lookup_key("123") == ""

    def test_duplicate_detection_ignores_phone_formatting(self) -> None:
        first = self.client.post("/api/leads", headers=self.headers, json=self._lead())
        self.assertEqual(first.status_code, 201, first.get_data(as_text=True))
        for variant in ("+92 300 5550199", "0300 5550199", "0300-5550199", "3005550199"):
            response = self.client.post(
                "/api/leads", headers=self.headers, json=self._lead(name="Same Number", phone=variant, email="")
            )
            self.assertEqual(response.status_code, 409, f"{variant} should be rejected: {response.get_data(as_text=True)}")

    def test_phone_key_is_written_by_insert_and_update(self) -> None:
        created = self.client.post(
            "/api/leads", headers=self.headers, json=self._lead(phone="+92 321 4440199")
        ).get_json()
        with closing(self._connect()) as conn:
            key = conn.execute("SELECT phone_key FROM leads WHERE id=?", (created["id"],)).fetchone()["phone_key"]
        self.assertEqual(key, "3214440199")

        updated = self.client.patch(
            f"/api/leads/{created['id']}",
            headers=self.headers,
            json={"phone": "0333 7770199"},
        )
        self.assertEqual(updated.status_code, 200, updated.get_data(as_text=True))
        with closing(self._connect()) as conn:
            key = conn.execute("SELECT phone_key FROM leads WHERE id=?", (created["id"],)).fetchone()["phone_key"]
        self.assertEqual(key, "3337770199", "renumbering a lead must refresh its duplicate-detection key")

    def test_edit_that_keeps_the_same_number_is_not_a_self_duplicate(self) -> None:
        created = self.client.post("/api/leads", headers=self.headers, json=self._lead()).get_json()
        response = self.client.patch(
            f"/api/leads/{created['id']}", headers=self.headers, json={"phone": "+92 300 5550199", "notes": "same number"}
        )
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))

    # ---- batched import --------------------------------------------------
    def test_import_scores_every_row_and_rejects_in_batch_duplicates(self) -> None:
        rows = [
            self._lead(name=f"Import {index}", email=f"import{index}@example.com", phone=f"+92 311 000{index:04d}")
            for index in range(5)
        ]
        rows.append(dict(rows[0]))  # duplicate inside the same payload
        rows.append(self._lead(name="Same as existing", email="import0@example.com", phone="+92 311 0009999"))
        response = self.client.post("/api/leads/import", headers=self.headers, json={"rows": rows})
        self.assertEqual(response.status_code, 201, response.get_data(as_text=True))
        body = response.get_json()
        self.assertEqual(body["imported"], 5)
        self.assertEqual(body["skippedCount"], 2)

        with closing(self._connect()) as conn:
            scored = conn.execute(
                f"SELECT score, temperature, model_version FROM leads WHERE id IN ({','.join('?' for _ in body['created'])})",
                body["created"],
            ).fetchall()
        self.assertTrue(all(row["model_version"] for row in scored), "imported rows must carry a model version")
        self.assertTrue(all(isinstance(row["score"], int) for row in scored))
        self.assertEqual(len(scored), 5)

    # ---- bounded list responses -----------------------------------------
    def test_leads_summary_projection_is_smaller_and_complete(self) -> None:
        self.client.post("/api/leads", headers=self.headers, json=self._lead())
        full = self.client.get("/api/leads?page=1&pageSize=10", headers=self.headers).get_json()
        summary = self.client.get("/api/leads?page=1&pageSize=10&fields=summary", headers=self.headers).get_json()
        self.assertEqual(len(summary["items"]), len(full["items"]))
        self.assertEqual(summary["pagination"]["totalItems"], full["pagination"]["totalItems"])
        for field in ("id", "name", "status", "temperature", "score", "budgetMax", "agentId", "createdAt"):
            self.assertIn(field, summary["items"][0])
        # Fields the aggregate screens never read are dropped from the wire format.
        for field in ("notes", "factors", "probability"):
            self.assertNotIn(field, summary["items"][0])
        self.assertLess(len(str(summary)), len(str(full)))

    def test_legacy_array_response_is_capped_and_reports_truncation(self) -> None:
        app = create_app(
            {
                "DATABASE": str(Path(self.temp_dir.name) / "capped.sqlite3"),
                "TESTING": True,
                "PASSWORD_ITERATIONS": 10_000,
                "LOGIN_RATE_LIMIT_ATTEMPTS": 100,
                "MAX_UNBOUNDED_ROWS": 2,
            }
        )
        client = app.test_client()
        token = client.post(
            "/api/auth/login", json={"email": "admin@estateiq.com", "password": "Admin@123"}
        ).get_json()["token"]
        client.delete_cookie("estateiq_session", path="/")
        headers = {"Authorization": f"Bearer {token}"}
        for index in range(4):
            created = client.post(
                "/api/leads", headers=headers,
                json=self._lead(name=f"Cap {index}", email=f"cap{index}@example.com", phone=f"+92 345 11100{index:02d}"),
            )
            self.assertEqual(created.status_code, 201, created.get_data(as_text=True))

        capped = client.get("/api/leads", headers=headers)
        self.assertEqual(capped.status_code, 200)
        self.assertEqual(len(capped.get_json()), 2)
        self.assertEqual(capped.headers.get("X-EQ-Result-Truncated"), "true")
        self.assertEqual(capped.headers.get("X-EQ-Result-Limit"), "2")

        paged = client.get("/api/leads?page=1&pageSize=2", headers=headers)
        self.assertIsNone(paged.headers.get("X-EQ-Result-Truncated"), "paged responses are already bounded")

    def test_indexes_for_hot_read_paths_exist(self) -> None:
        with closing(self._connect()) as conn:
            names = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        for expected in (
            "idx_leads_phone_key",
            "idx_leads_email",
            "idx_leads_agent_status",
            "idx_leads_status",
            "idx_followups_status_due",
            "idx_followups_lead_due",
            "idx_payments_created",
        ):
            self.assertIn(expected, names)


if __name__ == "__main__":
    unittest.main()
