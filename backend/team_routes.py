"""Compatibility shim: team + notification routes moved to ``backend.routes.team``."""
from __future__ import annotations

from .routes.team import register_notification_routes, register_team_routes

__all__ = ["register_notification_routes", "register_team_routes"]
