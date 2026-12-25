"""Reply suggestions use isolated CRM data and a simulated Responses API."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from .app import create_app
from .channels.mock import Mock


class ReplyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app = create_app({
            "DATABASE": str(Path(temp.name) / "test.sqlite3"), "TESTING": True,
            "REPLY_API_KEY": "", "CHANNEL_ADAPTERS": {"Email": Mock()},
        })
        self.client = self.app.test_client()
        self.login("admin@estateiq.com", "Admin@123")
        self.leads = self.client.get("/api/leads").get_json()
        self.lead = self.leads[0]
        self.path = "/api/leads/" + self.lead["id"]
        self.client.patch(self.path, json={"doNotContact": False})
        self.messages = self.path + "/communications"
        self.target = self.add("Inbound", "Can I visit the property?", "Received")
        self.endpoint = self.messages + "/" + self.target["id"] + "/suggest-reply"

    def login(self, email, password):
        self.assertEqual(self.client.post("/api/auth/login", json={"email": email, "password": password}).status_code, 200)

    def add(self, direction, body, status="Logged"):
        response = self.client.post(self.messages, json={
            "channel": "Email", "direction": direction, "body": body, "status": status,
        })
        self.assertEqual(response.status_code, 201)
        return response.get_json()

    def test_visit_calendar_and_access(self):
        path = self.path + "/appointments"
        slot = {"startsAt": "2031-01-05T10:00:00Z", "minutes": 60}
        visit = self.client.post(path, json=slot).get_json()[0]
        self.assertEqual(self.client.post(path, json=slot).status_code, 409)
        adjacent = dict(slot, startsAt="2031-01-05T11:00:00Z")
        self.assertEqual(self.client.post(path, json=adjacent).status_code, 201)
        self.assertEqual(self.client.post("/api/followups", json={
            "leadId": self.lead["id"], "type": "Meeting", "dueAt": slot["startsAt"]}).status_code, 409)
        endpoint = path + "/" + visit["id"]
        self.assertEqual(self.client.patch(endpoint, json=dict(slot, revision=1)).status_code, 200)
        self.assertEqual(self.client.patch(endpoint, json=dict(status="Cancelled", revision=1)).status_code, 409)
        self.assertEqual(self.client.patch(endpoint, json=dict(status="Cancelled", revision=2)).status_code, 200)
        self.client.patch(self.path, json={"doNotContact": True})
        self.assertEqual(self.client.post(path, json=slot).status_code, 403)
        other = next(u for u in self.client.get("/api/users").get_json()
                     if u["role"] == "agent" and u["id"] != self.lead["agentId"])
        self.login(other["email"], "Agent@123")
        self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.get("/api/work-queue/evaluation").status_code, 403)

    def test_intent_evaluation_and_event_recovery(self):
        from .db import get_db
        from .app import iso_datetime
        result = self.client.get("/api/work-queue/evaluation").get_json()
        self.assertEqual(result["failures"], [])
        self.assertEqual(result["correct"], result["total"])
        with self.app.app_context():
            conn = get_db()
            conn.execute("INSERT INTO lead_events(id,kind,source_id,created_at) VALUES ('event','inventory','missing',?)",
                         (iso_datetime(),))
            conn.commit()
        with patch("backend.lead_events.inventory_event", side_effect=ValueError):
            self.client.get("/api/work-queue")
        self.client.get("/api/work-queue")
        runs = self.client.get("/api/work-queue/runs").get_json()
        self.assertEqual([r["result"] for r in runs if r["source_id"] == "missing"], ["processed", "ValueError"])

    def test_review_queue(self):
        queue = "/api/work-queue"
        def pending(message):
            return next((row for row in self.client.get(queue).get_json() if row["id"] == message["id"]), None)

        item = pending(self.target)
        self.assertEqual(item["taskType"], "Site Visit")
        endpoint = self.path + "/intelligence/" + item["id"]
        data = {"revision": item["revision"], "decision": "approved"}
        self.client.patch(self.path, json={"doNotContact": True})
        self.assertEqual(self.client.post(endpoint, json=data).status_code, 403)
        self.client.patch(self.path, json={"doNotContact": False})
        response = self.client.post(endpoint, json=data)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["taskId"])
        self.assertEqual(self.client.post(endpoint, json=data).status_code, 409)
        self.assertIsNone(pending(self.target))
        history = self.client.get(self.path + "/intelligence").get_json()
        self.assertEqual(next(row for row in history if row["id"] == item["id"])["decision"], "approved")
        other = self.add("Inbound", "Call me about a 3 crore house", "Received")
        item = pending(other)
        self.assertEqual(item["amount"], "3 crore")
        self.assertEqual(item["taskType"], "Call")
        endpoint = self.path + "/intelligence/" + other["id"]
        self.client.patch("/api/communications/" + other["id"], json={"body": "Updated message"})
        self.assertEqual(self.client.post(endpoint, json=data).status_code, 409)
        data.update(revision=2, decision="dismissed")
        self.assertEqual(self.client.post(endpoint, json=data).status_code, 200)
        self.assertIsNone(pending(other))

    def test_memory_and_review_actions(self):
        facts = self.path + "/facts"
        message = self.add("Inbound", "My budget is 3 crore", "Received")
        value = {"field": "Budget", "value": "3 crore", "source": message["id"], "revision": 1}
        saved = self.client.post(facts, json=value).get_json()[0]
        self.assertTrue(saved["active"])
        self.assertEqual(self.client.post(facts, json=value).status_code, 409)
        review = self.path + "/intelligence/" + message["id"]
        self.assertEqual(self.client.post(review, json={"revision": 1, "decision": "snoozed"}).status_code, 200)
        self.assertTrue(self.client.get(facts).get_json()[0]["active"])
        self.client.patch("/api/communications/" + message["id"], json={"body": "2 crore"})
        self.assertFalse(self.client.get(facts).get_json()[0]["active"])
        self.assertEqual(self.client.post(facts, json=value).status_code, 409)
        review = self.path + "/intelligence/" + message["id"]
        data = {"revision": 3, "decision": "approved", "action": "draft", "body": "Let me check."}
        self.assertEqual(self.client.post(review, json=data).status_code, 403)
        self.client.post(self.path + "/consents", json={"channel": "Email", "status": "Granted"})
        self.assertEqual(self.client.post(review, json=data).status_code, 200)
        drafts = [r for r in self.client.get(self.messages).get_json() if r["status"] == "Draft"]
        self.assertEqual([r["body"] for r in drafts], ["Let me check."])
        self.assertEqual(self.client.get("/api/work-queue/metrics").get_json()["approved"], 1)

    def test_scheduled_events_and_matching(self):
        from .db import get_db
        from .app import iso_datetime
        with self.app.app_context():
            conn = get_db()
            lead = conn.execute("SELECT * FROM leads WHERE id=?", (self.lead["id"],)).fetchone()
            now = iso_datetime()
            conn.execute("""INSERT INTO properties(id,title,location,property_type,purpose,price,
                            bedrooms,size,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                         ("listing", "Test house", lead["location"], lead["property_type"], lead["purpose"],
                          lead["budget_max"], lead["required_bedrooms"], lead["required_size"], now, now))
            conn.commit()
        self.client.post("/api/followups", json={"leadId": self.lead["id"], "dueAt": "2020-01-01", "type": "Call"})
        items = self.client.get(self.path + "/intelligence").get_json()
        self.assertEqual(items, self.client.get(self.path + "/intelligence").get_json())
        self.assertTrue(any(row["kind"] == "overdue" for row in items))
        self.assertTrue(any(row["kind"] == "match" and row["body"] == "Test house" for row in items))
        self.assertTrue(any(r["kind"] == "inventory" for r in self.client.get("/api/work-queue/runs").get_json()))
        properties = self.client.get(self.path + "/intelligence/properties").get_json()
        self.assertTrue(properties[0]["exact"])
        source = "/api/properties/listing/excerpts"
        saved = self.client.post(source, json={"source": "Brochure p. 3", "text": "Private garden"}).get_json()
        self.assertEqual(self.client.get(source + "?q=garden").get_json(), saved)
        self.assertEqual(self.client.get(self.path + "/intelligence/properties").get_json()[0]["excerpts"], saved)
        self.assertEqual(self.client.delete(source + "/" + saved[0]["id"]).get_json(), [])
        self.assertEqual(properties[0]["title"], "Test house")
        self.assertEqual(self.client.patch("/api/properties/listing", json={"status": "Sold"}).status_code, 200)
        self.assertFalse(any(r["kind"] == "match" for r in self.client.get(self.path + "/intelligence").get_json()))

    def test_template_audit_and_reviewed_send(self):
        before = self.client.get(self.messages).get_json()
        suggestion = self.client.post(self.endpoint).get_json()
        self.assertEqual(suggestion["source"], "template")
        self.assertIn("viewing", suggestion["text"])
        self.assertEqual(before, self.client.get(self.messages).get_json())
        events = self.client.get("/api/activities?leadId=" + self.lead["id"]).get_json()
        self.assertEqual(sum(event["type"] == "ai_reply_suggested" for event in events), 1)
        edited = self.add("Outbound", "Would Friday work?", "Draft")
        send = "/api/communications/" + edited["id"] + "/send"
        self.assertEqual(self.client.post(send).status_code, 403)
        self.client.post(self.path + "/consents", json={"channel": "Email", "status": "Granted"})
        sent = self.client.post(send).get_json()
        self.assertEqual(sent["status"], "Sent")
        self.assertEqual(sent["body"], "Would Friday work?")

    def test_model_context_and_no_automatic_save(self):
        self.add("Outbound", "Earlier contact")
        self.add("Outbound", "Unsent text", "Draft")
        self.add("Internal", "Private notes")
        target = self.add("Inbound", "Is it available?", "Received")
        self.add("Inbound", "Later message", "Received")
        self.app.config["REPLY_API_KEY"] = "test-key"
        result = {"status": "completed", "output": [{"type": "message", "content": [
            {"type": "output_text", "text": "Which apartment interests you?"}
        ]}]}
        with patch("backend.replies.urlopen", return_value=io.BytesIO(json.dumps(result).encode())) as call:
            response = self.client.post(self.messages + "/" + target["id"] + "/suggest-reply")
        self.assertEqual(response.get_json()["source"], "ai")
        self.assertEqual(response.get_json()["text"], "Which apartment interests you?")
        payload = json.loads(call.call_args.args[0].data)
        self.assertFalse(payload["store"])
        context = json.loads(payload["input"])
        self.assertEqual(context["thread"][-1]["body"], "Is it available?")
        self.assertIn("Earlier contact", payload["input"])
        for value in ("Unsent text", "Private notes", "Later message", self.lead["email"]):
            self.assertNotIn(value, payload["input"])

    def test_access_and_opt_out(self):
        other_id = self.leads[1]["id"]
        self.assertEqual(self.client.post(self.endpoint.replace(self.lead["id"], other_id)).status_code, 404)
        draft = self.add("Outbound", "Draft", "Draft")
        self.assertEqual(self.client.post(self.endpoint.replace(self.target["id"], draft["id"])).status_code, 400)
        self.client.patch(self.path, json={"doNotContact": True})
        self.assertEqual(self.client.post(self.endpoint).status_code, 403)
        other = next(user for user in self.client.get("/api/users").get_json()
                     if user["role"] == "agent" and user["id"] != self.lead["agentId"])
        self.login(other["email"], "Agent@123")
        self.assertEqual(self.client.post(self.endpoint).status_code, 404)

    def test_provider_failure_does_not_write(self):
        self.app.config["REPLY_API_KEY"] = "test-key"
        before = self.client.get(self.messages).get_json()
        with patch("backend.replies.urlopen", side_effect=TimeoutError("private details")):
            response = self.client.post(self.endpoint)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("private details", response.get_data(as_text=True))
        self.assertEqual(before, self.client.get(self.messages).get_json())
