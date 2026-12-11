"""Machine-learning scoring endpoints."""
from __future__ import annotations

import math

from flask import Flask, current_app, jsonify

from ..scoring import metrics as model_metrics, predict
from ..support.core import ApiError, parse_integer, parse_json_object, require_auth

# Categorical scoring inputs. Unseen *string* categories are intentionally
# accepted (the trained pipeline normalises them, and scoring a "what-if" lead
# with a new source is a supported preview); non-string values are rejected
# because they would otherwise be coerced into a meaningless category and
# return a misleading score.
PREDICT_CATEGORICAL_FIELDS = ("source", "propertyType", "purpose", "timeline")
MAX_CATEGORY_LENGTH = 100

def register_ml_routes(app: Flask) -> None:
    @app.post("/api/ml/predict")
    @require_auth
    def predict_lead():
        features = parse_json_object()
        for field in PREDICT_CATEGORICAL_FIELDS:
            value = features.get(field)
            if value in (None, ""):
                continue
            if not isinstance(value, str):
                raise ApiError(f"{field} must be a text value.", 400)
            if len(value) > MAX_CATEGORY_LENGTH:
                raise ApiError(f"{field} must be {MAX_CATEGORY_LENGTH} characters or fewer.", 400)
        for name in ("budget", "followupsDone", "daysSinceLastContact"):
            value = features.get(name)
            if value is None or value == "":
                continue
            if name == "budget":
                try:
                    numeric = float(value)
                except (TypeError, ValueError):
                    raise ApiError("budget must be a non-negative number.") from None
                if not math.isfinite(numeric) or numeric < 0:
                    raise ApiError("budget must be a non-negative number.")
            else:
                parse_integer(value, name, minimum=0, maximum=100_000)
        result = predict(
            features,
            hot_threshold=current_app.config["HOT_SCORE_THRESHOLD"],
            warm_threshold=current_app.config["WARM_SCORE_THRESHOLD"],
        )
        return jsonify(result)

    @app.get("/api/ml/metrics")
    @require_auth
    def get_model_metrics():
        return jsonify(model_metrics())
