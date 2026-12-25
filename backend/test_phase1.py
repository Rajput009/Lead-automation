"""Phase 1 CRM foundation tests: pipeline, tasks, communications, consent, tags,
campaigns, automation storage and SLA policies."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from .app import create_app


class Phase1TestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "phase1.sqlite3"
        os.environ["ESTATEIQ_DEMO_RESET"] = "1"
        self.app = create_app({"DATABASE": str(self.db_path), "TESTING": True, "DEMO_RESET_ENABLED": True})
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

    def _first_lead(self, headers: dict[str, str]) -> dict:
        resp = self.client.get("/api/leads?page=1&pageSize=5", headers=headers)
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        items = resp.get_json()["items"]
        self.assertTrue(items)
        return items[0]

    # ------------------------------------------------------------------
    # Migration seeds & bootstrap
    # ------------------------------------------------------------------

    def test_migration_seeds_default_pipeline_sla_tags_and_rules(self) -> None:
        resp = self.client.get("/api/pipeline/stages", headers=self.admin)
        self.assertEqual(resp.status_code, 200)
        names = [s["name"] for s in resp.get_json()]
        self.assertEqual(
            names,
            ["New", "Contacted", "Qualified", "Site Visit", "Negotiation", "Booking", "Closed Won", "Closed Lost"],
        )
        sla = self.client.get("/api/sla/policies", headers=self.admin)
        self.assertEqual(sla.status_code, 200)
        self.assertEqual(sla.get_json()[0]["name"], "Default SLA")
        tags = self.client.get("/api/tags", headers=self.admin)
        self.assertEqual(tags.status_code, 200)
        self.assertGreaterEqual(len(tags.get_json()), 4)
        rules = self.client.get("/api/automation/rules", headers=self.admin)
        self.assertEqual(rules.status_code, 200)
        self.assertEqual(len(rules.get_json()), 4)
        self.assertTrue(all(not r["isActive"] for r in rules.get_json()))
        self.assertTrue(all(r["executionEnabled"] is False for r in rules.get_json()))

    def test_bootstrap_returns_crm_config_and_task_counts(self) -> None:
        resp = self.client.get("/api/bootstrap", headers=self.admin)
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        crm = data["crm"]
        self.assertEqual(crm["stageNames"][0], "New")
        self.assertTrue(crm["tags"])
        self.assertTrue(crm["campaigns"] or True)  # list may be empty; key must exist
        self.assertEqual(crm["sla"]["name"], "Default SLA")
        self.assertIn("preferredChannels", crm["options"])
        self.assertIn("open", data["taskCounts"])

    # ------------------------------------------------------------------
    # Pipeline settings
    # ------------------------------------------------------------------

    def test_stage_create_rename_moves_leads_and_agent_forbidden(self) -> None:
        created = self.client.post(
            "/api/pipeline/stages", json={"name": "Site Visit Booked", "position": 5, "color": "#112233"},
            headers=self.admin,
        )
        self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
        stage_id = created.get_json()["id"]

        # Agent cannot manage stages.
        forbidden = self.client.post("/api/pipeline/stages", json={"name": "Hacker"}, headers=self.agent)
        self.assertEqual(forbidden.status_code, 403)

        # Rename an existing stage and confirm leads follow it.
        stages = self.client.get("/api/pipeline/stages", headers=self.admin).get_json()
        qualified = next(s for s in stages if s["name"] == "Qualified")
        renamed = self.client.patch(
            f"/api/pipeline/stages/{qualified['id']}", json={"name": "Qualified v2"}, headers=self.admin
        )
        self.assertEqual(renamed.status_code, 200, renamed.get_data(as_text=True))
        leads = self.client.get("/api/leads?status=Qualified v2&page=1", headers=self.admin).get_json()
        self.assertGreater(leads["pagination"]["totalItems"], 0)

        # New stage validates against lead stage updates too.
        lead = self._first_lead(self.admin)
        patched = self.client.patch(f"/api/leads/{lead['id']}", json={"status": "Site Visit Booked"}, headers=self.admin)
        self.assertEqual(patched.status_code, 200, patched.get_data(as_text=True))
        self.assertEqual(patched.get_json()["status"], "Site Visit Booked")

        # Deactivating a stage with leads is blocked.
        blocked = self.client.patch(
            f"/api/pipeline/stages/{stage_id}", json={"isActive": False}, headers=self.admin
        )
        self.assertEqual(blocked.status_code, 409)
        # Deleting a stage that holds leads is blocked too.
        used_delete = self.client.delete(f"/api/pipeline/stages/{stage_id}", headers=self.admin)
        self.assertEqual(used_delete.status_code, 409)
        # Move the lead back out, then the empty stage can be deleted.
        moved_back = self.client.patch(
            f"/api/leads/{lead['id']}", json={"status": "New"}, headers=self.admin
        )
        self.assertEqual(moved_back.status_code, 200)
        deleted = self.client.delete(f"/api/pipeline/stages/{stage_id}", headers=self.admin)
        self.assertEqual(deleted.status_code, 200)

    def test_reorder_stages_requires_exact_id_set(self) -> None:
        stages = self.client.get("/api/pipeline/stages", headers=self.admin).get_json()
        order = [s["id"] for s in reversed(stages)]
        resp = self.client.post("/api/pipeline/stages/reorder", json={"order": order}, headers=self.admin)
        self.assertEqual(resp.status_code, 200)
        positions = [s["position"] for s in resp.get_json()]
        self.assertEqual(positions, list(range(1, len(stages) + 1)))
        bad = self.client.post("/api/pipeline/stages/reorder", json={"order": order[:-1]}, headers=self.admin)
        self.assertEqual(bad.status_code, 400)

    # ------------------------------------------------------------------
    # Tasks
    # ------------------------------------------------------------------

    def test_task_lifecycle_and_agent_scoping(self) -> None:
        lead = self._first_lead(self.admin)
        created = self.client.post(
            "/api/tasks",
            json={"leadId": lead["id"], "title": "Send brochure", "type": "Document", "priority": "High",
                  "dueAt": "2099-01-01T10:00:00Z", "notes": "Phase 1 task"},
            headers=self.admin,
        )
        self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
        task = created.get_json()
        self.assertEqual(task["status"], "Pending")
        self.assertEqual(task["agentId"], lead["agentId"])

        updated = self.client.patch(
            f"/api/tasks/{task['id']}", json={"priority": "Urgent", "status": "InProgress"}, headers=self.admin
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.get_json()["priority"], "Urgent")

        completed = self.client.patch(f"/api/tasks/{task['id']}/complete", headers=self.admin)
        self.assertEqual(completed.status_code, 200)
        self.assertEqual(completed.get_json()["status"], "Completed")
        self.assertIsNotNone(completed.get_json()["completedAt"])

        # Filter by status works.
        listed = self.client.get("/api/tasks?status=Completed&page=1", headers=self.admin).get_json()
        self.assertTrue(any(t["id"] == task["id"] for t in listed["items"]))

        # An agent only sees tasks on leads they own.
        agent_lead = None
        page = self.client.get("/api/leads?page=1&pageSize=100", headers=self.agent).get_json()
        if page["items"]:
            agent_lead = page["items"][0]
        if agent_lead:
            agent_tasks = self.client.get("/api/tasks", headers=self.agent).get_json()
            self.assertTrue(all(t["leadId"] != lead["id"] or lead["agentId"] == "u_ayesha"
                                for t in agent_tasks))
            # Agent cannot complete someone else's task.
            if lead["agentId"] != "u_ayesha":
                forbidden = self.client.patch(f"/api/tasks/{task['id']}/complete", headers=self.agent)
                self.assertEqual(forbidden.status_code, 404)

        deleted = self.client.delete(f"/api/tasks/{task['id']}", headers=self.admin)
        self.assertEqual(deleted.status_code, 200)

    # ------------------------------------------------------------------
    # Communications + consent + DNC
    # ------------------------------------------------------------------

    def test_communication_draft_sent_requires_consent_and_dnc_blocks(self) -> None:
        lead = self._first_lead(self.admin)
        lead_id = lead["id"]

        # Draft is allowed with no consent recorded.
        draft = self.client.post(
            f"/api/leads/{lead_id}/communications",
            json={"channel": "WhatsApp", "direction": "Outbound", "status": "Draft", "body": "Hello"},
            headers=self.admin,
        )
        self.assertEqual(draft.status_code, 201, draft.get_data(as_text=True))

        # Marking Sent without consent is refused.
        no_consent = self.client.post(
            f"/api/leads/{lead_id}/communications",
            json={"channel": "WhatsApp", "direction": "Outbound", "status": "Sent", "body": "Hello"},
            headers=self.admin,
        )
        self.assertEqual(no_consent.status_code, 403)
        self.assertIn("consent", no_consent.get_json()["message"].lower())

        # Record consent, then Sent succeeds and stamps last_outbound_at.
        consent = self.client.post(
            f"/api/leads/{lead_id}/consents", json={"channel": "WhatsApp", "status": "Granted", "source": "Call"},
            headers=self.admin,
        )
        self.assertEqual(consent.status_code, 201)
        sent = self.client.post(
            f"/api/leads/{lead_id}/communications",
            json={"channel": "WhatsApp", "direction": "Outbound", "status": "Sent", "body": "Hello"},
            headers=self.admin,
        )
        self.assertEqual(sent.status_code, 201, sent.get_data(as_text=True))
        lead_after = self.client.get(f"/api/leads/{lead_id}", headers=self.admin).get_json()
        self.assertIsNotNone(lead_after["lastOutboundAt"])

        # Opt-out flips the DNC flag.
        optout = self.client.post(
            f"/api/leads/{lead_id}/consents", json={"channel": "WhatsApp", "status": "OptedOut"}, headers=self.admin
        )
        self.assertEqual(optout.status_code, 201)
        dnc_lead = self.client.get(f"/api/leads/{lead_id}", headers=self.admin).get_json()
        self.assertTrue(dnc_lead["doNotContact"])

        # DNC blocks new outbound records and drafts entirely.
        blocked = self.client.post(
            f"/api/leads/{lead_id}/communications",
            json={"channel": "SMS", "direction": "Outbound", "status": "Draft", "body": "x"},
            headers=self.admin,
        )
        self.assertEqual(blocked.status_code, 403)
        self.assertIn("Do Not Contact", blocked.get_json()["message"])

        # Inbound logging still works while DNC is set.
        inbound = self.client.post(
            f"/api/leads/{lead_id}/communications",
            json={"channel": "SMS", "direction": "Inbound", "status": "Received", "body": "stop"},
            headers=self.admin,
        )
        self.assertEqual(inbound.status_code, 201)

        # A fresh grant clears DNC.
        regrant = self.client.post(
            f"/api/leads/{lead_id}/consents", json={"channel": "WhatsApp", "status": "Granted"}, headers=self.admin
        )
        self.assertEqual(regrant.status_code, 201)
        cleared = self.client.get(f"/api/leads/{lead_id}", headers=self.admin).get_json()
        self.assertFalse(cleared["doNotContact"])

        # Timeline lists records newest first.
        comms = self.client.get(f"/api/leads/{lead_id}/communications", headers=self.admin).get_json()
        self.assertGreaterEqual(len(comms), 3)

    # ------------------------------------------------------------------
    # Tags, campaigns, lead filters
    # ------------------------------------------------------------------

    def test_tags_attach_detach_and_lead_tag_filter(self) -> None:
        tags = self.client.get("/api/tags", headers=self.admin).get_json()
        tag_id = tags[0]["id"]
        lead = self._first_lead(self.admin)
        attached = self.client.post(f"/api/leads/{lead['id']}/tags", json={"tagId": tag_id}, headers=self.admin)
        self.assertEqual(attached.status_code, 200)
        self.assertTrue(any(t["id"] == tag_id for t in attached.get_json()))
        listed = self.client.get(f"/api/leads/{lead['id']}/tags", headers=self.admin).get_json()
        self.assertTrue(any(t["id"] == tag_id for t in listed))
        filtered_leads = self.client.get(
            f"/api/leads?tagId={tag_id}&page=1", headers=self.admin
        ).get_json()
        self.assertTrue(any(x["id"] == lead["id"] for x in filtered_leads["items"]))
        detached = self.client.delete(f"/api/leads/{lead['id']}/tags/{tag_id}", headers=self.admin)
        self.assertEqual(detached.status_code, 200)
        self.assertFalse(any(t["id"] == tag_id for t in detached.get_json()))

    def test_campaign_admin_only_and_lead_campaign_filter(self) -> None:
        forbidden = self.client.post("/api/campaigns", json={"name": "Agent campaign"}, headers=self.agent)
        self.assertEqual(forbidden.status_code, 403)
        created = self.client.post(
            "/api/campaigns", json={"name": "Spring Push", "source": "Social Media"}, headers=self.admin
        )
        self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
        campaign = created.get_json()
        lead = self._first_lead(self.admin)
        patched = self.client.patch(
            f"/api/leads/{lead['id']}", json={"campaignId": campaign["id"], "priority": "Urgent"},
            headers=self.admin,
        )
        self.assertEqual(patched.status_code, 200)
        by_campaign = self.client.get(
            f"/api/leads?campaignId={campaign['id']}&page=1", headers=self.admin
        ).get_json()
        self.assertTrue(any(x["id"] == lead["id"] for x in by_campaign["items"]))
        by_priority = self.client.get("/api/leads?priority=Urgent&page=1", headers=self.admin).get_json()
        self.assertTrue(any(x["id"] == lead["id"] for x in by_priority["items"]))

    # ------------------------------------------------------------------
    # Automation storage (never executed) + SLA CRUD
    # ------------------------------------------------------------------

    def test_automation_rules_stored_not_executed_and_runs_empty(self) -> None:
        forbidden = self.client.get("/api/automation/rules", headers=self.agent)
        self.assertEqual(forbidden.status_code, 403)
        created = self.client.post(
            "/api/automation/rules",
            json={"name": "New lead nudge", "triggerType": "lead_created",
                  "condition": {"stage": "New"}, "action": {"action": "create_task"}},
            headers=self.admin,
        )
        self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
        payload = created.get_json()
        self.assertFalse(payload["executionEnabled"])
        runs = self.client.get("/api/automation/runs", headers=self.admin)
        self.assertEqual(runs.status_code, 200)
        self.assertEqual(runs.get_json(), [])

    def test_sla_policy_create_and_update(self) -> None:
        created = self.client.post(
            "/api/sla/policies",
            json={"name": "Strict SLA", "firstResponseHours": 2, "followupOverdueHours": 4,
                  "escalateToAdmin": True},
            headers=self.admin,
        )
        self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
        policy = created.get_json()
        updated = self.client.patch(
            f"/api/sla/policies/{policy['id']}", json={"firstResponseHours": 6}, headers=self.admin
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.get_json()["firstResponseHours"], 6)
        duplicate = self.client.post(
            "/api/sla/policies", json={"name": "Strict SLA"}, headers=self.admin
        )
        self.assertEqual(duplicate.status_code, 409)

    def test_task_due_date_is_required_and_preserved(self) -> None:
        lead = self._first_lead(self.admin)
        # tasks.due_at is NOT NULL: creating without a due date is rejected.
        missing = self.client.post(
            "/api/tasks",
            json={"leadId": lead["id"], "title": "No due date", "type": "General"},
            headers=self.admin,
        )
        self.assertEqual(missing.status_code, 400)
        self.assertIn("Due date", missing.get_json()["message"])

        # Garbage is rejected too.
        bad = self.client.post(
            "/api/tasks",
            json={"leadId": lead["id"], "title": "Bad due", "dueAt": "not-a-date"},
            headers=self.admin,
        )
        self.assertEqual(bad.status_code, 400)

        # Valid create succeeds.
        created = self.client.post(
            "/api/tasks",
            json={"leadId": lead["id"], "title": "Dated task", "dueAt": "2099-05-05T10:00:00Z"},
            headers=self.admin,
        )
        self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
        task_id = created.get_json()["id"]
        original_due = created.get_json()["dueAt"]
        self.assertIsNotNone(original_due)

        # A partial PATCH without dueAt keeps the stored value.
        renamed = self.client.patch(f"/api/tasks/{task_id}", json={"title": "Renamed"}, headers=self.admin)
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(renamed.get_json()["dueAt"], original_due)

        # Explicit null cannot clear a NOT NULL column.
        cleared = self.client.patch(f"/api/tasks/{task_id}", json={"dueAt": None}, headers=self.admin)
        self.assertEqual(cleared.status_code, 400)

        self.client.delete(f"/api/tasks/{task_id}", headers=self.admin)

    def test_stage_positions_stay_unique_on_create_and_update(self) -> None:
        def positions():
            rows = self.client.get(
                "/api/pipeline/stages?includeInactive=1", headers=self.admin
            ).get_json()
            return sorted(row["position"] for row in rows), rows

        # Seeded pipeline is uniquely positioned.
        pos, _ = positions()
        self.assertEqual(pos, list(range(1, len(pos) + 1)))

        # Creating at an occupied position inserts into the list and shifts the rest.
        created = self.client.post(
            "/api/pipeline/stages",
            json={"name": "Inserted Stage", "position": 2, "color": "#112233"},
            headers=self.admin,
        )
        self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
        stage_id = created.get_json()["id"]
        self.assertEqual(created.get_json()["position"], 2)
        pos, rows = positions()
        self.assertEqual(pos, list(range(1, len(pos) + 1)), "positions must stay unique and contiguous")
        self.assertTrue(any(r["id"] == stage_id and r["position"] == 2 for r in rows))

        # Moving it to another occupied slot keeps uniqueness (remove-and-insert).
        moved = self.client.patch(
            f"/api/pipeline/stages/{stage_id}", json={"position": 5}, headers=self.admin
        )
        self.assertEqual(moved.status_code, 200, moved.get_data(as_text=True))
        self.assertEqual(moved.get_json()["position"], 5)
        pos, rows = positions()
        self.assertEqual(pos, list(range(1, len(pos) + 1)), "positions must stay unique after a move")

        # Cleanup: the empty test stage can be deleted (delete may leave a gap).
        deleted = self.client.delete(f"/api/pipeline/stages/{stage_id}", headers=self.admin)
        self.assertEqual(deleted.status_code, 200)
        pos, _ = positions()
        self.assertEqual(len(pos), len(set(pos)), "positions must remain unique after delete")

    def test_lead_profile_new_fields_round_trip(self) -> None:
        lead = self._first_lead(self.admin)
        patched = self.client.patch(
            f"/api/leads/{lead['id']}",
            json={"preferredChannel": "WhatsApp", "preferredLanguage": "Urdu",
                  "nextAction": "Send brochure", "doNotContact": True, "priority": "High"},
            headers=self.admin,
        )
        self.assertEqual(patched.status_code, 200, patched.get_data(as_text=True))
        data = patched.get_json()
        self.assertEqual(data["preferredChannel"], "WhatsApp")
        self.assertEqual(data["preferredLanguage"], "Urdu")
        self.assertEqual(data["nextAction"], "Send brochure")
        self.assertTrue(data["doNotContact"])
        self.assertEqual(data["priority"], "High")
        self.assertIsNotNone(data["stageEnteredAt"])
        # Invalid stage still rejected.
        bad = self.client.patch(f"/api/leads/{lead['id']}", json={"status": "Imaginary"}, headers=self.admin)
        self.assertEqual(bad.status_code, 400)


    # ------------------------------------------------------------------
    # Review fixes — contact clocks, configurable pipeline, SLA parity
    # ------------------------------------------------------------------

    def test_drafts_never_move_contact_clocks_and_edits_resync(self) -> None:
        lead = self._first_lead(self.admin)
        lead_id = lead["id"]

        def clocks() -> tuple:
            data = self.client.get(f"/api/leads/{lead_id}", headers=self.admin).get_json()
            return data["lastOutboundAt"], data["lastInboundAt"], data["lastContactAt"]

        draft_stamp = "2099-01-01T00:00:00.000Z"

        # A draft must never move any clock — the SLA first-response query
        # reads last_outbound_at, so a draft would silently stop breaches.
        # (The first recompute may also heal stale seeded clocks, so assert
        # the draft's own stamp never lands rather than exact equality.)
        draft = self.client.post(
            f"/api/leads/{lead_id}/communications",
            json={"channel": "Note", "direction": "Outbound", "status": "Draft",
                  "subject": "Draft", "body": "Unsent", "occurredAt": draft_stamp},
            headers=self.admin,
        )
        self.assertEqual(draft.status_code, 201, draft.get_data(as_text=True))
        out, inbound, contact = clocks()
        self.assertNotEqual(out, draft_stamp)
        self.assertNotEqual(contact, draft_stamp)
        self.assertNotEqual(inbound, draft_stamp)

        # Sending stamps the qualifying outbound time.
        sent_stamp = "2098-06-01T00:00:00.000Z"
        sent = self.client.patch(
            f"/api/communications/{draft.get_json()['id']}",
            json={"status": "Sent", "occurredAt": sent_stamp},
            headers=self.admin,
        )
        self.assertEqual(sent.status_code, 200, sent.get_data(as_text=True))
        out, _, contact = clocks()
        self.assertEqual(out, sent_stamp)
        self.assertEqual(contact, sent_stamp)

        # Reverting to Draft recomputes from history: the stamp disappears.
        reverted = self.client.patch(
            f"/api/communications/{draft.get_json()['id']}",
            json={"status": "Draft"},
            headers=self.admin,
        )
        self.assertEqual(reverted.status_code, 200, reverted.get_data(as_text=True))
        out, _, contact = clocks()
        self.assertNotEqual(out, sent_stamp)
        if out is not None:
            self.assertLess(out, sent_stamp)

        # Deleting the record recomputes too.
        deleted = self.client.delete(
            f"/api/communications/{draft.get_json()['id']}", headers=self.admin
        )
        self.assertEqual(deleted.status_code, 200, deleted.get_data(as_text=True))
        out, _, _ = clocks()
        self.assertNotEqual(out, sent_stamp)

        # Quick-log's completed follow-up stamp survives later record edits.
        quick = self.client.post(
            f"/api/leads/{lead_id}/quick-log",
            json={"channel": "Call", "result": "Interested", "notes": "Callback"},
            headers=self.admin,
        )
        self.assertEqual(quick.status_code, 201, quick.get_data(as_text=True))
        quick_out, _, quick_contact = clocks()
        self.assertIsNotNone(quick_out)
        extra = self.client.post(
            f"/api/leads/{lead_id}/communications",
            json={"channel": "Note", "direction": "Outbound", "status": "Logged",
                  "subject": "Later note", "body": "x", "occurredAt": "2097-01-01T00:00:00.000Z"},
            headers=self.admin,
        )
        self.assertEqual(extra.status_code, 201, extra.get_data(as_text=True))
        self.client.delete(f"/api/communications/{extra.get_json()['id']}", headers=self.admin)
        out, _, contact = clocks()
        self.assertEqual(out, quick_out)
        self.assertIsNotNone(contact)

    def test_default_lead_stage_follows_first_active_stage(self) -> None:
        # Rename the shipped first stage: new leads and public inquiries must
        # land on the configured first ACTIVE stage, never the literal "New".
        stages = self.client.get("/api/pipeline/stages", headers=self.admin).get_json()
        first = stages[0]
        renamed = self.client.patch(
            f"/api/pipeline/stages/{first['id']}", json={"name": "Fresh"}, headers=self.admin
        )
        self.assertEqual(renamed.status_code, 200, renamed.get_data(as_text=True))

        created = self.client.post(
            "/api/leads",
            json={"name": "Default Stage Lead", "email": "defaultstage@example.com",
                  "phone": "+92 300 0000001", "source": "Referral", "propertyType": "House",
                  "location": "Chakwal City", "budgetMin": 1_000_000, "budgetMax": 2_000_000,
                  "purpose": "Buy", "timeline": "3-6 Months"},
            headers=self.admin,
        )
        self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
        self.assertEqual(created.get_json()["status"], "Fresh")

        inquiry = self.client.post(
            "/api/inquiries",
            json={"name": "Public Stage Tester", "phone": "+92 300 1234568",
                  "email": "stagetester@example.com", "propertyType": "Flat",
                  "location": "Chakwal City", "budgetMin": 5_000_000, "budgetMax": 9_000_000,
                  "purpose": "Buy", "timeline": "1-3 Months", "consent": True},
        )
        self.assertEqual(inquiry.status_code, 201, inquiry.get_data(as_text=True))
        lead = self.client.get(
            f"/api/leads/{inquiry.get_json()['id']}", headers=self.admin
        ).get_json()
        self.assertEqual(lead["status"], "Fresh")

    def test_pipeline_requires_at_least_one_active_stage(self) -> None:
        import sqlite3
        from contextlib import closing

        # Park every lead on one stage, then deactivate the rest.
        with closing(sqlite3.connect(self.db_path)) as raw:
            raw.execute("UPDATE leads SET status='Booking'")
            raw.commit()

        stages = self.client.get(
            "/api/pipeline/stages?includeInactive=1", headers=self.admin
        ).get_json()
        for stage in stages:
            if stage["name"] == "Booking":
                continue
            resp = self.client.patch(
                f"/api/pipeline/stages/{stage['id']}", json={"isActive": False},
                headers=self.admin,
            )
            self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))

        booking = next(s for s in stages if s["name"] == "Booking")
        blocked_patch = self.client.patch(
            f"/api/pipeline/stages/{booking['id']}", json={"isActive": False},
            headers=self.admin,
        )
        self.assertEqual(blocked_patch.status_code, 409, blocked_patch.get_data(as_text=True))
        self.assertIn("at least one active stage", blocked_patch.get_data(as_text=True))

        blocked_delete = self.client.delete(
            f"/api/pipeline/stages/{booking['id']}", headers=self.admin
        )
        self.assertEqual(blocked_delete.status_code, 409, blocked_delete.get_data(as_text=True))
        self.assertIn("at least one active stage", blocked_delete.get_data(as_text=True))

        # With another ACTIVE stage present the guard no longer fires;
        # deactivating an empty stage succeeds (occupied stages keep their
        # own separate in-use protection).
        extra = self.client.post(
            "/api/pipeline/stages",
            json={"name": "Overflow", "position": 9, "color": "#112233"},
            headers=self.admin,
        )
        self.assertEqual(extra.status_code, 201, extra.get_data(as_text=True))
        new_stage = next(s for s in stages if s["name"] == "New")
        reactivated = self.client.patch(
            f"/api/pipeline/stages/{new_stage['id']}", json={"isActive": True},
            headers=self.admin,
        )
        self.assertEqual(reactivated.status_code, 200, reactivated.get_data(as_text=True))
        allowed = self.client.patch(
            f"/api/pipeline/stages/{extra.get_json()['id']}", json={"isActive": False},
            headers=self.admin,
        )
        self.assertEqual(allowed.status_code, 200, allowed.get_data(as_text=True))

    def test_deal_sync_respects_configured_pipeline(self) -> None:
        # Rename the lead stage that shares the Deal-stage name "Booking".
        stages = self.client.get(
            "/api/pipeline/stages?includeInactive=1", headers=self.admin
        ).get_json()
        booking = next(s for s in stages if s["name"] == "Booking")
        renamed = self.client.patch(
            f"/api/pipeline/stages/{booking['id']}", json={"name": "On Hold"},
            headers=self.admin,
        )
        self.assertEqual(renamed.status_code, 200, renamed.get_data(as_text=True))

        prop = self.client.post(
            "/api/properties",
            json={"propertyTitle": "Resolver House", "location": "Chakwal City",
                  "propertyType": "House", "purpose": "Buy", "price": 24_000_000,
                  "size": 1200, "sizeUnit": "sqft", "bedrooms": 4, "features": ["Parking"],
                  "status": "Available", "imageUrl": ""},
            headers=self.admin,
        ).get_json()
        lead = self.client.post(
            "/api/leads",
            json={"name": "Resolver Lead", "email": "resolver@example.com",
                  "phone": "+92 300 0000002", "source": "Referral", "propertyType": "House",
                  "location": "Chakwal City", "budgetMin": 20_000_000, "budgetMax": 30_000_000,
                  "purpose": "Buy", "timeline": "1-3 Months", "status": "Qualified",
                  "agentId": "u_ayesha"},
            headers=self.admin,
        ).get_json()

        deal = self.client.post(
            "/api/deals",
            json={"leadId": lead["id"], "propertyId": prop["id"], "agreedPrice": prop["price"]},
            headers=self.agent,
        )
        self.assertEqual(deal.status_code, 201, deal.get_data(as_text=True))

        # "Booking" no longer names a lead stage → the lead's stage is left
        # untouched instead of being overwritten with a foreign name.
        after_create = self.client.get(f"/api/leads/{lead['id']}", headers=self.admin).get_json()
        self.assertEqual(after_create["status"], "Qualified")

        # Closed Won falls back to the active won-marked stage's name.
        won = next(s for s in stages if s["isWon"])
        self.client.patch(
            f"/api/pipeline/stages/{won['id']}", json={"name": "Victory"}, headers=self.admin
        )
        won_deal = self.client.patch(
            f"/api/deals/{deal.get_json()['id']}", json={"stage": "Closed Won"},
            headers=self.admin,
        )
        self.assertEqual(won_deal.status_code, 200, won_deal.get_data(as_text=True))
        after_won = self.client.get(f"/api/leads/{lead['id']}", headers=self.admin).get_json()
        self.assertEqual(after_won["status"], "Victory")

    def test_task_created_as_completed_stamps_completed_at(self) -> None:
        lead = self._first_lead(self.admin)
        created = self.client.post(
            "/api/tasks",
            json={"leadId": lead["id"], "title": "Already done", "type": "General",
                  "priority": "High", "dueAt": "2099-01-01T10:00:00Z", "status": "Completed"},
            headers=self.admin,
        )
        self.assertEqual(created.status_code, 201, created.get_data(as_text=True))
        task = created.get_json()
        self.assertEqual(task["status"], "Completed")
        self.assertIsNotNone(task.get("completedAt"))

        activities = self.client.get(
            f"/api/activities?leadId={lead['id']}", headers=self.admin
        ).get_json()
        items = activities["items"] if isinstance(activities, dict) else activities
        self.assertTrue(any(a["type"] == "task_completed" for a in items))


if __name__ == "__main__":
    unittest.main()
