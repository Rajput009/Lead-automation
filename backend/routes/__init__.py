"""HTTP route registration modules.

Each module exposes a ``register_*_routes(app)`` function. Handlers delegate
business rules to ``backend.services`` and shared helpers to
``backend.support.core``.
"""
from __future__ import annotations

from flask import Flask

from .admin import register_admin_routes
from .auth import register_auth_routes
from .followups import register_followup_routes
from .leads import register_lead_routes
from .ml import register_ml_routes
from .payments import register_payment_routes
from .properties import register_property_routes
from .public import register_public_inquiry_routes
from .team import register_notification_routes, register_team_routes

ROUTE_REGISTRARS = (
    register_auth_routes,
    register_admin_routes,
    register_lead_routes,
    register_ml_routes,
    register_followup_routes,
    register_payment_routes,
    register_property_routes,
    register_team_routes,
    register_notification_routes,
    register_public_inquiry_routes,
)


def register_all_routes(app: Flask) -> None:
    for register in ROUTE_REGISTRARS:
        register(app)
