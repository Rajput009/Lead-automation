"""Exercise the actual Twilio adapter with isolated REST and webhook fixtures."""
import base64
import hmac
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs
from xml.etree import ElementTree

from .app import create_app
from .channels.voice import Voice


class VoiceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.voice = Voice("AC" + "a" * 32, "fixture", "+15550100000", "https://test.invalid/api/webhooks/voice")
        app = create_app({"DATABASE": str(Path(folder.name) / "voice.sqlite"), "TESTING": True,
                          "VOICE_ADAPTER": self.voice})
        self.client = app.test_client()
        self.client.post("/api/auth/login", json={"email": "ayesha@estateiq.com", "password": "Agent@123"})
        lead = next(l for l in self.client.get("/api/leads").get_json()
                    if l["phone"] and not l["doNotContact"] and not l["status"].startswith("Closed"))
        self.path = "/api/leads/" + lead["id"]
        self.endpoint = self.path + "/voice"
        self.data = dict(requestId="first", agentPhone=self.client.get(self.endpoint).get_json()["agentPhone"],
                         leadPhone=lead["phone"])
        self.sid = "CA" + "b" * 32
        self.child = "CA" + "c" * 32
        carrier = patch("backend.channels.voice.urlopen")
        self.request = carrier.start()
        self.addCleanup(carrier.stop)
        self.request.return_value = io.BytesIO(json.dumps({"sid": self.sid}).encode())

    def grant(self):
        self.client.post(self.path + "/consents", json={"channel": "Call", "status": "Granted"})

    def start(self):
        self.grant()
        response = self.client.post(self.endpoint, json=self.data)
        self.assertEqual(response.status_code, 201)
        self.id = response.get_json()["id"]

    def event(self, kind, **changes):
        fields = dict(AccountSid=self.voice.account, CallSid=self.sid, **changes)
        if kind == "child":
            fields.update(ParentCallSid=self.sid, CallSid=self.child)
        url = self.voice.url(self.id, kind)
        body = url + "".join(k + fields[k] for k in sorted(fields))
        signature = base64.b64encode(hmac.digest(b"fixture", body.encode(), "sha1")).decode()
        return self.client.post("/api/webhooks/voice/" + self.id + "/" + kind, data=fields,
                                headers={"X-Twilio-Signature": signature})

    @patch.dict("os.environ", {"ESTATEIQ_AI_PHONE":"retell,elevenlabs,openai",
                "RETELL_API_KEY":"test","RETELL_AGENT_ID":"agent","ELEVENLABS_API_KEY":"test",
                "ELEVENLABS_AGENT_ID":"agent","OPENAI_REALTIME_API_KEY":"test",
                "AI_START_UTC":"0","AI_END_UTC":"24"})
    def test_ai_routes(self):
        from .channels.base import destination
        self.grant()
        self.data.update(provider="retell", evidence="Requested AI callback")
        with patch.dict("os.environ", {"ESTATEIQ_AI_DESTINATIONS":destination("Call",self.data["leadPhone"])}):
            for i, provider in enumerate(["retell","elevenlabs","openai","transfer","stop"]):
                self.data.update(requestId=str(i),provider=provider if i < 3 else "openai")
                self.sid = "CA" + str(i)*32
                self.request.return_value = io.BytesIO(json.dumps({"sid": self.sid}).encode())
                self.start()
                self.assertEqual(self.client.post(self.endpoint,json=self.data).status_code,200)
                self.assertIn(b"Gather", self.event("answer").data)
                payload = b'{"call_id":"call_test"}' if i == 0 else b'<Response><Connect><Stream url="wss://example.org"/></Connect></Response>'
                with patch("backend.phone_ai.urlopen",return_value=io.BytesIO(payload)):
                    result = self.event("confirm",Digits=["1","1","1","2","9"][i])
                self.assertIn([b"sip.retellai.com",b"example.org",b"wss://test.invalid",b"<Number>",b"opted out"][i],result.data)
                if i == 1:
                    from .db import get_db
                    with self.client.application.app_context():
                        token = get_db().execute("SELECT capability FROM phone_ai WHERE call_id=?", (self.id,)).fetchone()[0]
                    payload = dict(summary="Friday requested", title="Check Friday", kind="Site Visit")
                    path = "/api/webhooks/voice/tool/recap"
                    self.assertEqual(self.client.post(path,json=payload).status_code,403)
                    self.assertEqual(self.client.post(path,headers={"X-Session-Ref":token},json=payload).status_code,200)
                if i == 0:
                    self.request.return_value = io.BytesIO(json.dumps({"sid": self.sid}).encode())
                    path = self.endpoint+"/"+self.id+"/transfer"
                    self.assertEqual(self.client.post(path,headers={"X-EstateIQ-Token":"fixture"}).status_code,200)
                    self.assertIn(b"<Number>",self.event("handoff").data)
                    self.event("transfer_result",DialCallStatus="busy")
                    self.assertEqual(self.client.get(self.endpoint).get_json()["calls"][0]["status"], "Transfer unavailable")
                self.event("status",CallStatus="completed",CallDuration="42")
                if i == 1:
                    reviews = self.path + "/phone-reviews"
                    item = self.client.get(reviews).get_json()[0]
                    self.assertEqual(item["source"], "AI")
                    self.assertEqual(item["title"], "Check Friday")
                    item.update(createTask=True,dueAt="2099-01-02T10:00:00Z")
                    self.assertEqual(self.client.post(reviews+"/"+self.id,json=item).status_code,200)
                    self.assertEqual(self.client.post(reviews+"/"+self.id,json=item).status_code,409)
            self.assertTrue(self.client.get(self.path).get_json()["doNotContact"])
            missed = next(r for r in self.client.get(reviews).get_json() if r["missed"])
            missed.update(createTask=True,dueAt="2099-01-02T10:00:00Z")
            self.assertEqual(self.client.post(reviews+"/"+missed["id"],json=missed).status_code,403)

    def test_probe_failure_and_wrong_account(self):
        from .voice_ops import reconcile
        from urllib.error import HTTPError
        with patch.dict("os.environ", {"ESTATEIQ_AI_PHONE":"openai", "OPENAI_REALTIME_API_KEY":"private",
                                      "RETELL_API_KEY":"", "ELEVENLABS_API_KEY":""}):
            with patch("backend.voice_ops.fetch", side_effect=HTTPError("url", 401, "private", {}, None)):
                response = self.client.get("/api/voice/health")
                self.assertNotIn(b"private", response.data)
                checks = response.get_json()["providers"]
                self.assertEqual(checks["openai"], "Access denied")
                self.assertEqual(checks["twilio"], "Access denied")
                self.assertEqual(checks["retell"], "Not configured")
        self.start()
        with self.client.application.app_context(), patch("backend.voice_ops.twilio") as carrier:
            carrier.return_value = dict(sid=self.sid, account_sid="wrong", status="completed")
            reconcile(self.voice, self.id)
            reconcile(self.voice, self.id)
            carrier.assert_called_once()
        call = self.client.get(self.endpoint).get_json()["calls"][0]
        self.assertFalse(call["finishedAt"])
        self.assertIn("retry pending", call["check"])
        self.assertEqual(self.request.call_count, 1)

    def test_health_and_reconciliation(self):
        from .voice_ops import sweep
        from .db import get_db
        from .channels.base import destination
        target = destination("Call", self.data["leadPhone"])
        self.grant()
        self.data.update(provider="retell", evidence="Staff accepted", staffTest=True)
        with patch.dict("os.environ", {"ESTATEIQ_AI_PHONE":"retell", "RETELL_API_KEY":"secret",
                "RETELL_AGENT_ID":"agent","AI_START_UTC":"0","AI_END_UTC":"24",
                "ESTATEIQ_AI_DESTINATIONS":target, "ESTATEIQ_VOICE_TEST_NUMBERS":target}), patch(
                "backend.voice_ops.fetch", side_effect=lambda url, headers: (
                    {"agent_id":"agent"} if "retell" in url else {"sid":self.voice.account,"status":"active"})):
            check = self.client.get("/api/voice/health")
            self.assertNotIn(b"secret",check.data)
            self.assertEqual(check.get_json()["providers"]["retell"],"Available")
            self.assertEqual(self.client.post(self.endpoint,json=self.data).status_code,403)
            with patch.dict("os.environ", {"ESTATEIQ_VOICE_TEST_NUMBERS":target+",+923012345678"}):
                self.start()
                with self.client.application.app_context(), patch("backend.voice_ops.twilio") as carrier:
                    conn = get_db()
                    conn.execute("UPDATE voice_calls SET started_at='2001-01-01' WHERE id=?", (self.id,))
                    conn.commit()
                    carrier.return_value = dict(sid=self.sid,account_sid=self.voice.account,status="no-answer",duration="0")
                    sweep(self.voice)
                    sweep(self.voice)
                    carrier.assert_called_once()
                self.event("status",CallStatus="completed")
                call = self.client.get(self.endpoint).get_json()["calls"][0]
                self.assertTrue(call["test"])
                self.assertEqual(call["check"], "Reconciled with Twilio")
                self.assertEqual(call["status"], "Lead no-answer")
                self.assertEqual(len(self.client.get(self.path+"/phone-reviews").get_json()),1)
                url = self.path+"/voice-checks/"+self.id
                self.assertEqual(self.client.post(url,json={"verdict":"Audio passed"}).status_code,409)
                self.assertEqual(self.client.post(url,json={"verdict":"Audio failed"}).status_code,200)

    def test_agent_first(self):
        self.assertEqual(self.client.post(self.endpoint, json=self.data).status_code, 403)
        self.start()
        fields = parse_qs(self.request.call_args.args[0].data.decode())
        self.assertEqual(fields["StatusCallbackEvent"], ["initiated", "ringing", "answered", "completed"])
        self.assertEqual(fields["To"], ["+923012345678"])
        self.assertNotIn(self.data["leadPhone"], str(fields))
        self.assertEqual(self.client.post(self.endpoint, json=self.data).get_json()["id"], self.id)
        self.assertEqual(self.client.post(self.endpoint, json=dict(self.data, requestId="two")).status_code, 409)
        self.request.assert_called_once()
        self.assertEqual(self.client.post("/api/webhooks/voice/" + self.id + "/answer").status_code, 403)
        self.assertIsNotNone(ElementTree.fromstring(self.event("answer").data).find("Gather"))
        self.assertEqual(self.event("status", CallStatus="ringing").status_code, 204)
        response = self.event("confirm", Digits="1")
        self.assertIsNotNone(ElementTree.fromstring(response.data).find("Dial/Number"))
        self.assertIsNone(ElementTree.fromstring(self.event("confirm", Digits="1").data).find("Dial"))
        self.event("child", CallStatus="in-progress")
        self.event("status", CallStatus="completed")
        self.event("result", DialCallStatus="completed", DialCallSid=self.child, DialCallDuration="33")
        self.event("child", CallStatus="ringing")
        row = self.client.get(self.endpoint).get_json()["calls"][0]
        self.assertEqual((row["status"], row["duration"]), ("Connected", 33))
        self.assertEqual(self.client.get(self.path + "/communications").get_json()[0]["body"], "Connected · 33s")

    def test_revocation(self):
        self.start()
        self.event("answer")
        self.client.post(self.path + "/consents", json={"channel": "Call", "status": "OptedOut"})
        self.assertIsNone(ElementTree.fromstring(self.event("confirm", Digits="1").data).find("Dial"))
        self.assertEqual(self.client.get(self.endpoint).get_json()["calls"][0]["status"],
                         "Contact details or consent changed")

    def test_timeout_never_redials(self):
        self.grant()
        self.request.side_effect = TimeoutError
        response = self.client.post(self.endpoint, json=self.data)
        self.assertEqual(response.get_json()["status"], "Unconfirmed")
        self.id = response.get_json()["id"]
        self.client.post(self.endpoint, json=self.data)
        self.request.assert_called_once()
        self.event("status", CallStatus="no-answer")
        self.assertEqual(self.client.get(self.endpoint).get_json()["calls"][0]["status"], "Agent no-answer")


class StreamTests(unittest.TestCase):
    def test_realtime_bridge(self):
        import threading
        from unittest.mock import Mock
        from .phone_stream import relay
        sent = threading.Event()
        ws, upstream = Mock(), Mock()
        ws.receive.side_effect = lambda timeout: None if sent.is_set() else json.dumps(
            {"event": "media", "media": {"payload": "abc"}})
        def send(raw):
            if json.loads(raw)["type"] == "input_audio_buffer.append":
                sent.set()
        upstream.send.side_effect = send
        draft = {"summary":"Friday viewing requested","title":"Check Friday","kind":"Site Visit"}
        messages = iter([{"type":"response.output_audio.delta","delta":"xyz"},
                         {"type":"response.function_call_arguments.done","name":"recap",
                          "call_id":"fn_1","arguments":json.dumps(draft)},
                         {"type":"response.function_call_arguments.done","name":"transfer"}])
        def receive():
            assert sent.wait(2)
            return json.dumps(next(messages))
        upstream.recv.side_effect = receive
        save = Mock()
        self.assertEqual(relay(ws, upstream, "stream", save), "transfer")
        save.assert_called_once_with(draft)
        self.assertEqual(json.loads(ws.send.call_args.args[0])["media"]["payload"], "xyz")
