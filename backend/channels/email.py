"""SMTP email adapter (env-configured credentials).

Enabled only when ``ESTATEIQ_SMTP_HOST`` is present; ``ESTATEIQ_SMTP_USER`` /
``ESTATEIQ_SMTP_PASSWORD`` enable AUTH + STARTTLS, and ``ESTATEIQ_SMTP_FROM``
sets the sender (defaults to the SMTP user). Otherwise ``is_configured()``
returns False and the resolver falls back to the mock adapter.
"""
from __future__ import annotations

import os
import smtplib
import uuid
from email.message import EmailMessage

from .base import ChannelAdapter, NotConfiguredError, OutboundMessage, ProviderError


class EmailAdapter(ChannelAdapter):
    name = "smtp"
    channels = ("Email",)

    def is_configured(self) -> bool:
        return bool(os.environ.get("ESTATEIQ_SMTP_HOST", "").strip())

    def send(self, message: OutboundMessage) -> str:
        if not self.is_configured():
            raise NotConfiguredError("SMTP credentials are not configured.")
        host = os.environ["ESTATEIQ_SMTP_HOST"].strip()
        port_raw = os.environ.get("ESTATEIQ_SMTP_PORT", "587").strip()
        try:
            port = int(port_raw)
        except ValueError as exc:
            raise NotConfiguredError("ESTATEIQ_SMTP_PORT must be a number.") from exc
        user = os.environ.get("ESTATEIQ_SMTP_USER", "").strip()
        password = os.environ.get("ESTATEIQ_SMTP_PASSWORD", "")
        sender = os.environ.get("ESTATEIQ_SMTP_FROM", "").strip() or user
        if not sender:
            raise NotConfiguredError("ESTATEIQ_SMTP_FROM or ESTATEIQ_SMTP_USER is required.")

        mail = EmailMessage()
        mail["From"] = sender
        mail["To"] = message.to
        if message.subject:
            mail["Subject"] = message.subject
        mail.set_content(message.body)
        # SMTP has no provider-side id; mint one so webhooks can still correlate.
        provider_id = f"smtp-{uuid.uuid4().hex}"

        try:
            with smtplib.SMTP(host, port, timeout=15) as smtp:
                if user:
                    smtp.starttls()
                    smtp.login(user, password)
                smtp.send_message(mail)
        except (smtplib.SMTPException, OSError) as exc:
            raise ProviderError(f"SMTP send failed: {exc}") from exc
        return provider_id
