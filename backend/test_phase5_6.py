"""Phase 5.6 tests: autonomous appointment scheduling, conflicts, timezones, reminders & calendar sync."""
from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from .app import SCHEMA_VERSION, create_app, initialize_database


class FakeCalendar:
    def __init__(self, *, fail=False):
        self.provider = "google"
        self.fail = fail
        self.calls = []

    def create_event(self, payload):
        self.calls.append(("create", payload))
        if self.fail:
            raise RuntimeError("Google Calendar 503")
        return "gcal_evt_1"

    def update_event(self, ext_id, payload):
        self.calls.append(("update", ext_id, payload))
        if self.fail:
            raise RuntimeError("Google Calendar timeout")
        return ext_id

    def cancel_event(self, ext_id, payload):
        self.calls.append(("cancel", ext_id, payload))
        if self.fail:
            raise RuntimeError("Google Calendar 500")


class Phase56SchedulingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db_path = str(Path(folder.name) / "phase56.db")
        self.calendar = FakeCalendar()
        self.app = create_app({
            "TESTING": True,
            "DATABASE": self.db_path,
            "MESSAGING_WEBHOOK_SECRET": "sched-secret",
            "CALENDAR_ADAPTER": self.calendar,
        })
        self.client = self.app.test_client()
        self.login("admin@estateiq.com", "Admin@123")
        leads = [l for l in self.client.get("/api/leads").get_json() if not l["doNotContact"] and not l["status"].startswith("Closed")]
        self.lead_a = leads[0]
        # Give lead_b the same agent so agent-slot collisions are tested cleanly.
        self.lead_b = leads[1]
        if self.lead_b["agentId"] != self.lead_a["agentId"]:
            self.client.patch(f"/api/leads/{self.lead_b['id']}", json={"agentId": self.lead_a["agentId"]})
            self.lead_b["agentId"] = self.lead_a["agentId"]
        self.prop = self.client.post("/api/properties", json={
            "title": "DHA Phase 6 Viewing House",
            "location": "DHA Phase 6",
            "propertyType": "House",
            "purpose": "Buy",
            "price": 25_000_000,
            "size": 10,
            "bedrooms": 4,
            "status": "Available",
        }).get_json()

    def login(self, email, password):
        res = self.client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(res.status_code, 200, res.get_data(as_text=True))

    def _offer(self, lead_id, text="Tomorrow at 4", *, now="2026-12-25T06:00:00+00:00", tz="Asia/Karachi", prop_id=None):
        payload = {"text": text, "timezone": tz, "now": now}
        if prop_id:
            payload["propertyId"] = prop_id
        res = self.client.post(f"/api/leads/{lead_id}/scheduling/requests", json=payload)
        self.assertEqual(res.status_code, 201, res.get_data(as_text=True))
        return res.get_json()

    def _confirm(self, lead_id, req_id, slot_id, *, confirmed=True, idem=None, now="2026-12-25T06:00:00+00:00"):
        payload = {"slotId": slot_id, "confirmed": confirmed, "now": now}
        if idem:
            payload["idempotencyKey"] = idem
        return self.client.post(f"/api/leads/{lead_id}/scheduling/requests/{req_id}/confirm", json=payload)

    def test_tomorrow_at_4_and_timezone_conversion(self):
        # 2026-12-25 06:00 UTC = 11:00 PKT (UTC+5). "Tomorrow at 4" -> 2026-12-26 16:00 PKT = 11:00 UTC.
        parsed = self.client.post(f"/api/leads/{self.lead_a['id']}/scheduling/parse", json={
            "text": "Can we visit tomorrow at 4?",
            "timezone": "Asia/Karachi",
            "now": "2026-12-25T06:00:00+00:00",
        }).get_json()
        self.assertTrue(parsed["isAppointmentRequest"])
        self.assertFalse(parsed["ambiguous"])
        self.assertEqual(parsed["startsAt"], "2026-12-26T11:00:00.000Z")
        self.assertEqual(parsed["endsAt"], "2026-12-26T12:00:00.000Z")

        # Same phrase in Europe/London (UTC+0 in December) -> 2026-12-26 16:00 UTC.
        lon = self.client.post(f"/api/leads/{self.lead_a['id']}/scheduling/parse", json={
            "text": "Can we visit tomorrow at 4?",
            "timezone": "Europe/London",
            "now": "2026-12-25T06:00:00+00:00",
        }).get_json()
        self.assertEqual(lon["startsAt"], "2026-12-26T16:00:00.000Z")

    def test_ambiguous_dates_require_clarification(self):
        for phrase in ("Can we visit tomorrow?", "Can we visit sometime next week?", "Friday or Saturday works", "Let's meet this afternoon"):
            req = self._offer(self.lead_a["id"], phrase)
            self.assertEqual(req["status"], "PendingClarification", phrase)
            self.assertTrue(req["clarificationPrompt"], phrase)
            self.assertIsNone(req["appointmentId"])

    def test_no_booking_without_confirmation(self):
        req = self._offer(self.lead_a["id"], "Tomorrow at 4")
        # Attempting to confirm with confirmed=False is rejected and creates no appointment.
        res = self._confirm(self.lead_a["id"], req["id"], req["offeredSlots"][0]["id"], confirmed=False)
        self.assertEqual(res.status_code, 400)
        self.assertEqual(self.client.get(f"/api/leads/{self.lead_a['id']}/appointments").get_json(), [])

    def test_two_customers_cannot_reserve_same_slot(self):
        req_a = self._offer(self.lead_a["id"], "Tomorrow at 4", prop_id=self.prop["id"])
        req_b = self._offer(self.lead_b["id"], "Tomorrow at 4", prop_id=self.prop["id"])
        r1 = self._confirm(self.lead_a["id"], req_a["id"], req_a["offeredSlots"][0]["id"])
        self.assertEqual(r1.status_code, 201)
        r2 = self._confirm(self.lead_b["id"], req_b["id"], req_b["offeredSlots"][0]["id"])
        self.assertEqual(r2.status_code, 409)

    def test_conflicting_appointments_and_property_double_booking_rejected(self):
        # Book lead_a on prop at 2026-12-27 10:00Z.
        res1 = self.client.post(f"/api/leads/{self.lead_a['id']}/appointments", json={
            "startsAt": "2026-12-27T10:00:00Z", "minutes": 60, "propertyId": self.prop["id"],
        })
        self.assertEqual(res1.status_code, 201)
        # Reassign lead_c to a different agent and try booking the SAME property at overlapping time -> 409.
        leads = self.client.get("/api/leads").get_json()
        other_agent_lead = next(l for l in leads if l["agentId"] != self.lead_a["agentId"] and not l["doNotContact"] and not l["status"].startswith("Closed"))
        res2 = self.client.post(f"/api/leads/{other_agent_lead['id']}/appointments", json={
            "startsAt": "2026-12-27T10:30:00Z", "minutes": 60, "propertyId": self.prop["id"],
        })
        self.assertEqual(res2.status_code, 409)

    def test_agent_time_blocks_are_respected(self):
        agent_user = next(u for u in self.client.get("/api/users").get_json() if u["id"] == self.lead_a["agentId"])
        self.login(agent_user["email"], "Agent@123")
        # Block 2026-12-26 11:00Z-12:00Z (16:00-17:00 PKT).
        self.assertEqual(self.client.post("/api/agent-blocks", json={"startsAt": "2026-12-26T11:00:00Z", "minutes": 60}).status_code, 200)
        self.login("admin@estateiq.com", "Admin@123")
        req = self._offer(self.lead_a["id"], "Tomorrow at 4")
        # The blocked slot must NOT be offered as available.
        self.assertNotIn("2026-12-26T11:00:00.000Z", [s["startsAt"] for s in req["offeredSlots"]])

    def test_cancellation_releases_slot_and_cancels_reminders(self):
        req = self._offer(self.lead_a["id"], "Tomorrow at 4", prop_id=self.prop["id"])
        booked = self._confirm(self.lead_a["id"], req["id"], req["offeredSlots"][0]["id"]).get_json()
        self.assertTrue(len(booked["reminders"]) >= 1)
        visit = self.client.get(f"/api/leads/{self.lead_a['id']}/appointments").get_json()[0]
        # Cancel appointment.
        c = self.client.patch(f"/api/leads/{self.lead_a['id']}/appointments/{visit['id']}", json={"revision": visit["revision"], "status": "Cancelled"})
        self.assertEqual(c.status_code, 200)
        # Slot is immediately free again for lead_b!
        avail = self.client.get(f"/api/leads/{self.lead_b['id']}/availability", query_string={
            "startsAt": "2026-12-26T11:00:00Z", "minutes": 60, "propertyId": self.prop["id"],
        }).get_json()
        self.assertTrue(avail["available"])
        # Linked reminders and scheduling request are cancelled.
        updated_req = self.client.get(f"/api/leads/{self.lead_a['id']}/scheduling/requests").get_json()[0]
        self.assertEqual(updated_req["status"], "Cancelled")
        self.assertTrue(all(r["status"] == "Cancelled" for r in updated_req["reminders"]))

    def test_rescheduling_updates_linked_records_and_reminders(self):
        req = self._offer(self.lead_a["id"], "Tomorrow at 4", prop_id=self.prop["id"])
        self._confirm(self.lead_a["id"], req["id"], req["offeredSlots"][0]["id"])
        visit = self.client.get(f"/api/leads/{self.lead_a['id']}/appointments").get_json()[0]
        res = self.client.patch(f"/api/leads/{self.lead_a['id']}/appointments/{visit['id']}", json={
            "revision": visit["revision"], "startsAt": "2026-12-28T13:00:00Z", "minutes": 60,
        })
        self.assertEqual(res.status_code, 200)
        updated_req = self.client.get(f"/api/leads/{self.lead_a['id']}/scheduling/requests").get_json()[0]
        self.assertEqual(updated_req["offeredSlots"][0]["startsAt"], "2026-12-28T13:00:00.000Z")
        self.assertTrue(any(r["status"] == "Pending" for r in updated_req["reminders"]))
        self.assertTrue(any(s["action"] == "update" and s["status"] == "Synced" for s in updated_req["calendarSync"]))

    def test_duplicate_confirmation_creates_one_appointment(self):
        req = self._offer(self.lead_a["id"], "Tomorrow at 4")
        slot_id = req["offeredSlots"][0]["id"]
        r1 = self._confirm(self.lead_a["id"], req["id"], slot_id, idem="confirm-key-1")
        r2 = self._confirm(self.lead_a["id"], req["id"], slot_id, idem="confirm-key-1")
        self.assertEqual(r1.status_code, 201)
        self.assertEqual(r2.status_code, 200)
        self.assertTrue(r2.get_json()["idempotent"])
        self.assertEqual(r1.get_json()["appointmentId"], r2.get_json()["appointmentId"])
        self.assertEqual(len(self.client.get(f"/api/leads/{self.lead_a['id']}/appointments").get_json()), 1)

    def test_calendar_provider_failure_preserves_crm_consistency(self):
        self.calendar.fail = True
        req = self._offer(self.lead_a["id"], "Tomorrow at 4")
        res = self._confirm(self.lead_a["id"], req["id"], req["offeredSlots"][0]["id"])
        self.assertEqual(res.status_code, 201)
        payload = res.get_json()
        self.assertEqual(payload["status"], "Confirmed")
        self.assertEqual(payload["calendarSync"][0]["status"], "Failed")
        visit = self.client.get(f"/api/leads/{self.lead_a['id']}/appointments").get_json()[0]
        self.assertEqual(visit["status"], "Scheduled")
        self.assertEqual(visit["calendarStatus"], "Failed")

    def test_inbound_webhook_and_no_show_recovery_and_reminders(self):
        # Set phone on lead_a for webhook matching.
        self.client.patch(f"/api/leads/{self.lead_a['id']}", json={"phone": "+923005551234"})
        body = json.dumps({
            "provider": "mock",
            "providerMessageId": "in_sched_1",
            "status": "Received",
            "channel": "WhatsApp",
            "sender": "+923005551234",
            "body": "Hi, can I schedule a site visit tomorrow at 5pm?",
        }).encode()
        import time
        ts = str(int(time.time()))
        sig = hmac.new(b"sched-secret", ts.encode() + b"." + body, hashlib.sha256).hexdigest()
        wh = self.client.post(
            "/api/webhooks/provider",
            data=body,
            content_type="application/json",
            headers={"X-EstateIQ-Timestamp": ts, "X-EstateIQ-Signature": sig},
        )
        self.assertEqual(wh.status_code, 200)
        reqs = self.client.get(f"/api/leads/{self.lead_a['id']}/scheduling/requests").get_json()
        self.assertEqual(len(reqs), 1)
        self.assertEqual(reqs[0]["status"], "SlotsOffered")
        # Not auto-booked!
        self.assertEqual(self.client.get(f"/api/leads/{self.lead_a['id']}/appointments").get_json(), [])

        # Confirm, process due reminder, then mark no-show.
        booked = self._confirm(self.lead_a["id"], reqs[0]["id"], reqs[0]["offeredSlots"][0]["id"]).get_json()
        proc = self.client.post("/api/scheduling/reminders/process", json={"now": "2099-01-01T00:00:00Z"}).get_json()
        self.assertGreaterEqual(proc["queued"], 1)
        self.assertEqual(proc["sent"], 0)
        ns = self.client.post(f"/api/leads/{self.lead_a['id']}/appointments/{booked['appointmentId']}/no-show", json={"note": "Did not answer"}).get_json()
        self.assertEqual(ns["status"], "NoShow")
        self.assertGreaterEqual(len(ns["suggestedSlots"]), 1)

    def test_upgrade_v14_to_v15_adds_scheduling_tables(self):
        with closing(sqlite3.connect(self.db_path)) as db:
            for tbl in ("calendar_sync_events", "appointment_reminders", "scheduling_requests"):
                db.execute(f"DROP TABLE {tbl}")
            db.execute("DELETE FROM schema_migrations WHERE version >= 15")
            db.execute("INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES (14,'2026-12-01T00:00:00.000Z')")
            db.commit()
        initialize_database(self.app)
        with closing(sqlite3.connect(self.db_path)) as db:
            versions = [r[0] for r in db.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()]
            self.assertIn(SCHEMA_VERSION, versions)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM scheduling_requests").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
