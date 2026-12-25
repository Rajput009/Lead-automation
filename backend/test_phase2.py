"""Phase 2 tests use isolated SQLite databases and fake provider connections."""
import base64
import hmac
import json
import sqlite3
import tempfile
from contextlib import closing
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from .app import SCHEMA_VERSION, create_app, initialize_database
from .channels.base import Message
from .channels.email import Email
from .channels.mock import Mock
from .channels.sms_whatsapp import Twilio


class MessagingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app = create_app({
            "DATABASE": str(Path(temp.name) / "test.sqlite3"), "TESTING": True,
            "MESSAGING_WEBHOOK_SECRET": "local-test-secret",
            "CHANNEL_ADAPTERS": {key: Mock() for key in ("SMS", "Email", "WhatsApp")},
        })
        self.client = self.app.test_client()
        self.client.post("/api/auth/login", json={"email": "admin@estateiq.com", "password": "Admin@123"})
        self.lead = self.client.get("/api/leads").get_json()[0]
        self.path = "/api/leads/" + self.lead["id"]
        self.client.patch(self.path, json={"phone": "03001234567", "doNotContact": False})

    def draft(self, channel="SMS"):
        response = self.client.post(self.path + "/communications", json={
            "channel": channel, "status": "Draft", "body": "Your appointment is confirmed."
        })
        self.assertEqual(response.status_code, 201, response.get_data(as_text=True))
        return "/api/communications/" + response.get_json()["id"]

    def status(self, path):
        rows = self.client.get(self.path + "/communications").get_json()
        return next(row["status"] for row in rows if row["id"] == path.split("/")[-1])

    def consent(self, channel="SMS", status="Granted"):
        response = self.client.post(self.path + "/consents", json={"channel": channel, "status": status})
        self.assertEqual(response.status_code, 201)

    def webhook(self, event, signed=True, age=0):
        body = json.dumps(event).encode()
        stamp = str(int(time.time()) - age)
        signature = hmac.digest(b"local-test-secret", stamp.encode() + b"." + body, "sha256").hex()
        return self.client.post("/api/webhooks/provider", data=body, content_type="application/json",
                                headers={"X-EstateIQ-Timestamp": stamp,
                                         "X-EstateIQ-Signature": signature if signed else "bad"})

    def test_upgrade_existing_v2_communication_history(self):
        path = self.draft()
        with closing(sqlite3.connect(self.app.config["DATABASE"])) as db:
            db.execute("DROP INDEX idx_communications_provider_id")
            for field in ("queued_at", "provider_message_id", "provider"):
                db.execute("ALTER TABLE communications DROP COLUMN " + field)
            db.execute("UPDATE schema_migrations SET version=2")
            db.commit()
        initialize_database(self.app)
        self.assertEqual(self.status(path), "Draft")
        with closing(sqlite3.connect(self.app.config["DATABASE"])) as db:
            self.assertEqual(db.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall(), [(2,), (SCHEMA_VERSION,)])
            self.assertEqual(db.execute("SELECT provider,provider_message_id,queued_at FROM communications WHERE id=?",
                                        (path.split("/")[-1],)).fetchone(), ("", "", None))

    def test_gates_and_stale_reviews(self):
        path = self.draft()
        self.assertEqual(self.client.post(path + "/send").status_code, 403)
        self.consent()
        self.client.patch(self.path, json={"doNotContact": True})
        self.assertEqual(self.client.post(path + "/send").status_code, 403)
        self.consent()
        self.assertEqual(self.client.post(path + "/send", json={"recipient": "old"}).status_code, 409)
        self.app.extensions["channels"].clear()
        self.assertEqual(self.client.post(path + "/send").status_code, 503)
        self.assertEqual(self.status(path), "Draft")

    def test_other_agent_cannot_send(self):
        path = self.draft()
        self.consent()
        other = next(user for user in self.client.get("/api/users").get_json()
                     if user["role"] == "agent" and user["id"] != self.lead["agentId"])
        self.client.post("/api/auth/login", json={"email": other["email"], "password": "Agent@123"})
        self.assertEqual(self.client.post(path + "/send").status_code, 404)

    def test_claim_and_delivery(self):
        path = self.draft()
        self.consent()
        def during_send(message):
            self.assertEqual(self.status(path), "Queued")
            self.assertEqual(self.client.post(path + "/send").status_code, 409)
            return "provider-1"
        with patch.object(Mock, "send", side_effect=during_send):
            result = self.client.post(path + "/send")
        self.assertEqual(result.status_code, 200, result.get_data(as_text=True))
        sent = result.get_json()
        self.assertEqual(sent["status"], "Sent")
        self.assertTrue(sent["queuedAt"])
        self.assertEqual(self.client.delete(path).status_code, 409)
        self.assertEqual(self.client.patch(path, json={"status": "Draft"}).status_code, 409)
        event = {"provider": "mock", "providerMessageId": "provider-1", "status": "Delivered"}
        self.assertEqual(self.webhook(event, signed=False).status_code, 403)
        self.assertEqual(self.webhook(event, age=601).status_code, 403)
        self.assertEqual(self.webhook(event).status_code, 200)
        self.assertEqual(self.webhook(event).status_code, 200)
        self.assertEqual(self.status(path), "Delivered")
        activities = self.client.get("/api/activities?leadId=" + self.lead["id"]).get_json()
        self.assertEqual([a["type"] for a in activities].count("communication_sent"), 1)
        self.assertEqual([a["type"] for a in activities].count("communication_delivered"), 1)

    def test_inbound_opt_out(self):
        path = self.draft()
        self.consent()
        event = {"provider": "mock", "providerMessageId": "in-1", "channel": "SMS",
                 "status": "Received", "sender": "+923001234567", "body": " stop "}
        self.assertEqual(self.webhook(event).status_code, 200)
        self.assertEqual(self.webhook(event).status_code, 200)
        self.assertTrue(self.client.get(self.path).get_json()["doNotContact"])
        self.assertEqual(self.client.post(path + "/send").status_code, 403)
        records = self.client.get(self.path + "/communications").get_json()
        self.assertEqual(sum(r["providerMessageId"] == "in-1" for r in records), 1)
        self.assertEqual(self.client.get(self.path + "/consents").get_json()[0]["status"], "OptedOut")

    def test_failed_callback_and_email(self):
        path = self.draft("Email")
        self.consent("Email")
        response = self.client.post(path + "/send")
        self.assertEqual(response.status_code, 200)
        event = {"provider": "mock", "providerMessageId": response.get_json()["providerMessageId"], "status": "Failed"}
        self.assertEqual(self.webhook(event).status_code, 200)
        self.assertEqual(self.status(path), "Failed")

    def test_provider_failure(self):
        path = self.draft()
        self.consent()
        with patch.object(Mock, "send", side_effect=TimeoutError("sensitive provider error")):
            response = self.client.post(path + "/send")
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("sensitive", response.get_data(as_text=True))
        self.assertEqual(self.status(path), "Failed")
        self.assertEqual(self.client.post(path + "/send").status_code, 409)

    def test_twilio_inbound(self):
        url = "https://example.org/api/webhooks/provider"
        self.app.extensions["channels"]["WhatsApp"] = Twilio("AC123", "token", "+923001111111", url)
        form = {"MessageSid": "SM123", "From": "whatsapp:+923001234567", "To": "whatsapp:+923001111111",
                "Body": "UNSUBSCRIBE", "MessageStatus": "received"}
        data = url + "".join(key + form[key] for key in sorted(form))
        signature = base64.b64encode(hmac.digest(b"token", data.encode(), "sha1")).decode()
        self.assertEqual(self.client.post("/api/webhooks/provider", data=form).status_code, 403)
        self.assertEqual(self.client.post("/api/webhooks/provider", data=form,
                                          headers={"X-Twilio-Signature": signature}).status_code, 200)
        self.assertTrue(self.client.get(self.path).get_json()["doNotContact"])


