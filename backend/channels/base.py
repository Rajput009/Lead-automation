"""Channel adapter interface for Phase 2 outbound sending.

``ChannelAdapter.send(message) → provider_id`` hands an :class:`OutboundMessage`
to the provider and returns its provider-side message id, which the API stores
in ``communications.provider_message_id``.

Status callback contract: after a send, the provider POSTs JSON to
``/api/webhooks/provider`` signed with HMAC-SHA256 over the raw request body
(``X-EstateIQ-Signature: sha256=<hex>``, secret from ``ESTATEIQ_WEBHOOK_SECRET``)
using one of these events:

- ``{"event": "delivered", "providerMessageId": "..."}``
- ``{"event": "failed", "providerMessageId": "..."}``
- ``{"event": "inbound", "channel": "WhatsApp", "from": "+...",
  "body": "STOP", "providerMessageId": "..."}``  (optional ``leadId``)

Credentials are env-only; adapters raise :class:`NotConfiguredError` when the
environment lacks them so the resolver can fall back to the mock adapter.
"""
from __future__ import annotations

from dataclasses import dataclass


class ProviderError(Exception):
    """The provider call was attempted and failed (network, rejection, API error)."""


class NotConfiguredError(Exception):
    """The adapter has no credentials configured in this environment."""


@dataclass(frozen=True)
class OutboundMessage:
    """Everything a provider needs to deliver one outbound message."""

    communication_id: str
    lead_id: str
    channel: str  # WhatsApp | SMS | Email
    to: str  # destination phone number or email address
    subject: str
    body: str


class ChannelAdapter:
    """Base adapter: subclasses set ``name``/``channels`` and override ``send``."""

    name = "base"
    channels: tuple[str, ...] = ()

    def is_configured(self) -> bool:
        """True when this adapter's env credentials are present."""
        return False

    def send(self, message: OutboundMessage) -> str:
        """Deliver ``message`` and return the provider's message id."""
        raise NotImplementedError
