"""Phase 2 provider sending tests: gated send state machine, signature-verified
webhooks, inbound records, STOP/UNSUBSCRIBE opt-out keywords, the mock adapter
fallback, and the schema v3 (Queued CHECK + provider columns) upgrade path."""
from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from .app import SCHEMA_VERSION, create_app
from .channels import MockAdapter, ProviderError


class Phase2TestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "phase2.sqlite3"
        self.webhook_secret = "phase2-test-secret"
        self.app = create_app(
            {
                "DATABASE": str(self.db_path),
                "TESTING": True,
                "DEMO_RESET_ENABLED": True,
                "PROVIDER_WEBHOOK_SECRET": self.webhook_secret,
            }
        )
        self.client = self.app.test_client()
        self.admin = self._auth_headers("admin@estateiq.com", "Admin@123")
        self.agent = self._auth_headers("ayesha@estateiq.com", "Agent@123")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _auth_headers(self, email: str, password: str) -> dict[str, str]:
        resp = self.client.post("/api/auth/login", json={"email": email, "password": password, "rememberMe": True})
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        token = resp.get_json()["token"]
        self.client.delete_cookie("estateiq_session", path="/")
        return {"Authorization": f"Bearer {token}"}

    def _first_lead(self, headers: dict[str, str] | None = None) -> dict:
        """A seed lead with a phone number (WhatsApp send/inbound flows need one)."""
        resp = self.client.get("/api/leads?page=1&pageSize=100", headers=headers or self.admin)
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        items = resp.get_json()["items"]
        lead = next((item for item in items if item.get("phone")), None)
        self.assertIsNotNone(lead, "seed data must contain a lead with a phone number")
        return lead

    def _create_draft(self, lead_id: str, *, channel: str = "WhatsApp", subject: str = "Phase 2 test", body: str = "Hello from the test suite.") -> dict:
        resp = self.client.post(
            f"/api/leads/{lead_id}/communications",
            json={"channel": channel, "direction": "Outbound", "status": "Draft", "subject": subject, "body": body},
            headers=self.admin,
        )
        self.assertEqual(resp.status_code, 201, resp.get_data(as_text=True))
        return resp.get_json()

    def _grant_consent(self, lead_id: str, channel: str = "WhatsApp") -> None:
        resp = self.client.post(
            f"/api/leads/{lead_id}/consents",
            json={"channel": channel, "status": "Granted", "source": "Test"},
            headers=self.admin,
        )
        self.assertEqual(resp.status_code, 201, resp.get_data(as_text=True))

    def _send(self, comm_id: str, headers: dict[str, str] | None = None):
        return self.client.post(f"/api/communications/{comm_id}/send", headers=headers or self.admin)

    def _sign(self, body: bytes) -> dict[str, str]:
        digest = hmac.new(self.webhook_secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        return {"X-EstateIQ-Signature": f"sha256={digest}"}

    def _post_webhook(self, payload: dict, *, sign: bool = True):
        body = json.dumps(payload).encode("utf-8")
        headers = self._sign(body) if sign else {}
        return self.client.post("/api/webhooks/provider", data=body, content_type="application/json", headers=headers)

    def _activity_types(self, lead_id: str) -> list[str]:
        resp = self.client.get(f"/api/activities?leadId={lead_id}&limit=200", headers=self.admin)
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        return [item["type"] for item in resp.get_json()]

    def _communication_from_timeline(self, lead_id: str, comm_id: str) -> dict:
        resp = self.client.get(f"/api/leads/{lead_id}/communications", headers=self.admin)
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        for item in resp.get_json():
            if item["id"] == comm_id:
                return item
        self.fail(f"communication {comm_id} not found on lead {lead_id}")

    # ------------------------------------------------------------------
    # Send endpoint: gates and state machine
    # ------------------------------------------------------------------

    def test_send_rechecks_dnc_and_consent_gates(self) -> None:
        lead = self._first_lead()
        draft = self._create_draft(lead["id"])

        # No consent recorded yet → the send site rejects with 403.
        blocked = self._send(draft["id"])
        self.assertEqual(blocked.status_code, 403, blocked.get_data(as_text=True))

        self._grant_consent(lead["id"], "WhatsApp")
        sent = self._send(draft["id"])
        self.assertEqual(sent.status_code, 200, sent.get_data(as_text=True))
        payload = sent.get_json()
        self.assertEqual(payload["status"], "Sent")
        self.assertEqual(payload["provider"], "mock")
        self.assertEqual(payload["providerMessageId"], f"mock-{draft['id']}")
        self.assertTrue(payload["queuedAt"])
        self.assertTrue(payload["providerMessageId"])

        # A sent message cannot be sent again.
        again = self._send(draft["id"])
        self.assertEqual(again.status_code, 409, again.get_data(as_text=True))

        # The send is audited and moves the outbound contact clock.
        self.assertIn("communication_sent", self._activity_types(lead["id"]))
        lead_after = self.client.get(f"/api/leads/{lead['id']}", headers=self.admin).get_json()
        self.assertTrue(lead_after["lastOutboundAt"])

        # Even with consent granted, DNC wins at the send site.
        draft2 = self._create_draft(lead["id"], subject="Second draft")
        patched = self.client.patch(f"/api/leads/{lead['id']}", json={"doNotContact": True}, headers=self.admin)
        self.assertEqual(patched.status_code, 200, patched.get_data(as_text=True))
        dnc_blocked = self._send(draft2["id"])
        self.assertEqual(dnc_blocked.status_code, 403, dnc_blocked.get_json()["message"])
        self.assertIn("Do Not Contact", dnc_blocked.get_json()["message"])

    def test_send_state_machine_passes_through_queued(self) -> None:
        lead = self._first_lead()
        self._grant_consent(lead["id"], "WhatsApp")
        draft = self._create_draft(lead["id"])
        observed: dict[str, str | None] = {}

        def spy(message) -> str:
            # Read through a separate connection: the Queued state must already
            # be committed before the adapter runs.
            conn = sqlite3.connect(self.db_path, timeout=10)
            conn.row_factory = sqlite3.Row
            try:
                row = conn.execute(
                    "SELECT status, queued_at FROM communications WHERE id=?", (message.communication_id,)
                ).fetchone()
                observed["status"] = row["status"]
                observed["queued_at"] = row["queued_at"]
            finally:
                conn.close()
            return f"mock-{message.communication_id}"

        with patch("backend.channels.mock.MockAdapter.send", side_effect=spy):
            sent = self._send(draft["id"])
        self.assertEqual(sent.status_code, 200, sent.get_data(as_text=True))
        self.assertEqual(observed.get("status"), "Queued")
        self.assertTrue(observed.get("queued_at"))
        self.assertEqual(sent.get_json()["status"], "Sent")

    def test_send_channel_direction_and_visibility_rules(self) -> None:
        lead = self._first_lead()

        note = self._create_draft(lead["id"], channel="Note")
        note_resp = self._send(note["id"])
        self.assertEqual(note_resp.status_code, 400, note_resp.get_data(as_text=True))
        self.assertIn("Phase 4", note_resp.get_json()["message"])

        inbound = self.client.post(
            f"/api/leads/{lead['id']}/communications",
            json={"channel": "WhatsApp", "direction": "Inbound", "status": "Received", "body": "hi"},
            headers=self.admin,
        )
        self.assertEqual(inbound.status_code, 201, inbound.get_data(as_text=True))
        inbound_resp = self._send(inbound.get_json()["id"])
        self.assertEqual(inbound_resp.status_code, 400, inbound_resp.get_data(as_text=True))

        # Another agent cannot send (or even see) someone else's communication.
        agent_me = self.client.get("/api/auth/me", headers=self.agent).get_json()
        all_leads = self.client.get("/api/leads?page=1&pageSize=100", headers=self.admin).get_json()["items"]
        foreign = next((item for item in all_leads if item["agentId"] != agent_me["id"]), None)
        self.assertIsNotNone(foreign, "seed data must contain a lead owned by another agent")
        self._grant_consent(foreign["id"], "WhatsApp")
        foreign_draft = self._create_draft(foreign["id"])
        forbidden = self._send(foreign_draft["id"], headers=self.agent)
        self.assertEqual(forbidden.status_code, 404, forbidden.get_data(as_text=True))

    def test_send_provider_failure_marks_failed(self) -> None:
        lead = self._first_lead()
        self._grant_consent(lead["id"], "WhatsApp")
        draft = self._create_draft(lead["id"])

        with patch("backend.channels.mock.MockAdapter.send", side_effect=ProviderError("provider rejected the message")):
            failed = self._send(draft["id"])
        self.assertEqual(failed.status_code, 502, failed.get_data(as_text=True))
        self.assertIn("provider rejected", failed.get_json()["message"])

        stored = self._communication_from_timeline(lead["id"], draft["id"])
        self.assertEqual(stored["status"], "Failed")
        self.assertEqual(stored["provider"], "mock")
        self.assertTrue(stored["queuedAt"])
        self.assertIn("communication_send_failed", self._activity_types(lead["id"]))

    # ------------------------------------------------------------------
    # Provider webhooks
    # ------------------------------------------------------------------

    def test_webhook_requires_valid_signature(self) -> None:
        unsigned = self._post_webhook({"event": "delivered", "providerMessageId": "x"}, sign=False)
        self.assertEqual(unsigned.status_code, 401, unsigned.get_data(as_text=True))

        body = json.dumps({"event": "delivered", "providerMessageId": "x"}).encode("utf-8")
        wrong = self.client.post(
            "/api/webhooks/provider",
            data=body,
            content_type="application/json",
            headers={"X-EstateIQ-Signature": "sha256=" + "0" * 64},
        )
        self.assertEqual(wrong.status_code, 401, wrong.get_data(as_text=True))

        unknown = self._post_webhook({"event": "delivered", "providerMessageId": "nope"})
        self.assertEqual(unknown.status_code, 404, unknown.get_data(as_text=True))

        # Without a configured secret the endpoint fails closed (503).
        keyless_app = create_app({"DATABASE": str(self.db_path), "TESTING": True, "PROVIDER_WEBHOOK_SECRET": ""})
        keyless = keyless_app.test_client()
        resp = keyless.post("/api/webhooks/provider", json={"event": "delivered", "providerMessageId": "x"})
        self.assertEqual(resp.status_code, 503, resp.get_data(as_text=True))

    def test_webhook_delivery_callbacks_drive_status(self) -> None:
        lead = self._first_lead()
        self._grant_consent(lead["id"], "WhatsApp")
        draft = self._create_draft(lead["id"])
        sent = self._send(draft["id"])
        self.assertEqual(sent.status_code, 200, sent.get_data(as_text=True))
        provider_message_id = sent.get_json()["providerMessageId"]

        delivered = self._post_webhook({"event": "delivered", "providerMessageId": provider_message_id})
        self.assertEqual(delivered.status_code, 200, delivered.get_data(as_text=True))
        self.assertEqual(delivered.get_json()["status"], "Delivered")
        stored = self._communication_from_timeline(lead["id"], draft["id"])
        self.assertEqual(stored["status"], "Delivered")

        # Duplicate callbacks are idempotent — one transition, no error.
        duplicate = self._post_webhook({"event": "delivered", "providerMessageId": provider_message_id})
        self.assertEqual(duplicate.status_code, 200, duplicate.get_data(as_text=True))
        stored_again = self._communication_from_timeline(lead["id"], draft["id"])
        self.assertEqual(stored_again["status"], "Delivered")

        # A failed callback moves the other message.
        draft2 = self._create_draft(lead["id"], subject="Will fail")
        sent2 = self._send(draft2["id"])
        self.assertEqual(sent2.status_code, 200, sent2.get_data(as_text=True))
        failed = self._post_webhook({"event": "failed", "providerMessageId": sent2.get_json()["providerMessageId"]})
        self.assertEqual(failed.status_code, 200, failed.get_data(as_text=True))
        stored_failed = self._communication_from_timeline(lead["id"], draft2["id"])
        self.assertEqual(stored_failed["status"], "Failed")

        # Bad event name is a 400 even with a valid signature.
        bad_event = self._post_webhook({"event": "exploded", "providerMessageId": provider_message_id})
        self.assertEqual(bad_event.status_code, 400, bad_event.get_data(as_text=True))

    def test_webhook_inbound_creates_record_and_stop_opts_out(self) -> None:
        lead = self._first_lead()
        self.assertTrue(lead["phone"], "seed lead must have a phone number for inbound matching")

        inbound = self._post_webhook(
            {
                "event": "inbound",
                "channel": "WhatsApp",
                "from": lead["phone"],
                "body": "Yes, still interested.",
                "providerMessageId": "prov-in-1",
            }
        )
        self.assertEqual(inbound.status_code, 201, inbound.get_data(as_text=True))
        self.assertTrue(inbound.get_json()["processed"])
        lead_after = self.client.get(f"/api/leads/{lead['id']}", headers=self.admin).get_json()
        self.assertTrue(lead_after["lastInboundAt"])
        received = self._communication_from_timeline(lead["id"], inbound.get_json()["communicationId"])
        self.assertEqual(received["direction"], "Inbound")
        self.assertEqual(received["status"], "Received")
        self.assertEqual(received["providerMessageId"], "prov-in-1")

        # An unmatched number is accepted without creating anything.
        before_count = len(self.client.get(f"/api/leads/{lead['id']}/communications", headers=self.admin).get_json())
        unmatched = self._post_webhook(
            {"event": "inbound", "channel": "WhatsApp", "from": "+923000000000", "body": "hello"}
        )
        self.assertEqual(unmatched.status_code, 202, unmatched.get_data(as_text=True))
        self.assertFalse(unmatched.get_json()["processed"])
        after_count = len(self.client.get(f"/api/leads/{lead['id']}/communications", headers=self.admin).get_json())
        self.assertEqual(before_count, after_count)

        # A pending draft exists before the opt-out (DNC would block creating one after).
        self._grant_consent(lead["id"], "WhatsApp")
        pending = self._create_draft(lead["id"], subject="Pending before opt-out")

        # STOP records OptedOut consent and flips the lead-level DNC flag.
        stop = self._post_webhook(
            {"event": "inbound", "channel": "WhatsApp", "from": lead["phone"], "body": "STOP", "providerMessageId": "prov-in-2"}
        )
        self.assertEqual(stop.status_code, 201, stop.get_data(as_text=True))
        self.assertTrue(stop.get_json()["optedOut"])
        consents = self.client.get(f"/api/leads/{lead['id']}/consents", headers=self.admin).get_json()
        opted = [c for c in consents if c["status"] == "OptedOut"]
        self.assertTrue(opted)
        self.assertEqual(opted[0]["source"], "Provider webhook")
        lead_opted = self.client.get(f"/api/leads/{lead['id']}", headers=self.admin).get_json()
        self.assertTrue(lead_opted["doNotContact"])

        # End to end: after the webhook opt-out, the pending draft cannot be sent.
        blocked = self._send(pending["id"])
        self.assertEqual(blocked.status_code, 403, blocked.get_data(as_text=True))
        self.assertIn("Do Not Contact", blocked.get_json()["message"])

    # ------------------------------------------------------------------
    # Adapter resolution, status endpoint, schema upgrade
    # ------------------------------------------------------------------

    def test_channel_status_reports_mock_fallback(self) -> None:
        resp = self.client.get("/api/channels/status", headers=self.admin)
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        data = resp.get_json()
        for channel in ("WhatsApp", "SMS", "Email"):
            self.assertEqual(data["channels"][channel]["provider"], "mock")
            self.assertFalse(data["channels"][channel]["live"])
        self.assertTrue(data["webhook"]["configured"])
        # Any authenticated user may read the indicator.
        agent_resp = self.client.get("/api/channels/status", headers=self.agent)
        self.assertEqual(agent_resp.status_code, 200, agent_resp.get_data(as_text=True))

    def test_mock_adapter_is_deterministic_and_always_configured(self) -> None:
        from .channels import OutboundMessage, resolve_adapter

        adapter = resolve_adapter("WhatsApp")
        self.assertIsInstance(adapter, MockAdapter)
        self.assertTrue(adapter.is_configured())
        message = OutboundMessage(
            communication_id="comm_x", lead_id="lead_x", channel="WhatsApp", to="+923001234567", subject="", body="hi"
        )
        self.assertEqual(adapter.send(message), "mock-comm_x")
        self.assertEqual(adapter.send(message), "mock-comm_x")

    def test_schema_version_3_widens_status_and_rebuilds_v2_table(self) -> None:
        self.assertEqual(SCHEMA_VERSION, 3)

        # Simulate a Phase 1 (v2) database: old CHECK without Queued and no
        # provider columns, data preserved — then let initialize_database upgrade it.
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("ALTER TABLE communications RENAME TO communications_pre_v3")
        conn.execute(
            """CREATE TABLE communications (
                id TEXT PRIMARY KEY,
                lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
                agent_id TEXT REFERENCES users(id) ON DELETE SET NULL,
                channel TEXT NOT NULL CHECK(channel IN ('Call','WhatsApp','SMS','Email','Meeting','Note')),
                direction TEXT NOT NULL CHECK(direction IN ('Outbound','Inbound','Internal')),
                status TEXT NOT NULL CHECK(status IN ('Logged','Draft','Sent','Delivered','Read','Failed','Received')),
                subject TEXT NOT NULL DEFAULT '',
                body TEXT NOT NULL DEFAULT '',
                outcome TEXT NOT NULL DEFAULT '',
                occurred_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            """INSERT INTO communications
               (id,lead_id,agent_id,channel,direction,status,subject,body,outcome,occurred_at,created_at,updated_at)
               SELECT id,lead_id,agent_id,channel,direction,status,subject,body,outcome,occurred_at,created_at,updated_at
               FROM communications_pre_v3"""
        )
        conn.execute("DROP TABLE communications_pre_v3")
        conn.commit()
        before_count = conn.execute("SELECT COUNT(*) FROM communications").fetchone()[0]
        conn.close()

        # Fresh initializer over the downgraded table: rebuild path must run.
        # Reuse the same file so data must survive the upgrade.
        from .db import initialize_database

        initialize_database(self.app)

        conn = sqlite3.connect(self.db_path, timeout=10)
        try:
            sql = conn.execute("SELECT sql FROM sqlite_master WHERE name='communications'").fetchone()[0]
            self.assertIn("Queued", sql)
            columns = [row[1] for row in conn.execute("PRAGMA table_info(communications)")]
            self.assertEqual(columns[-3:], ["provider", "provider_message_id", "queued_at"])
            after_count = conn.execute("SELECT COUNT(*) FROM communications").fetchone()[0]
            self.assertEqual(before_count, after_count)
            # The rebuilt table accepts the new Queued status.
            conn.execute(
                "INSERT INTO communications (id,lead_id,channel,direction,status,occurred_at,created_at,updated_at) "
                "SELECT 'comm_queued_probe', lead_id, 'WhatsApp', 'Outbound', 'Queued', datetime('now'), datetime('now'), datetime('now') "
                "FROM communications LIMIT 1"
            )
            conn.rollback()
            # And the index exists on the rebuilt table.
            indexes = [row[1] for row in conn.execute("PRAGMA index_list(communications)")]
            self.assertIn("idx_communications_lead_occurred", indexes)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