class AdapterTests(unittest.TestCase):
    def test_twilio_submit(self):
        from urllib.parse import parse_qs
        adapter = Twilio("AC123", "token", "+923001111111", "https://example.org/api/webhooks/provider")
        with patch("backend.channels.sms_whatsapp.urlopen") as request:
            request.return_value.__enter__.return_value.read.return_value = b'{"sid":"SM123"}'
            for channel, prefix in (("WhatsApp", "whatsapp:"), ("SMS", "")):
                message = Message("id", channel, "+923001234567", "", "Hello")
                self.assertEqual(adapter.send(message), "SM123")
                fields = parse_qs(request.call_args.args[0].data.decode())
                self.assertEqual(fields["To"], [prefix + message.recipient])
                self.assertEqual(fields["From"], [prefix + adapter.sender])
                self.assertEqual(fields["Body"], ["Hello"])

    def test_email_submit(self):
        adapter = Email("smtp.example.org", 465, "user", "password", "team@example.org")
        with patch("backend.channels.email.smtplib.SMTP_SSL") as connection:
            message = Message("id", "Email", "client@example.org", "Subject", "Hello")
            self.assertEqual(adapter.send(message), "<id@example.org>")
            smtp = connection.return_value.__enter__.return_value
            smtp.login.assert_called_once_with("user", "password")
            self.assertEqual(smtp.send_message.call_args.args[0]["To"], message.recipient)
