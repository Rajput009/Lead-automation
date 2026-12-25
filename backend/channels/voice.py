"""Twilio Programmable Voice REST client. Only the agent leg starts here."""
import base64
import json
import os
import re
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from .base import destination
from .sms_whatsapp import Twilio


class Voice(Twilio):
    def url(self, call_id, event):
        return f"{self.callback}/{call_id}/{event}"

    def dial_agent(self, call_id, phone, *, ai=False):
        fields = {
            "From": self.sender, "To": phone, "Timeout": 25,
            "Url": self.url(call_id, "answer"), "Method": "POST",
            "StatusCallback": self.url(call_id, "status"), "StatusCallbackMethod": "POST",
            "StatusCallbackEvent": ["initiated", "ringing", "answered", "completed"],
        }
        if ai:
            fields["TimeLimit"] = 300
        return self.submit(fields)

    def redirect(self, sid, url):
        return self.submit({"Url": url, "Method": "POST"}, "/" + sid)

    def submit(self, fields, suffix=""):
        auth = base64.b64encode(f"{self.account}:{self.token}".encode()).decode()
        url = f"https://api.twilio.com/2010-04-01/Accounts/{self.account}/Calls{suffix}.json"
        request = Request(url, urlencode(fields, doseq=True).encode(), {"Authorization": "Basic " + auth})
        with urlopen(request, timeout=10) as response:
            result = json.load(response)
        if not re.fullmatch(r"CA[0-9a-fA-F]{32}", result["sid"]):
            raise ValueError("Invalid call identifier")
        return result["sid"]


def configured_voice():
    if os.getenv("ESTATEIQ_VOICE_MODE") != "twilio":
        return None
    account = os.getenv("TWILIO_ACCOUNT_SID", "")
    token = os.getenv("TWILIO_AUTH_TOKEN", "")
    sender = os.getenv("TWILIO_VOICE_FROM", "")
    callback = os.getenv("ESTATEIQ_VOICE_WEBHOOK_URL", "").rstrip("/")
    parsed = urlsplit(callback)
    if (not re.fullmatch(r"AC[0-9a-fA-F]{32}", account) or not token or not sender
            or parsed.scheme != "https" or not parsed.hostname or parsed.username
            or parsed.query or parsed.fragment or not parsed.path.endswith("/api/webhooks/voice")):
        return None
    try:
        return Voice(account, token, destination("Call", sender), callback)
    except ValueError:
        return None
