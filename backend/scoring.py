"""Lead conversion scoring for EstateIQ.

Loads the trained scikit-learn model artifact from ``ml/artifacts/lead_scoring_model.joblib``
and held-out evaluation metrics from ``ml/artifacts/model_metrics.json`` when present.
Falls back transparently to the deterministic ``baseline-rules-v1`` scorer if no
trained artifact is available or when ``ESTATEIQ_USE_BASELINE=1`` is set.
"""
from __future__ import annotations

import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BASELINE_MODEL_VERSION = "baseline-rules-v1"
BASELINE_ALGORITHM = "Deterministic rules baseline (not trained ML)"

_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_MODEL_PATH = _ROOT / "ml" / "artifacts" / "lead_scoring_model.joblib"
_DEFAULT_METRICS_PATH = _ROOT / "ml" / "artifacts" / "model_metrics.json"

_MODEL_CACHE: dict[str, Any] = {"path": None, "mtime": None, "bundle": None}
_METRICS_CACHE: dict[str, Any] = {"path": None, "mtime": None, "data": None}

_WEIGHTS: dict[str, Any] = {
    "bias": -2.1,
    "timeline": {"Immediate": 1.25, "1-3 Months": 0.75, "3-6 Months": 0.1, "6+ Months": -0.6},
    "source": {
        "Referral": 0.95,
        "Walk-in": 0.7,
        "Property Portal": 0.45,
        "Website": 0.3,
        "Social Media": 0.0,
        "Billboard": -0.2,
        "Cold Call": -0.55,
    },
    "purpose": {"Invest": 0.35, "Buy": 0.15, "Rent": -0.1},
    "propertyType": {"Commercial": 0.3, "Villa": 0.15, "Plot": 0.1, "House": 0.0, "Apartment": -0.1},
    "budget": {"min": 5_000_000, "max": 100_000_000, "low": -0.3, "high": 0.6},
    "email": 0.25,
    "phone": 0.35,
    "perFollowup": 0.18,
    "maxFollowups": 5,
}


def _use_baseline_only() -> bool:
    return os.environ.get("ESTATEIQ_USE_BASELINE", "").strip() in {"1", "true", "True", "yes"}


def _load_model_bundle() -> dict[str, Any] | None:
    if _use_baseline_only():
        return None
    model_path = Path(os.environ.get("ESTATEIQ_MODEL_PATH", str(_DEFAULT_MODEL_PATH)))
    if not model_path.exists():
        return None
    try:
        mtime = model_path.stat().st_mtime
        if _MODEL_CACHE["path"] == str(model_path) and _MODEL_CACHE["mtime"] == mtime:
            return _MODEL_CACHE["bundle"]
        import joblib

        bundle = joblib.load(model_path)
        _MODEL_CACHE.update({"path": str(model_path), "mtime": mtime, "bundle": bundle})
        return bundle
    except Exception:
        return None


def _load_metrics_json() -> dict[str, Any] | None:
    if _use_baseline_only():
        return None
    metrics_path = Path(os.environ.get("ESTATEIQ_METRICS_PATH", str(_DEFAULT_METRICS_PATH)))
    if not metrics_path.exists():
        return None
    try:
        mtime = metrics_path.stat().st_mtime
        if _METRICS_CACHE["path"] == str(metrics_path) and _METRICS_CACHE["mtime"] == mtime:
            return _METRICS_CACHE["data"]
        data = json.loads(metrics_path.read_text(encoding="utf-8"))
        _METRICS_CACHE.update({"path": str(metrics_path), "mtime": mtime, "data": data})
        return data
    except Exception:
        return None


def get_active_model_version() -> str:
    bundle = _load_model_bundle()
    if bundle and bundle.get("model_version"):
        return str(bundle["model_version"])
    return BASELINE_MODEL_VERSION


MODEL_VERSION = get_active_model_version()


def _budget_weight(value: float) -> float:
    cfg = _WEIGHTS["budget"]
    try:
        budget = float(value or 0)
    except (TypeError, ValueError):
        budget = 0.0
    if not math.isfinite(budget) or budget < 0:
        budget = 0.0
    budget = max(cfg["min"], min(cfg["max"], budget))
    fraction = (math.log(budget) - math.log(cfg["min"])) / (math.log(cfg["max"]) - math.log(cfg["min"]))
    return cfg["low"] + (cfg["high"] - cfg["low"]) * fraction


def _recency_weight(days: int | None) -> float:
    if days is None:
        return -0.4
    if days <= 3:
        return 0.3
    if days <= 7:
        return 0.1
    if days <= 14:
        return -0.1
    return -0.4


def _money_label(value: float) -> str:
    if not value or not math.isfinite(value) or value <= 0:
        return "Unknown"
    amount = round(value / 1_000_000 * 10) / 10
    shown = f"{amount:.1f}".rstrip("0").rstrip(".")
    return f"PKR {shown}M"


