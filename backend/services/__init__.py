"""Business-logic services shared by multiple HTTP routes."""
from __future__ import annotations

from .deals import DEAL_STAGES, apply_deal_stage, create_deal_record

__all__ = ["DEAL_STAGES", "apply_deal_stage", "create_deal_record"]
