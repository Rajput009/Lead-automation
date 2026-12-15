"""Compatibility shim: public inquiry intake moved to ``backend.routes.public``."""
from __future__ import annotations

from .routes.public import register_public_inquiry_routes

__all__ = ["register_public_inquiry_routes"]
