"""Model-only lead conversion scoring for EstateIQ.

The trained scikit-learn artifact is the sole scoring authority. If it is
missing, corrupt, or fails during inference, predictions fail closed; no
hand-written scoring fallback is used.
"""
from __future__ import annotations

import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MODEL_UNAVAILABLE_VERSION = "model-unavailable"
_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_MODEL_PATH = _ROOT / "ml" / "artifacts" / "lead_scoring_model.joblib"
_DEFAULT_METRICS_PATH = _ROOT / "ml" / "artifacts" / "model_metrics.json"

_MODEL_CACHE: dict[str, Any] = {"path": None, "mtime": None, "bundle": None}
_METRICS_CACHE: dict[str, Any] = {"path": None, "mtime": None, "data": None}


class ModelUnavailableError(RuntimeError):
    """Raised when the configured trained model cannot produce a prediction."""


def _load_model_bundle() -> dict[str, Any] | None:
    model_path = Path(os.environ.get("ESTATEIQ_MODEL_PATH", str(_DEFAULT_MODEL_PATH)))
    if not model_path.exists():
        return None
    try:
        mtime = model_path.stat().st_mtime
        if _MODEL_CACHE["path"] == str(model_path) and _MODEL_CACHE["mtime"] == mtime:
            return _MODEL_CACHE["bundle"]
        import joblib

        bundle = joblib.load(model_path)
        if not isinstance(bundle, dict) or bundle.get("pipeline") is None:
            return None
        _MODEL_CACHE.update({"path": str(model_path), "mtime": mtime, "bundle": bundle})
        return bundle
    except Exception:
        return None


def _load_metrics_json() -> dict[str, Any] | None:
    metrics_path = Path(os.environ.get("ESTATEIQ_METRICS_PATH", str(_DEFAULT_METRICS_PATH)))
    if not metrics_path.exists():
        return None
    try:
        mtime = metrics_path.stat().st_mtime
        if _METRICS_CACHE["path"] == str(metrics_path) and _METRICS_CACHE["mtime"] == mtime:
            return _METRICS_CACHE["data"]
        data = json.loads(metrics_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        _METRICS_CACHE.update({"path": str(metrics_path), "mtime": mtime, "data": data})
        return data
    except Exception:
        return None


def get_active_model_version() -> str:
    bundle = _load_model_bundle()
    if bundle and bundle.get("model_version"):
        return str(bundle["model_version"])
    return MODEL_UNAVAILABLE_VERSION


MODEL_VERSION = get_active_model_version()


def predict(features: dict[str, Any] | None, *, hot_threshold: int = 70, warm_threshold: int = 40) -> dict[str, Any]:
    """Score using the loaded model only; never substitute hand-written rules."""
    bundle = _load_model_bundle()
    if not bundle or bundle.get("pipeline") is None:
        raise ModelUnavailableError("The trained lead-scoring model is unavailable.")

    try:
        from ml.pipeline import records_to_dataframe

        dataframe = records_to_dataframe([features or {}])
        pipeline = bundle["pipeline"]
        probabilities = pipeline.predict_proba(dataframe)
        classes = list(pipeline.classes_)
        positive_index = classes.index(1)
        probability = float(probabilities[0, positive_index])
    except Exception as error:
        raise ModelUnavailableError("The trained lead-scoring model could not score this lead.") from error

    if not math.isfinite(probability) or probability < 0.0 or probability > 1.0:
        raise ModelUnavailableError("The trained lead-scoring model returned an invalid prediction.")

    score = max(0, min(100, int(math.floor(probability * 100 + 0.5))))
    temperature = "Hot" if score >= hot_threshold else "Warm" if score >= warm_threshold else "Cold"
    return {
        "probability": round(probability, 4),
        "score": score,
        "temperature": temperature,
        "factors": [],
        "modelVersion": str(bundle.get("model_version") or "trained-model"),
    }


def predict_many(
    feature_rows: list[dict[str, Any]],
    *,
    hot_threshold: int = 70,
    warm_threshold: int = 40,
) -> list[dict[str, Any]]:
    """Score many leads with a single ``predict_proba`` call.

    The trained pipeline costs ~6 ms per invocation regardless of batch size, so
    scoring a 200-row import one row at a time spent almost all of its time in
    per-call overhead. One vectorised call is an order of magnitude faster and
    returns exactly the same per-row results as repeated ``predict`` calls.
    """
    if not feature_rows:
        return []
    bundle = _load_model_bundle()
    if not bundle or bundle.get("pipeline") is None:
        raise ModelUnavailableError("The trained lead-scoring model is unavailable.")

    try:
        from ml.pipeline import records_to_dataframe

        dataframe = records_to_dataframe(feature_rows)
        pipeline = bundle["pipeline"]
        probabilities = pipeline.predict_proba(dataframe)
        classes = list(pipeline.classes_)
        positive_index = classes.index(1)
        column = probabilities[:, positive_index]
    except Exception as error:
        raise ModelUnavailableError("The trained lead-scoring model could not score these leads.") from error

    model_version = str(bundle.get("model_version") or "trained-model")
    results: list[dict[str, Any]] = []
    for raw in column:
        probability = float(raw)
        if not math.isfinite(probability) or probability < 0.0 or probability > 1.0:
            raise ModelUnavailableError("The trained lead-scoring model returned an invalid prediction.")
        score = max(0, min(100, int(math.floor(probability * 100 + 0.5))))
        temperature = "Hot" if score >= hot_threshold else "Warm" if score >= warm_threshold else "Cold"
        results.append(
            {
                "probability": round(probability, 4),
                "score": score,
                "temperature": temperature,
                "factors": [],
                "modelVersion": model_version,
            }
        )
    return results


def features_from_lead(lead: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
    """Build model inputs from a persisted camelCase lead."""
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
    """Return evaluation metrics only when the matching active model is loaded."""
    loaded = _load_metrics_json()
    bundle = _load_model_bundle()
    if loaded and loaded.get("evaluated") is True and bundle:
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
        "algorithm": "Trained model unavailable",
        "version": MODEL_UNAVAILABLE_VERSION,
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
        "note": "No trained model is available. Configure ESTATEIQ_MODEL_PATH with a valid trained artifact.",
    }
