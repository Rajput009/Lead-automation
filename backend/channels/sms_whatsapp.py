"""Twilio-style SMS/WhatsApp REST adapter (env-configured credentials).

Enabled only when ``ESTATEIQ_TWILIO_ACCOUNT_SID``, ``ESTATEIQ_TWILIO_AUTH_TOKEN``
and ``ESTATEIQ_TWILIO_FROM`` are all present; otherwise ``is_configured()``
returns False and the resolver falls back to the mock adapter. Credentials are
read from the environment on every send and never stored in the database.
"""
from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.parse
import urllib.request

from .base import ChannelAdapter, NotConfiguredError, OutboundMessage, ProviderError

_TWILIO_API = "https://api.twilio.com/2010-04-01"


class SmsWhatsAppAdapter(ChannelAdapter):
    name = "twilio"
    channels = ("WhatsApp", "SMS")

    def is_configured(self) -> bool:
        return bool(
            os.environ.get("ESTATEIQ_TWILIO_ACCOUNT_SID", "").strip()
            and os.environ.get("ESTATEIQ_TWILIO_AUTH_TOKEN", "").strip()
            and os.environ.get("ESTATEIQ_TWILIO_FROM", "").strip()
        )

    def send(self, message: OutboundMessage) -> str:
        if not self.is_configured():
            raise NotConfiguredError("Twilio credentials are not configured.")
        sid = os.environ["ESTATEIQ_TWILIO_ACCOUNT_SID"].strip()
        token = os.environ["ESTATEIQ_TWILIO_AUTH_TOKEN"].strip()
        sender = os.environ["ESTATEIQ_TWILIO_FROM"].strip()
        # WhatsApp sends use the whatsapp: destination/sender prefix convention.
        to = message.to
        if message.channel == "WhatsApp" and not to.startswith("whatsapp:"):
            to = "whatsapp:" + to
        if message.channel == "WhatsApp" and not sender.startswith("whatsapp:"):
            sender = "whatsapp:" + sender
        body = message.body
        if message.subject and message.channel == "SMS":
            body = f"{message.subject} — {body}" if body else message.subject
        payload = urllib.parse.urlencode({"From": sender, "To": to, "Body": body}).encode("utf-8")
        request_obj = urllib.request.Request(
            f"{_TWILIO_API}/Accounts/{sid}/Messages.json",
            data=payload,
            method="POST",
            headers={
                "Authorization": "Basic " + base64.b64encode(f"{sid}:{token}".encode("utf-8")).decode("ascii"),
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        try:
            with urllib.request.urlopen(request_obj, timeout=15) as response:
                document = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            raise ProviderError(f"Twilio send failed: {exc}") from exc
        provider_id = str(document.get("sid") or "").strip()
        if not provider_id:
            raise ProviderError("Twilio send failed: no message sid returned.")
        return provider_id