def _extract_explainable_factors(f: dict[str, Any]) -> tuple[list[dict[str, Any]], float]:
    timeline = str(f.get("timeline") or "Unknown").strip() or "Unknown"
    source = str(f.get("source") or "Unknown").strip() or "Unknown"
    purpose = str(f.get("purpose") or "Unknown").strip() or "Unknown"
    property_type = str(f.get("propertyType") or "Unknown").strip() or "Unknown"
    try:
        budget = float(f.get("budget") or 0)
        if not math.isfinite(budget) or budget < 0:
            budget = 0.0
    except (TypeError, ValueError):
        budget = 0.0
    try:
        followups = max(0, int(float(f.get("followupsDone") or 0)))
    except (TypeError, ValueError):
        followups = 0
    raw_days = f.get("daysSinceLastContact")
    try:
        if raw_days is None or raw_days == "":
            days = None
        else:
            parsed_days = float(raw_days)
            days = None if (not math.isfinite(parsed_days) or parsed_days < 0) else int(parsed_days)
    except (TypeError, ValueError):
        days = None
    has_email = bool(f.get("hasEmail") and str(f.get("hasEmail")).strip() not in {"0", "false", "False"})
    has_phone = bool(f.get("hasPhone") and str(f.get("hasPhone")).strip() not in {"0", "false", "False"})

    contributions = [
        ("Timeline", timeline, _WEIGHTS["timeline"].get(timeline, 0.0)),
        ("Lead source", source, _WEIGHTS["source"].get(source, 0.0)),
        ("Budget", _money_label(budget), _budget_weight(budget)),
        ("Purpose", purpose, _WEIGHTS["purpose"].get(purpose, 0.0)),
        ("Property type", property_type, _WEIGHTS["propertyType"].get(property_type, 0.0)),
        ("Email on file", "Yes" if has_email else "No", _WEIGHTS["email"] if has_email else 0.0),
        ("Phone on file", "Yes" if has_phone else "No", _WEIGHTS["phone"] if has_phone else 0.0),
        ("Follow-ups completed", str(followups), _WEIGHTS["perFollowup"] * min(_WEIGHTS["maxFollowups"], followups)),
        ("Last contact", "Never" if days is None else f"{days} days ago", _recency_weight(days)),
    ]
    logit = _WEIGHTS["bias"] + sum(weight for _, _, weight in contributions)
    factors = [
        {"label": label, "value": value, "impact": round(weight, 2)}
        for label, value, weight in contributions
        if weight
    ]
    factors.sort(key=lambda item: abs(item["impact"]), reverse=True)
    return factors[:6], logit


def predict(features: dict[str, Any] | None, *, hot_threshold: int = 70, warm_threshold: int = 40) -> dict[str, Any]:
    """Return conversion probability, 0-100 score, temperature band, and top factors."""
    f = features or {}
    factors, fallback_logit = _extract_explainable_factors(f)

    bundle = _load_model_bundle()
    model_version = BASELINE_MODEL_VERSION
    probability: float | None = None

    if bundle and bundle.get("pipeline") is not None:
        try:
            from ml.pipeline import records_to_dataframe

            df = records_to_dataframe([f])
            raw_prob = float(bundle["pipeline"].predict_proba(df)[0, 1])
            if math.isfinite(raw_prob):
                probability = max(0.0, min(1.0, raw_prob))
                model_version = str(bundle.get("model_version") or "ml-ensemble-v1.0")
        except Exception:
            probability = None

    if probability is None:
        probability = 1.0 / (1.0 + math.exp(-fallback_logit))
        model_version = BASELINE_MODEL_VERSION

    score = max(0, min(100, int(math.floor(probability * 100 + 0.5))))
    temperature = "Hot" if score >= hot_threshold else "Warm" if score >= warm_threshold else "Cold"
    return {
        "probability": round(probability, 4),
        "score": score,
        "temperature": temperature,
        "factors": factors,
        "modelVersion": model_version,
    }


def features_from_lead(lead: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
    """Build the nine model input features from a persisted camelCase lead."""
    last_contact = lead.get("lastContactAt")
    days: int | None = None
    if last_contact:
        try:
            value = datetime.fromisoformat(str(last_contact).replace("Z", "+00:00"))
            if value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            current = now or datetime.now(timezone.utc)
            if current.tzinfo is None:
                current = current.replace(tzinfo=timezone.utc)
            days = max(0, int((current - value.astimezone(timezone.utc)).total_seconds() / 86_400 + 0.5))
        except (TypeError, ValueError, OverflowError):
            days = None
    return {
        "source": lead.get("source") or "",
        # Flat has a distinct matching type; map it explicitly to the existing trained Apartment category.
        "propertyType": "Apartment" if str(lead.get("propertyType") or "").strip().lower() == "flat" else (lead.get("propertyType") or ""),
        "budget": lead.get("budgetMax") or lead.get("budgetMin") or 0,
        "purpose": lead.get("purpose") or "",
        "timeline": lead.get("timeline") or "",
        "hasEmail": 1 if lead.get("email") else 0,
        "hasPhone": 1 if lead.get("phone") else 0,
        "followupsDone": int(lead.get("followupsDone") or 0),
        "daysSinceLastContact": days,
    }


def metrics() -> dict[str, Any]:
    """Return held-out evaluation metrics for the active ML model, or honest baseline status."""
    loaded = _load_metrics_json()
    if loaded and loaded.get("evaluated") is True and _load_model_bundle():
        return {
            "algorithm": loaded.get("algorithm", "Trained ML Model"),
            "version": loaded.get("version", get_active_model_version()),
            "evaluated": True,
            "trainingRows": int(loaded.get("trainingRows") or 0),
            "testRows": int(loaded.get("testRows") or 0),
            "accuracy": loaded.get("accuracy"),
            "precision": loaded.get("precision"),
            "recall": loaded.get("recall"),
            "f1": loaded.get("f1"),
            "rocAuc": loaded.get("rocAuc"),
            "trainedAt": loaded.get("trainedAt"),
            "featureImportance": loaded.get("featureImportance") or [],
            "note": loaded.get("note", "Evaluated on held-out test split."),
        }
    return {
        "algorithm": BASELINE_ALGORITHM,
        "version": BASELINE_MODEL_VERSION,
        "evaluated": False,
        "trainingRows": 0,
        "testRows": 0,
        "accuracy": None,
        "precision": None,
        "recall": None,
        "f1": None,
        "rocAuc": None,
        "trainedAt": None,
        "featureImportance": [],
        "note": "This transparent scoring baseline is not a trained machine-learning model. Run `python -m ml.train` to train and evaluate the ML model.",
    }
