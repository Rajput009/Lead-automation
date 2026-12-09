"""Shared feature normalization and edge-case handling for EstateIQ lead scoring.

All functions in this module use only standard-library types, NumPy, and Pandas
so serialized scikit-learn pipelines never depend on pickled custom classes.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

CATEGORICAL_COLUMNS = ["source", "property_type", "purpose", "timeline", "recency_bucket"]
NUMERIC_COLUMNS = [
    "budget_pkr",
    "log_budget",
    "has_email",
    "has_phone",
    "followups_done",
    "followups_capped",
    "days_since_last_contact",
    "has_last_contact",
]
ALL_MODEL_COLUMNS = CATEGORICAL_COLUMNS + NUMERIC_COLUMNS


def _clean_str(value: Any, default: str = "Unknown") -> str:
    if value is None:
        return default
    text = str(value).strip()
    if not text or text.lower() in {"nan", "none", "null"}:
        return default
    return text


def _clean_non_negative_float(value: Any, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(num) or num < 0:
        return default
    return num


def _clean_non_negative_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(num) or num < 0:
        return default
    return int(num)


def _clean_days(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num) or num < 0:
        return None
    return num


def _recency_bucket(days: float | None) -> str:
    if days is None:
        return "never"
    if days <= 3:
        return "fresh"
    if days <= 7:
        return "recent"
    if days <= 14:
        return "aging"
    return "stale"


def normalize_feature_record(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    """Normalize either camelCase API payloads or snake_case CSV rows into model features."""
    f = raw or {}
    source = _clean_str(f.get("source"))
    property_type = _clean_str(f.get("propertyType") if "propertyType" in f else f.get("property_type"))
    purpose = _clean_str(f.get("purpose"))
    timeline = _clean_str(f.get("timeline"))

    raw_budget = f.get("budget") if "budget" in f else f.get("budget_pkr")
    if raw_budget in (None, ""):
        raw_budget = f.get("budgetMax") or f.get("budgetMin") or 0
    budget = _clean_non_negative_float(raw_budget, 0.0)
    # Clip extreme budget outliers to the domain ceiling (350M PKR) to prevent linear extrapolation blowup
    budget_clipped = min(budget, 350_000_000.0)

    has_email_raw = f.get("hasEmail") if "hasEmail" in f else f.get("has_email")
    has_phone_raw = f.get("hasPhone") if "hasPhone" in f else f.get("has_phone")
    has_email = 1 if bool(has_email_raw and str(has_email_raw).strip() not in {"0", "false", "False"}) else 0
    has_phone = 1 if bool(has_phone_raw and str(has_phone_raw).strip() not in {"0", "false", "False"}) else 0

    raw_followups = f.get("followupsDone") if "followupsDone" in f else f.get("followups_done")
    followups_done = min(20, _clean_non_negative_int(raw_followups, 0))
    followups_capped = min(5, followups_done)

    raw_days = f.get("daysSinceLastContact") if "daysSinceLastContact" in f else f.get("days_since_last_contact")
    days = _clean_days(raw_days)
    if days is not None:
        days = min(days, 365.0)

    return {
        "source": source,
        "property_type": property_type,
        "purpose": purpose,
        "timeline": timeline,
        "recency_bucket": _recency_bucket(days),
        "budget_pkr": budget_clipped,
        "log_budget": math.log1p(budget_clipped),
        "has_email": float(has_email),
        "has_phone": float(has_phone),
        "followups_done": float(followups_done),
        "followups_capped": float(followups_capped),
        "days_since_last_contact": float(days) if days is not None else np.nan,
        "has_last_contact": 1.0 if days is not None else 0.0,
    }


def records_to_dataframe(records: Sequence[Mapping[str, Any]]) -> pd.DataFrame:
    """Convert a sequence of raw feature dicts/rows into a clean, column-ordered DataFrame."""
    normalized = [normalize_feature_record(r) for r in records]
    return pd.DataFrame(normalized, columns=ALL_MODEL_COLUMNS)
