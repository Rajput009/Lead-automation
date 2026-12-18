"""Production-readiness regressions: config validation, hardening, and operations.

All records created here are synthetic test fixtures.
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from .app import create_app
from .support.passwords import (
    COMMON_PASSWORDS,
    hash_password,
    needs_rehash,
    password_problems,
    validate_password,
    verify_password,
)
from .errors import ApiError


class PasswordPolicyTests(unittest.TestCase):
    def test_common_and_personal_passwords_are_rejected(self) -> None:
        self.assertIn("password", COMMON_PASSWORDS)
        self.assertTrue(password_problems("password"))
        self.assertTrue(password_problems("Ayesha-Secret-123", email="ayesha@estateiq.com"))
        self.assertTrue(password_problems("Hamza-safe-pass-1", name="Hamza Tariq"))
        self.assertEqual(password_problems("Correct-Horse-Battery-9", email="x@y.com", name="Zed"), [])

    def test_policy_min_length_is_configurable(self) -> None:
        self.assertTrue(password_problems("Ab1!xy", min_length=10))
        self.assertEqual(password_problems("Ab1!xy", min_length=6, denylist_enabled=False), [])

    def test_validate_password_raises_api_error_with_all_problems(self) -> None:
        with self.assertRaises(ApiError) as ctx:
            validate_password("password", email="ops@estateiq.com")
        self.assertEqual(ctx.exception.status, 400)
        self.assertIn("commonly used", ctx.exception.message)

    def test_hash_verification_and_cost_upgrade_detection(self) -> None:
        low = hash_password("Long-Unique-Password-1", iterations=10_000)
        self.assertTrue(verify_password("Long-Unique-Password-1", low))
        self.assertFalse(verify_password("wrong-password", low))
        self.assertTrue(needs_rehash(low, iterations=260_000))
        self.assertFalse(needs_rehash(hash_password("x" * 12, iterations=260_000), iterations=260_000))
        self.assertTrue(needs_rehash("not-a-hash", iterations=260_000))


class ProductionConfigTests(unittest.TestCase):
    def _base(self, **overrides):
        config = {
            "DATABASE": str(Path(tempfile.mkdtemp()) / "prod.sqlite3"),
            "ENV": "production",
            "TESTING": True,
            "SEED_DEMO_DATA": False,
            "DEMO_RESET_ENABLED": False,
            "SESSION_COOKIE_SECURE": True,
            "AUTH_RATE_LIMIT_HASH_SECRET": "unique-production-secret-value",
        }
        config.update(overrides)
        return config

    def test_production_refuses_demo_defaults(self) -> None:
        with self.assertRaises(RuntimeError) as ctx:
            create_app(self._base(SEED_DEMO_DATA=True, AUTH_RATE_LIMIT_HASH_SECRET="estateiq-auth-rate-limit-v1"))
        message = str(ctx.exception)
        self.assertIn("ESTATEIQ_SEED_DEMO_DATA", message)
        self.assertIn("ESTATEIQ_AUTH_RATE_LIMIT_HASH_SECRET", message)

    def test_production_refuses_insecure_cookies(self) -> None:
        with self.assertRaises(RuntimeError) as ctx:
            create_app(self._base(SESSION_COOKIE_SECURE=False))
        self.assertIn("ESTATEIQ_COOKIE_SECURE", str(ctx.exception))

    def test_production_bootstraps_without_demo_users(self) -> None:
        app = create_app(self._base())
        conn = sqlite3.connect(app.config["DATABASE"])
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0], 0)
        finally:
            conn.close()

    def test_empty_workspace_login_and_public_inquiry_fail_cleanly(self) -> None:
        app = create_app(self._base())
        client = app.test_client()
        login = client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "whatever-123"})
        self.assertEqual(login.status_code, 401)
        inquiry = client.post(
            "/api/inquiries",
            json={
                "name": "Test Buyer",
                "email": "buyer@example.com",
                "location": "Lahore",
                "budgetMax": 10000000,
                "consent": True,
            },
        )
        self.assertEqual(inquiry.status_code, 503)
        self.assertIn("No active workspace user", inquiry.get_json()["message"])

    def test_development_allows_local_defaults(self) -> None:
        app = create_app({"DATABASE": str(Path(tempfile.mkdtemp()) / "dev.sqlite3"), "TESTING": True})
        self.assertEqual(app.config["ENV"], "development")


class HardeningTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.app = create_app(
            {
                "DATABASE": str(Path(self.temp_dir.name) / "hardening.sqlite3"),
                "TESTING": True,
                "PASSWORD_ITERATIONS": 10_000,
                "LOGIN_RATE_LIMIT_ATTEMPTS": 100,
                "REGISTER_RATE_LIMIT_ATTEMPTS": 100,
                # Registration is off by default; the policy tests opt in.
                "ALLOW_SELF_REGISTRATION": True,
            }
        )
        self.client = self.app.test_client()

    def auth(self, email="admin@estateiq.com", password="Admin@123") -> dict[str, str]:
        response = self.client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        token = response.get_json()["token"]
        self.client.delete_cookie("estateiq_session", path="/")
        return {"Authorization": f"Bearer {token}"}

    def test_errors_include_machine_readable_codes(self) -> None:
        unauth = self.client.get("/api/leads")
        self.assertEqual(unauth.get_json()["code"], "unauthenticated")
        not_found = self.client.get("/api/does-not-exist")
        self.assertEqual(not_found.status_code, 404)
        self.assertEqual(not_found.get_json()["code"], "not_found")
        # A missing password is answered exactly like a wrong one (no oracle).
        missing_password = self.client.post("/api/auth/login", json={"email": "admin@estateiq.com"})
        self.assertEqual(missing_password.get_json()["code"], "unauthenticated")
        malformed = self.client.post(
            "/api/auth/login", json={"email": "admin@estateiq.com", "password": "x", "rememberMe": "yes"}
        )
        self.assertEqual(malformed.get_json()["code"], "invalid_request")

    def test_request_id_is_returned_and_honoured(self) -> None:
        generated = self.client.get("/api/health")
        self.assertTrue(generated.headers.get("X-Request-Id"))
        echoed = self.client.get("/api/health", headers={"X-Request-Id": "abc123"})
        self.assertEqual(echoed.headers["X-Request-Id"], "abc123")

    def test_security_headers_are_present(self) -> None:
        response = self.client.get("/api/health")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response.headers["X-Frame-Options"], "SAMEORIGIN")
        self.assertIn("default-src 'self'", response.headers["Content-Security-Policy"])
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_health_reports_schema_version_and_liveness(self) -> None:
        healthy = self.client.get("/api/health").get_json()
        self.assertEqual(healthy["status"], "ok")
        self.assertTrue(healthy["schema"]["upToDate"])
        self.assertEqual(self.client.get("/api/health/live").status_code, 200)

    def test_registration_enforces_password_policy(self) -> None:
        weak = self.client.post(
            "/api/auth/register",
            json={"name": "Weak User", "email": "weak@example.com", "password": "password"},
        )
        self.assertEqual(weak.status_code, 400)
        self.assertEqual(weak.get_json()["code"], "weak_password")
        strong = self.client.post(
            "/api/auth/register",
            json={"name": "Strong User", "email": "strong@example.com", "password": "Quartz-Meadow-42"},
        )
        self.assertEqual(strong.status_code, 201, strong.get_data(as_text=True))

    def test_login_upgrades_a_cheap_stored_hash(self) -> None:
        conn = sqlite3.connect(self.app.config["DATABASE"])
        conn.execute(
            "UPDATE users SET password_hash=? WHERE id='u_admin'",
            (hash_password("Admin@123", iterations=10_000),),
        )
        conn.commit()
        conn.close()
        self.auth()
        conn = sqlite3.connect(self.app.config["DATABASE"])
        try:
            stored = conn.execute("SELECT password_hash FROM users WHERE id='u_admin'").fetchone()[0]
        finally:
            conn.close()
        self.assertIn(f"${self.app.config['PASSWORD_ITERATIONS']}$", stored)

    def test_password_change_revokes_existing_sessions(self) -> None:
        admin = self.auth()
        created = self.client.post(
            "/api/team",
            json={"name": "Session Test", "email": "session.test@example.com", "password": "Tidal-Garden-77", "role": "agent"},
            headers=admin,
        )
        self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
        agent_id = created.get_json()["id"]
        agent = self.auth("session.test@example.com", "Tidal-Garden-77")

        changed = self.client.patch(
            f"/api/team/{agent_id}",
            json={"newPassword": "Copper-Lantern-88"},
            headers=admin,
        )
        self.assertEqual(changed.status_code, 200, changed.get_data(as_text=True))
        revoked = self.client.get("/api/auth/me", headers=agent)
        self.assertEqual(revoked.status_code, 401)

    def test_admin_password_reset_enforces_password_policy(self) -> None:
        admin = self.auth()
        created = self.client.post(
            "/api/team",
            json={"name": "Policy Test", "email": "policy.test@example.com", "password": "Tidal-Garden-77", "role": "agent"},
            headers=admin,
        )
        self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
        agent_id = created.get_json()["id"]

        common = self.client.patch(f"/api/team/{agent_id}", json={"newPassword": "password"}, headers=admin)
        self.assertEqual(common.status_code, 400, common.get_data(as_text=True))
        self.assertEqual(common.get_json()["code"], "weak_password")

        personal = self.client.patch(
            f"/api/team/{agent_id}", json={"newPassword": "Policy-Test-Secret-1"}, headers=admin
        )
        self.assertEqual(personal.status_code, 400, personal.get_data(as_text=True))
        self.assertEqual(personal.get_json()["code"], "weak_password")

    def test_secure_cookie_flag_follows_configuration(self) -> None:
        self.app.config["SESSION_COOKIE_SECURE"] = True
        response = self.client.post(
            "/api/auth/login", json={"email": "admin@estateiq.com", "password": "Admin@123"}
        )
        cookie = response.headers.get("Set-Cookie", "")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("Secure", cookie)
        self.assertIn("SameSite=Lax", cookie)

    def test_backup_is_a_consistent_snapshot(self) -> None:
        admin = self.auth()
        response = self.client.get("/api/backup", headers=admin)
        self.assertEqual(response.status_code, 200)
        payload = response.get_data()
        with tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False) as handle:
            handle.write(payload)
            snapshot_path = handle.name
        self.addCleanup(os.unlink, snapshot_path)
        restored = sqlite3.connect(snapshot_path)
        try:
            self.assertEqual(restored.execute("SELECT COUNT(*) FROM users").fetchone()[0], 5)
            self.assertEqual(restored.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        finally:
            restored.close()

    def test_public_endpoints_reject_non_json_oversized_bodies(self) -> None:
        wrong_type = self.client.post("/api/auth/login", data="email=x", content_type="text/plain")
        self.assertEqual(wrong_type.status_code, 400)
        self.assertEqual(wrong_type.get_json()["code"], "invalid_request")


if __name__ == "__main__":
    unittest.main()
