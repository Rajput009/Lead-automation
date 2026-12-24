"""Deterministic fake adapter for tests and keyless demos.

Always configured. The provider message id is derived from the communication
id (``mock-<communication_id>``) so tests can assert on it and build webhook
payloads without any real credentials or network access.
"""
from __future__ import annotations

from .base import ChannelAdapter, OutboundMessage


class MockAdapter(ChannelAdapter):
    name = "mock"
    channels = ("WhatsApp", "SMS", "Email")

    def is_configured(self) -> bool:
        return True

    def send(self, message: OutboundMessage) -> str:
        return f"mock-{message.communication_id}"
