"""Twilio Programmable Messaging REST adapter and form signature verification."""
import base64
import hmac
import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .base import Message


class Twilio:
    name = "twilio"

    def __init__(self, account, token, sender, callback):
        self.account = account
        self.token = token
        self.sender = sender
        self.callback = callback

    def send(self, message: Message) -> str:
        prefix = "whatsapp:" if message.channel == "WhatsApp" else ""
        fields = {
            "From": prefix + self.sender,
            "To": prefix + message.recipient,
            "Body": message.body,
            "StatusCallback": self.callback + "?" + urlencode({"communicationId": message.id}),
        }
        auth = base64.b64encode(f"{self.account}:{self.token}".encode()).decode()
        url = f"https://api.twilio.com/2010-04-01/Accounts/{self.account}/Messages.json"
        request = Request(url, urlencode(fields).encode(), {"Authorization": "Basic " + auth})
        with urlopen(request, timeout=8) as response:
            result = json.load(response)
        if result.get("status") in {"failed", "undelivered"}:
            raise ValueError("Message rejected")
        return result["sid"]

    def verify(self, url, form, signature):
        payload = url + "".join(key + form[key] for key in sorted(form))
        digest = hmac.digest(self.token.encode(), payload.encode(), "sha1")
        return hmac.compare_digest(base64.b64encode(digest), signature.encode())
