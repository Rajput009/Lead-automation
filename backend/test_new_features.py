"""Regression tests for property matching, Booking, public inquiry, team, notifications."""
from __future__ import annotations

import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .app import create_app
from .matching import match_properties, score_property


class MatchingUnitTests(unittest.TestCase):
    def test_flat_and_apartment_are_distinct_and_real_zero_price_is_valid(self) -> None:
        lead = {"location": "Chakwal City", "propertyType": "Flat", "budgetMin": 0, "budgetMax": 1_000_000}
        base = {"id": "p", "location": "Chakwal City", "propertyType": "Flat", "price": 500_000, "status": "Available"}
        self.assertEqual(match_properties(lead, [base])["status"], "exact_match")
        apartment = match_properties(lead, [{**base, "propertyType": "Apartment"}])
        self.assertNotEqual(apartment["matches"][0]["matchScore"], 100)
        zero = match_properties(lead, [{**base, "price": 0}], limit=1)["matches"][0]
        self.assertEqual(zero["matchScore"], 100)
        invalid = match_properties(lead, [{**base, "price": -1}], limit=1)["matches"][0]
        self.assertIn("Property price is outside budget", invalid["unmetRequirements"])

    def test_invalid_price_sources_never_earn_budget_but_real_zero_does(self) -> None:
        lead = {"location": "Chakwal City", "propertyType": "House", "budgetMin": 0, "budgetMax": 1_000_000}
        base = {"id": "p", "location": "Chakwal City", "propertyType": "House", "status": "Available"}
        invalid = [False, None, "", "   ", [], {}, "not-a-number", "-1", -1, float("nan"), float("inf"), float("-inf")]
        for price in invalid:
            with self.subTest(price=price):
                result = match_properties(lead, [{**base, "price": price}], limit=1)
                match = result["matches"][0]
                self.assertNotIn("Price is within budget", match["matchingReasons"])
        zero = match_properties(lead, [{**base, "price": 0}], limit=1)["matches"][0]
        self.assertIn("Price is within budget", zero["matchingReasons"])
        self.assertEqual(zero["matchScore"], 100)

    def test_exact_alternative_no_match_and_available_only(self) -> None:
        lead = {
            "location": "Chakwal City", "propertyType": "House", "budgetMin": 18_000_000, "budgetMax": 25_000_000,
            "requiredSize": 1000, "requiredBedrooms": 4,
        }
        prop = {
            "id": "p1", "propertyTitle": "Family House", "location": "Chakwal City", "propertyType": "House",
            "price": 24_000_000, "size": 1200, "bedrooms": 4, "status": "Available",
        }
        result = match_properties(lead, [prop])
        self.assertEqual(result["status"], "exact_match")
        self.assertEqual(result["matches"][0]["matchScore"], 100)
        self.assertEqual(score_property(lead, {**prop, "price": 30_000_000})["matchType"], "alternative")

        sold = match_properties(lead, [{**prop, "status": "Sold"}])
        self.assertEqual(sold["status"], "no_match")
        reserved = match_properties(lead, [{**prop, "status": "Reserved"}])
        self.assertEqual(reserved["status"], "no_match")

    def test_optional_size_requirements_are_not_penalized_when_absent(self) -> None:
        lead = {"location": "Chakwal City", "propertyType": "House", "budgetMin": 1, "budgetMax": 30_000_000}
        prop = {"id": "p1", "propertyTitle": "House", "location": "Chakwal City", "propertyType": "House", "price": 20_000_000, "status": "Available"}
        self.assertEqual(match_properties(lead, [prop])["status"], "exact_match")

    def test_ranking_and_stable_ties(self) -> None:
        lead = {"location": "Chakwal City", "propertyType": "House", "budgetMax": 30_000_000}
        properties = [
            {"id": "b", "propertyTitle": "Beta", "location": "Elsewhere", "propertyType": "House", "price": 20_000_000, "status": "Available"},
            {"id": "a", "propertyTitle": "Alpha", "location": "Chakwal City", "propertyType": "House", "price": 20_000_000, "status": "Available"},
        ]
        result = match_properties(lead, properties)
        self.assertEqual(result["matches"][0]["propertyId"], "a")


class NewFeatureIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "features.sqlite3"
        os.environ["ESTATEIQ_DEMO_RESET"] = "1"
        self.app = create_app({"DATABASE": str(self.db_path), "TESTING": True, "DEMO_RESET_ENABLED": True})
        self.client = self.app.test_client()
        self.admin = self._auth("admin@estateiq.com", "Admin@123")
        self.agent = self._auth("ayesha@estateiq.com", "Agent@123")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _auth(self, email: str, password: str) -> dict[str, str]:
        response = self.client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        # Drop the HttpOnly login cookie so header-less requests stay unauthenticated.
        self.client.delete_cookie("estateiq_session", path="/")
        return {"Authorization": "Bearer " + response.get_json()["token"]}

    def _property_payload(self, **overrides):
        payload = {
            "propertyTitle": "Matching House", "location": "Chakwal City", "propertyType": "House", "purpose": "Buy",
            "price": 24_000_000, "size": 1200, "sizeUnit": "sqft", "bedrooms": 4, "features": ["Parking"],
            "status": "Available", "imageUrl": "", **overrides,
        }
        return payload

    def _lead_payload(self, **overrides):
        payload = {
            "name": "Matching Customer", "email": "matching@example.com", "phone": "", "source": "Website",
            "propertyType": "House", "propertyTitle": "House in Chakwal", "location": "Chakwal City",
            "budgetMin": 18_000_000, "budgetMax": 25_000_000, "purpose": "Buy", "timeline": "1-3 Months",
            "status": "Qualified", "requiredSize": 1000, "requiredBedrooms": 4, "financingReadiness": "Bank Approved",
            "preferredContactTime": "Evenings", **overrides,
        }
        return payload

    def test_property_matching_booking_payment_links_and_deal_completion(self) -> None:
        prop_resp = self.client.post("/api/properties", json=self._property_payload(), headers=self.admin)
        self.assertEqual(prop_resp.status_code, 201, prop_resp.get_data(as_text=True))
        prop = prop_resp.get_json()
        self.assertEqual(prop["status"], "Available")
        self.assertEqual(prop["propertyType"], "House")

        lead_resp = self.client.post("/api/leads", json=self._lead_payload(agentId="u_ayesha"), headers=self.admin)
        self.assertEqual(lead_resp.status_code, 201, lead_resp.get_data(as_text=True))
        lead = lead_resp.get_json()
        self.assertEqual(lead["requiredSize"], 1000)
        self.assertEqual(lead["requiredBedrooms"], 4)
        self.assertEqual(lead["financingReadiness"], "Bank Approved")
        self.assertEqual(lead["preferredContactTime"], "Evenings")

        matches_resp = self.client.get(f"/api/leads/{lead['id']}/matches", headers=self.agent)
        self.assertEqual(matches_resp.status_code, 200, matches_resp.get_data(as_text=True))
        matches = matches_resp.get_json()
        self.assertEqual(matches["status"], "exact_match", matches)
        match = matches["matches"][0]
        self.assertEqual(match["propertyId"], prop["id"])
        self.assertEqual(match["matchScore"], 100)

        select_resp = self.client.post(
            f"/api/leads/{lead['id']}/matches/{prop['id']}/select", json={"agreedPrice": 24_000_000}, headers=self.agent
        )
        self.assertEqual(select_resp.status_code, 201, select_resp.get_data(as_text=True))
        deal = select_resp.get_json()
        self.assertEqual(deal["stage"], "Booking")
        self.assertEqual(deal["propertyId"], prop["id"])

        updated_prop = self.client.get(f"/api/properties/{prop['id']}", headers=self.agent).get_json()
        self.assertEqual(updated_prop["status"], "Reserved")
        updated_lead = self.client.get(f"/api/leads/{lead['id']}", headers=self.agent).get_json()
        self.assertEqual(updated_lead["status"], "Booking")

        plan_resp = self.client.post(
            "/api/installments/plans",
            json={"leadId": lead["id"], "totalAmount": 24_000_000, "downPayment": 4_800_000, "installmentsCount": 4, "frequency": "Monthly", "startDate": "2027-01-15"},
            headers=self.agent,
        )
        self.assertEqual(plan_resp.status_code, 201, plan_resp.get_data(as_text=True))
        plan = plan_resp.get_json()
        self.assertEqual(plan["propertyId"], prop["id"])
        self.assertEqual(plan["dealId"], deal["id"])

        payment_resp = self.client.post(
            "/api/payments", json={"installmentId": plan["id"] + "_i0", "amount": 1000, "method": "Cash"},
            headers={**self.agent, "Idempotency-Key": "new-feature-payment-1"},
        )
        # Down-payment ids are generated with _i0 only when down_payment > 0; find the actual first installment if needed.
        if payment_resp.status_code != 201:
            installments = self.client.get(f"/api/installments?planId={plan['id']}", headers=self.agent).get_json()
            payment_resp = self.client.post(
                "/api/payments", json={"installmentId": installments[0]["id"], "amount": 1000, "method": "Cash"},
                headers={**self.agent, "Idempotency-Key": "new-feature-payment-1"},
            )
        self.assertEqual(payment_resp.status_code, 201, payment_resp.get_data(as_text=True))
        payment = payment_resp.get_json()["payment"]
        self.assertEqual(payment["propertyId"], prop["id"])
        self.assertEqual(payment["dealId"], deal["id"])

        close_resp = self.client.patch(f"/api/deals/{deal['id']}", json={"stage": "Closed Won"}, headers=self.admin)
        self.assertEqual(close_resp.status_code, 200, close_resp.get_data(as_text=True))
        sold = self.client.get(f"/api/properties/{prop['id']}", headers=self.admin).get_json()
        self.assertEqual(sold["status"], "Sold")

    def test_deal_lead_property_sync_conflicts_and_delete_release(self) -> None:
        prop = self.client.post("/api/properties", json=self._property_payload(), headers=self.admin).get_json()
        lead = self.client.post("/api/leads", json=self._lead_payload(agentId="u_ayesha"), headers=self.admin).get_json()
        created = self.client.post(
            "/api/deals", json={"leadId": lead["id"], "propertyId": prop["id"], "agreedPrice": prop["price"]}, headers=self.agent
        )
        self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
        deal = created.get_json()
        self.assertEqual(deal["stage"], "Booking")

        changed = self.client.patch(f"/api/leads/{lead['id']}", json={"status": "Closed Won"}, headers=self.agent)
        self.assertEqual(changed.status_code, 200, changed.get_data(as_text=True))
        self.assertEqual(changed.get_json()["status"], "Closed Won")
        deals = self.client.get("/api/deals", headers=self.admin).get_json()
        self.assertEqual(next(x for x in deals if x["id"] == deal["id"])["stage"], "Closed Won")
        self.assertEqual(self.client.get(f"/api/properties/{prop['id']}", headers=self.admin).get_json()["status"], "Sold")

        # Reopen this Deal, then prove another lead cannot take the property or reopen this one past its owner.
        reopened = self.client.patch(f"/api/deals/{deal['id']}", json={"stage": "Closed Lost"}, headers=self.admin)
        self.assertEqual(reopened.status_code, 200, reopened.get_data(as_text=True))
        other = self.client.post("/api/leads", json=self._lead_payload(agentId="u_ayesha", name="Other", email="other@example.com"), headers=self.admin).get_json()
        second_booking = self.client.post("/api/deals", json={"leadId": other["id"], "propertyId": prop["id"]}, headers=self.agent)
        self.assertEqual(second_booking.status_code, 201, second_booking.get_data(as_text=True))
        second = second_booking.get_json()
        blocked = self.client.patch(f"/api/deals/{deal['id']}", json={"stage": "Closed Won"}, headers=self.admin)
        self.assertEqual(blocked.status_code, 409)
        deals = self.client.get("/api/deals", headers=self.admin).get_json()
        self.assertEqual(next(x for x in deals if x["id"] == deal["id"])["stage"], "Closed Lost")
        self.assertEqual(next(x for x in deals if x["id"] == second["id"])["stage"], "Booking")
        self.assertEqual(self.client.get(f"/api/properties/{prop['id']}", headers=self.admin).get_json()["status"], "Reserved")

        # Remove the conflicting Deal-only lead; then this Deal-only lead can be removed and inventory released.
        self.assertEqual(self.client.delete(f"/api/leads/{other['id']}", headers=self.agent).status_code, 200)
        self.assertEqual(self.client.get(f"/api/properties/{prop['id']}", headers=self.admin).get_json()["status"], "Available")
        self.assertEqual(self.client.delete(f"/api/leads/{lead['id']}", headers=self.agent).status_code, 200)
        self.assertEqual(self.client.get(f"/api/properties/{prop['id']}", headers=self.admin).get_json()["status"], "Available")

    def test_sold_lead_cannot_be_deleted_or_release_property(self) -> None:
        prop = self.client.post("/api/properties", json=self._property_payload(), headers=self.admin).get_json()
        lead = self.client.post("/api/leads", json=self._lead_payload(agentId="u_ayesha"), headers=self.admin).get_json()
        created = self.client.post(
            "/api/deals", json={"leadId": lead["id"], "propertyId": prop["id"]}, headers=self.agent
        )
        self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
        deal = created.get_json()
        closed = self.client.patch(f"/api/deals/{deal['id']}", json={"stage": "Closed Won"}, headers=self.admin)
        self.assertEqual(closed.status_code, 200, closed.get_data(as_text=True))

        deleted = self.client.delete(f"/api/leads/{lead['id']}", headers=self.agent)
        self.assertEqual(deleted.status_code, 409, deleted.get_data(as_text=True))
        self.assertEqual(self.client.get(f"/api/properties/{prop['id']}", headers=self.admin).get_json()["status"], "Sold")
        self.assertEqual(self.client.get("/api/deals", headers=self.admin).get_json()[0]["stage"], "Closed Won")

    def test_concurrent_property_patches_do_not_lose_disjoint_fields(self) -> None:
        prop = self.client.post("/api/properties", json=self._property_payload(), headers=self.admin).get_json()
        token = self.admin["Authorization"]
        barrier = threading.Barrier(2)

        def patch(payload: dict):
            client = self.app.test_client()
            barrier.wait(timeout=5)
            response = client.patch(f"/api/properties/{prop['id']}", json=payload, headers=self.admin)
            return response.status_code, response.get_json()

        # Reuse only the already-created admin token; each request has its own client and transaction.
        self.assertEqual(token, self.admin["Authorization"])
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(patch, {"location": "Concurrent location"})
            second = pool.submit(patch, {"price": 25_000_000})
            results = [first.result(timeout=15), second.result(timeout=15)]
        self.assertTrue(all(code == 200 for code, _ in results), results)
        saved = self.client.get(f"/api/properties/{prop['id']}", headers=self.admin).get_json()
        self.assertEqual(saved["location"], "Concurrent location")
        self.assertEqual(saved["price"], 25_000_000)
        self.assertEqual(saved["propertyTitle"], prop["propertyTitle"])

    def test_lead_with_deal_rejects_invalid_stage_atomically(self) -> None:
        prop = self.client.post("/api/properties", json=self._property_payload(), headers=self.admin).get_json()
        lead = self.client.post("/api/leads", json=self._lead_payload(agentId="u_ayesha"), headers=self.admin).get_json()
        self.client.post("/api/deals", json={"leadId": lead["id"], "propertyId": prop["id"]}, headers=self.agent)
        rejected = self.client.patch(f"/api/leads/{lead['id']}", json={"name": "Must not persist", "status": "Contacted"}, headers=self.agent)
        self.assertEqual(rejected.status_code, 409)
        saved = self.client.get(f"/api/leads/{lead['id']}", headers=self.agent).get_json()
        self.assertEqual(saved["status"], "Booking")
        self.assertEqual(saved["name"], "Matching Customer")

    def test_public_inquiry_requirements_and_no_agent_account_creation(self) -> None:
        inquiry = {
            "name": "Public Customer", "phone": "+92 300 1234567", "email": "public@example.com", "propertyType": "Flat",
            "location": "Chakwal City", "budgetMin": 10_000_000, "budgetMax": 20_000_000, "purpose": "Buy",
            "timeline": "1-3 Months", "requiredSize": 1000, "requiredBedrooms": 3, "financingReadiness": "Financing Required",
            "preferredContactTime": "Weekends", "notes": "Public inquiry", "consent": True,
        }
        response = self.client.post("/api/inquiries", json=inquiry)
        self.assertEqual(response.status_code, 201, response.get_data(as_text=True))
        lead_id = response.get_json()["id"]
        created = self.client.get(f"/api/leads/{lead_id}", headers=self.admin).get_json()
        self.assertEqual(created["source"], "Website")
        self.assertEqual(created["propertyType"], "Flat")
        self.assertEqual(created["requiredSize"], 1000)
        self.assertEqual(created["requiredBedrooms"], 3)
        self.assertEqual(created["outcome"], "Pending Response")

        # Consent is mandatory; no separate customer account type is created.
        rejected = self.client.post("/api/inquiries", json={**inquiry, "consent": False})
        self.assertEqual(rejected.status_code, 400)

    def test_team_create_update_deactivate_and_last_admin_protection(self) -> None:
        created = self.client.post(
            "/api/team", json={"name": "New Agent", "email": "new.agent@example.com", "password": "Agent@1234", "role": "agent"},
            headers=self.admin,
        )
        self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
        member = created.get_json()
        updated = self.client.patch(f"/api/team/{member['id']}", json={"title": "Senior Sales Agent", "active": True}, headers=self.admin)
        self.assertEqual(updated.status_code, 200, updated.get_data(as_text=True))
        self.assertEqual(updated.get_json()["title"], "Senior Sales Agent")

        team = self.client.get("/api/team", headers=self.admin).get_json()
        admins = [x for x in team if x["role"] == "admin" and x["active"]]
        self.assertGreaterEqual(len(admins), 1)
        blocked = self.client.patch("/api/team/u_admin", json={"active": False}, headers=self.admin)
        if len(admins) == 1:
            self.assertEqual(blocked.status_code, 409)

    def test_in_app_notifications_and_customer_response(self) -> None:
        lead = self.client.post("/api/leads", json=self._lead_payload(agentId="u_ayesha"), headers=self.admin).get_json()
        created = self.client.post(
            "/api/followups", json={"leadId": lead["id"], "type": "Call", "dueAt": "2020-01-01T10:00:00+05:00"},
            headers=self.agent,
        ).get_json()
        complete = self.client.patch(
            f"/api/followups/{created['id']}/complete",
            json={"outcome": "Connected", "customerResponse": "Interested"}, headers=self.agent,
        )
        self.assertEqual(complete.status_code, 200, complete.get_data(as_text=True))
        self.assertEqual(complete.get_json()["customerResponse"], "Interested")
        disposition = self.client.get(f"/api/leads/{lead['id']}", headers=self.agent).get_json()
        self.assertEqual(disposition["outcome"], "Interested")

        reminder = self.client.post(
            "/api/followups", json={"leadId": lead["id"], "type": "Call", "dueAt": "2020-01-01T10:00:00+05:00"},
            headers=self.agent,
        ).get_json()
        self.assertTrue(reminder["id"])
        second_complete = self.client.patch(
            f"/api/followups/{reminder['id']}/complete",
            json={"outcome": "Connected", "customerResponse": "Requested Alternatives"}, headers=self.agent,
        )
        self.assertEqual(second_complete.status_code, 200, second_complete.get_data(as_text=True))
        self.assertEqual(second_complete.get_json()["customerResponse"], "Requested Alternatives")
        disposition = self.client.get(f"/api/leads/{lead['id']}", headers=self.agent).get_json()
        self.assertEqual(disposition["outcome"], "Pending Response")
        notification_reminder = self.client.post(
            "/api/followups", json={"leadId": lead["id"], "type": "Call", "dueAt": "2020-01-01T10:00:00+05:00"},
            headers=self.agent,
        ).get_json()
        self.assertTrue(notification_reminder["id"])

        notifications = self.client.get("/api/notifications", headers=self.agent)
        self.assertEqual(notifications.status_code, 200, notifications.get_data(as_text=True))
        items = notifications.get_json()["items"]
        self.assertTrue(any(item["leadId"] == lead["id"] for item in items))
        notification_id = next(item["id"] for item in items if item["leadId"] == lead["id"])
        read = self.client.patch(f"/api/notifications/{notification_id}/read", json={}, headers=self.agent)
        self.assertEqual(read.status_code, 200, read.get_data(as_text=True))
        self.assertFalse(read.get_json()["unread"])


if __name__ == "__main__":
    unittest.main()
