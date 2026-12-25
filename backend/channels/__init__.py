"""Configure outbound channels once at startup. Only names reach the browser."""
import os

from .base import destination
from .email import Email
from .mock import Mock
from .sms_whatsapp import Twilio

CHANNELS = ("SMS", "WhatsApp", "Email")


def configured_channels():
    if os.getenv("ESTATEIQ_MESSAGING_MODE") == "mock":
        return {key: Mock() for key in CHANNELS}

    providers = {}
    account = os.getenv("TWILIO_ACCOUNT_SID")
    token = os.getenv("TWILIO_AUTH_TOKEN")
    callback = os.getenv("ESTATEIQ_WEBHOOK_URL", "")
    if account and token and callback.startswith("https://") and "?" not in callback:
        for key, variable in (("SMS", "TWILIO_SMS_FROM"), ("WhatsApp", "TWILIO_WHATSAPP_FROM")):
            sender = os.getenv(variable)
            if sender:
                providers[key] = Twilio(account, token, destination(key, sender.removeprefix("whatsapp:")), callback)

    smtp = [os.getenv("SMTP_" + field) for field in ("HOST", "USERNAME", "PASSWORD", "FROM")]
    if all(smtp):
        host, username, password, sender = smtp
        providers["Email"] = Email(host, int(os.getenv("SMTP_PORT", "465")), username, password,
                                   destination("Email", sender))
    return providers
