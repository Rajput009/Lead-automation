"""Phase 2 channel adapter layer.

One adapter per provider family sits behind the ``ChannelAdapter.send``
interface (``send(message) → provider_id``). Credentials live only in
environment variables and are never stored in the database; when a provider
is not configured the resolver falls back to the deterministic ``MockAdapter``
so tests and keyless demos keep working.
"""
from __future__ import annotations

from .base import ChannelAdapter, NotConfiguredError, OutboundMessage, ProviderError
from .email import EmailAdapter
from .mock import MockAdapter
from .sms_whatsapp import SmsWhatsAppAdapter

__all__ = [
    "ChannelAdapter",
    "NotConfiguredError",
    "OutboundMessage",
    "ProviderError",
    "EmailAdapter",
    "MockAdapter",
    "SmsWhatsAppAdapter",
    "adapter_status",
    "resolve_adapter",
]

SENDABLE_CHANNELS = ("WhatsApp", "SMS", "Email")


def resolve_adapter(channel: str) -> ChannelAdapter:
    """Return the live adapter for ``channel`` when its env credentials are
    present, otherwise the deterministic mock adapter (keyless fallback)."""
    if channel in ("WhatsApp", "SMS"):
        live = SmsWhatsAppAdapter()
    elif channel == "Email":
        live = EmailAdapter()
    else:
        raise NotConfiguredError(f"Channel {channel} cannot be sent through a provider adapter.")
    return live if live.is_configured() else MockAdapter()


def adapter_status(webhook_configured: bool) -> dict:
    """Read-only provider indicator for pipeline settings (never exposes secrets)."""
    sms = SmsWhatsAppAdapter()
    email = EmailAdapter()

    def _entry(adapter: ChannelAdapter) -> dict:
        live = adapter.is_configured()
        return {"provider": adapter.name if live else "mock", "live": live}

    return {
        "channels": {
            "WhatsApp": _entry(sms),
            "SMS": _entry(sms),
            "Email": _entry(email),
        },
        "webhook": {"configured": bool(webhook_configured)},
    }
