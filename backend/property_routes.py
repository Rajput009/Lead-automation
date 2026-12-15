"""Compatibility shim: property/Deal routes moved to ``backend.routes.properties``."""
from __future__ import annotations

from .routes.properties import CONFLICTING_PROPERTY_DEAL_STAGES, DEAL_STAGES, apply_deal_stage, create_deal_record, register_property_routes

__all__ = [
    "CONFLICTING_PROPERTY_DEAL_STAGES",
    "DEAL_STAGES",
    "apply_deal_stage",
    "create_deal_record",
    "register_property_routes",
]
