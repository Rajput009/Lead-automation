"""Simulation regressions using a temporary CRM database."""
import tempfile
import unittest
from pathlib import Path

from .app import create_app


class CallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        app = create_app({"DATABASE": str(Path(temp.name) / "calls.sqlite"), "TESTING": True})
        self.client = app.test_client()
        self.client.post("/api/auth/login", json={"email": "admin@estateiq.com", "password": "Admin@123"})
        lead = next(l for l in self.client.get("/api/leads").get_json() if not l["status"].startswith("Closed"))
        self.path = "/api/leads/" + lead["id"]
        self.client.patch(self.path, json={"doNotContact": False, "phone": "03001234567", "allowDuplicate": True})
        self.calls = self.path + "/calls"
        self.data = dict(mode="simulation", purpose="Viewing", language="English",
                         evidence="Customer requested a callback", requestId="request-1")

    def grant(self):
        self.client.post(self.path + "/consents", json={"channel": "Call", "status": "Granted"})

    def test_web_voice(self):
        from unittest.mock import patch
        from .web_voice import CONFIG
        path = self.path + "/web-voice"
        env = {name: "private" for names in CONFIG.values() for name in names}
        with patch.dict("os.environ", env), patch("backend.web_voice.urlopen") as http:
            self.assertEqual(self.client.post(path + "/retell", json={}).status_code, 403)
            http.assert_not_called()
            self.grant()
            for provider, field in zip(CONFIG, ("access_token", "signed_url", "value")):
                http.return_value.__enter__.return_value.read.return_value = (
                    '{"%s":"temporary","other":"private"}' % field)
                result = self.client.post(path + "/" + provider, json={})
                self.assertEqual(result.get_json(), {"credential": "temporary"})
                self.assertEqual(result.headers["Cache-Control"], "no-store")
            http.side_effect = TimeoutError("private")
            failed = self.client.post(path + "/openai", json={})
            self.assertEqual(failed.status_code, 502)
            self.assertNotIn(b"private", failed.data)

    def test_review_and_retries(self):
        self.assertEqual(self.client.post(self.calls, json=self.data).status_code, 403)
        self.grant()
        initial = self.client.get(self.path).get_json()["lastOutboundAt"]
        response = self.client.post(self.calls, json=self.data)
        self.assertEqual(response.status_code, 201)
        call = response.get_json()
        self.assertEqual(self.client.post(self.calls, json=self.data).get_json()["id"], call["id"])
        self.assertEqual(self.client.post(self.calls, json=dict(self.data, requestId="other")).status_code, 409)
        path = self.calls + "/" + call["id"]
        answer = dict(action="answer", revision=1)
        self.assertEqual(self.client.post(path + "/turn", json=answer).status_code, 200)
        self.assertEqual(self.client.post(path + "/turn", json=answer).status_code, 409)
        outcome = self.client.post(path + "/turn", json=dict(action="reply", revision=2, text="Friday")).get_json()
        self.assertEqual(outcome["outcome"], "Viewing requested")
        review = dict(summary="Check Friday", revision=3, createTask=True)
        self.assertTrue(self.client.post(path + "/review", json=review).get_json()["taskId"])
        self.assertEqual(self.client.post(path + "/review", json=review).status_code, 409)
        rows = self.client.get(self.path + "/communications").get_json()
        self.assertEqual([r["body"] for r in rows if r["provider"] == "simulation"], ["Check Friday"])
        self.assertEqual(self.client.get(self.path).get_json()["lastOutboundAt"], initial)

    def test_revocation_and_simulated_opt_out(self):
        self.grant()
        call = self.client.post(self.calls, json=self.data).get_json()
        path = self.calls + "/" + call["id"]
        self.client.post(self.path + "/consents", json={"channel": "Call", "status": "OptedOut"})
        result = self.client.post(path + "/turn", json=dict(action="answer", revision=1)).get_json()
        self.assertEqual(result["outcome"], "Contact blocked")
        self.assertEqual(self.client.post(self.calls, json=dict(self.data, requestId="2")).status_code, 403)
        self.grant()
        call = self.client.post(self.calls, json=dict(self.data, requestId="2")).get_json()
        path = self.calls + "/" + call["id"]
        result = self.client.post(path + "/turn", json=dict(action="stop", revision=1)).get_json()
        self.assertEqual(result["outcome"], "Opted out")
        self.assertEqual(self.client.post(path + "/review", json=dict(
            summary="Stop", revision=2, createTask=True)).status_code, 403)
        self.assertFalse(self.client.get(self.path).get_json()["doNotContact"])

    def test_wrong_recipient_and_scope(self):
        self.grant()
        call = self.client.post(self.calls, json=self.data).get_json()
        path = self.calls + "/" + call["id"]
        self.assertEqual(self.client.post(path + "/turn", json=dict(action="reply", revision=1,
                                                                     text="Friday")).status_code, 400)
        result = self.client.post(path + "/turn", json=dict(action="wrong_person", revision=1)).get_json()
        self.assertEqual(result["outcome"], "Wrong recipient")
        self.assertNotIn("viewing", str(result["transcript"]))
        owner = self.client.get(self.path).get_json()["agentId"]
        other = next(u for u in self.client.get("/api/users").get_json()
                     if u["role"] == "agent" and u["id"] != owner)
        self.client.post("/api/auth/login", json={"email": other["email"], "password": "Agent@123"})
        self.assertEqual(self.client.get(self.calls).status_code, 404)
