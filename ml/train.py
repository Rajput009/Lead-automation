#!/usr/bin/env python3
"""Train, cross-validate, evaluate, and export the EstateIQ lead-scoring model.

Run from the project root:
    python -m ml.train
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    brier_score_loss,
    classification_report,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import StratifiedKFold, cross_validate, train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from .generate_synthetic import DEFAULT_ROWS, generate_dataset
from .pipeline import CATEGORICAL_COLUMNS, NUMERIC_COLUMNS, records_to_dataframe

ML_DIR = Path(__file__).resolve().parent
DEFAULT_DATA_PATH = ML_DIR / "data" / "leads_synthetic.csv"
ARTIFACTS_DIR = ML_DIR / "artifacts"
MODEL_PATH = ARTIFACTS_DIR / "lead_scoring_model.joblib"
METRICS_PATH = ARTIFACTS_DIR / "model_metrics.json"
REPORT_PATH = ARTIFACTS_DIR / "evaluation_report.md"

MODEL_VERSION = "ml-ensemble-v1.0"

_FEATURE_GROUP_MAP = {
    "source": "source",
    "property_type": "property_type",
    "purpose": "purpose",
    "timeline": "timeline",
    "recency_bucket": "days_since_last_contact",
    "days_since_last_contact": "days_since_last_contact",
    "has_last_contact": "days_since_last_contact",
    "budget_pkr": "budget_pkr",
    "log_budget": "budget_pkr",
    "has_email": "has_email",
    "has_phone": "has_phone",
    "followups_done": "followups_done",
    "followups_capped": "followups_done",
}


def build_preprocessor() -> ColumnTransformer:
    categorical_pipe = Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="constant", fill_value="Unknown")),
            ("encoder", OneHotEncoder(handle_unknown="ignore", sparse_output=False)),
        ]
    )
    numeric_pipe = Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
        ]
    )
    return ColumnTransformer(
        transformers=[
            ("cat", categorical_pipe, CATEGORICAL_COLUMNS),
            ("num", numeric_pipe, NUMERIC_COLUMNS),
        ],
        remainder="drop",
    )


def build_candidates(seed: int = 42) -> dict[str, tuple[str, Any]]:
    return {
        "logistic_regression": (
            "Logistic Regression (L2)",
            LogisticRegression(C=1.0, max_iter=1500, random_state=seed),
        ),
        "random_forest": (
            "Random Forest Classifier",
            RandomForestClassifier(
                n_estimators=250,
                max_depth=10,
                min_samples_leaf=5,
                random_state=seed,
                n_jobs=-1,
            ),
        ),
        "gradient_boosting": (
            "Gradient Boosting Classifier",
            GradientBoostingClassifier(
                n_estimators=200,
                learning_rate=0.05,
                max_depth=3,
                subsample=0.9,
                random_state=seed,
            ),
        ),
    }


def compute_grouped_feature_importance(
    pipeline: Pipeline,
    X_test: pd.DataFrame,
    y_test: np.ndarray,
    seed: int = 42,
) -> list[dict[str, Any]]:
    perm = permutation_importance(
        pipeline,
        X_test,
        y_test,
        n_repeats=10,
        random_state=seed,
        scoring="roc_auc",
        n_jobs=-1,
    )
    grouped: dict[str, float] = {}
    for col, imp in zip(X_test.columns, perm.importances_mean):
        group = _FEATURE_GROUP_MAP.get(col, col)
        grouped[group] = grouped.get(group, 0.0) + max(0.0, float(imp))
    total = sum(grouped.values())
    if total <= 0:
        return []
    ranked = [
        {"feature": feat, "importance": round(val / total, 4)}
        for feat, val in grouped.items()
        if val > 0
    ]
    ranked.sort(key=lambda item: item["importance"], reverse=True)
    return ranked


def run_edge_case_checks(pipeline: Pipeline) -> list[dict[str, Any]]:
    """Verify the trained pipeline handles malformed, missing, and extreme inputs cleanly."""
    cases = [
        ("empty_payload", {}),
        (
            "unknown_categories",
            {
                "source": "TikTok Ads",
                "propertyType": "Penthouse",
                "purpose": "Sublease",
                "timeline": "Next Decade",
                "budget": 25_000_000,
            },
        ),
        (
            "missing_contact_and_zero_budget",
            {
                "source": "Cold Call",
                "propertyType": "Plot",
                "purpose": "Rent",
                "timeline": "6+ Months",
                "budget": 0,
                "hasEmail": 0,
                "hasPhone": 0,
                "followupsDone": 0,
                "daysSinceLastContact": None,
            },
        ),
        (
            "negative_and_invalid_values",
            {
                "source": None,
                "propertyType": "",
                "budget": -500_000,
                "followupsDone": -3,
                "daysSinceLastContact": "invalid",
            },
        ),
        (
            "extreme_high_value_hot_lead",
            {
                "source": "Referral",
                "propertyType": "Commercial",
                "purpose": "Invest",
                "timeline": "Immediate",
                "budget": 5_000_000_000,
                "hasEmail": 1,
                "hasPhone": 1,
                "followupsDone": 12,
                "daysSinceLastContact": 0,
            },
        ),
    ]
    df = records_to_dataframe([payload for _, payload in cases])
    probs = pipeline.predict_proba(df)[:, 1]
    results = []
    for (name, _), prob in zip(cases, probs):
        p = float(prob)
        if not np.isfinite(p) or p < 0.0 or p > 1.0:
            raise ValueError(f"Edge-case '{name}' produced invalid probability: {p}")
        results.append({"case": name, "probability": round(p, 4), "score": int(round(p * 100))})
    return results


def train_and_evaluate(
    data_path: Path = DEFAULT_DATA_PATH,
    artifacts_dir: Path = ARTIFACTS_DIR,
    seed: int = 42,
    rows_if_missing: int = DEFAULT_ROWS,
) -> dict[str, Any]:
    if not data_path.exists():
        generate_dataset(rows=rows_if_missing, out_path=data_path)

    raw_df = pd.read_csv(data_path, keep_default_na=True)
    if "converted" not in raw_df.columns:
        raise ValueError(f"Dataset {data_path} is missing required 'converted' target column.")

    records = raw_df.to_dict(orient="records")
    X = records_to_dataframe(records)
    y = raw_df["converted"].astype(int).to_numpy()

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, stratify=y, random_state=seed
    )

    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=seed)
    cv_summary: dict[str, dict[str, float]] = {}
    trained_pipelines: dict[str, tuple[str, Pipeline]] = {}

    for key, (label, estimator) in build_candidates(seed=seed).items():
        pipe = Pipeline([("preprocessor", build_preprocessor()), ("classifier", estimator)])
        scores = cross_validate(
            pipe,
            X_train,
            y_train,
            cv=cv,
            scoring=["roc_auc", "accuracy", "f1"],
            n_jobs=-1,
        )
        cv_summary[key] = {
            "label": label,
            "cv_roc_auc": round(float(np.mean(scores["test_roc_auc"])), 4),
            "cv_accuracy": round(float(np.mean(scores["test_accuracy"])), 4),
            "cv_f1": round(float(np.mean(scores["test_f1"])), 4),
        }
        pipe.fit(X_train, y_train)
        trained_pipelines[key] = (label, pipe)

    best_key = max(
        cv_summary.keys(),
        key=lambda k: (cv_summary[k]["cv_roc_auc"], cv_summary[k]["cv_f1"], cv_summary[k]["cv_accuracy"]),
    )
    best_label, best_pipeline = trained_pipelines[best_key]

    y_prob = best_pipeline.predict_proba(X_test)[:, 1]
    y_pred = (y_prob >= 0.5).astype(int)

    accuracy = round(float(accuracy_score(y_test, y_pred)), 4)
    precision = round(float(precision_score(y_test, y_pred, zero_division=0)), 4)
    recall = round(float(recall_score(y_test, y_pred, zero_division=0)), 4)
    f1 = round(float(f1_score(y_test, y_pred, zero_division=0)), 4)
    roc_auc = round(float(roc_auc_score(y_test, y_prob)), 4)
    brier = round(float(brier_score_loss(y_test, y_prob)), 4)
    cm = confusion_matrix(y_test, y_pred).tolist()
    cls_report = classification_report(y_test, y_pred, digits=4)
    feature_importance = compute_grouped_feature_importance(best_pipeline, X_test, y_test, seed=seed)
    edge_checks = run_edge_case_checks(best_pipeline)

    trained_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    metrics_payload: dict[str, Any] = {
        "algorithm": best_label,
        "version": MODEL_VERSION,
        "evaluated": True,
        "trainingRows": int(len(X_train)),
        "testRows": int(len(X_test)),
        "accuracy": accuracy,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "rocAuc": roc_auc,
        "brierScore": brier,
        "confusionMatrix": cm,
        "trainedAt": trained_at,
        "featureImportance": feature_importance,
        "cvComparison": cv_summary,
        "edgeCaseChecks": edge_checks,
        "note": (
            f"Trained and evaluated on held-out test split ({len(X_test)} rows) from "
            f"{data_path.name} using 5-fold StratifiedKFold CV model selection."
        ),
    }

    artifacts_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(
        {
            "pipeline": best_pipeline,
            "model_version": MODEL_VERSION,
            "algorithm": best_label,
            "trained_at": trained_at,
        },
        artifacts_dir / "lead_scoring_model.joblib",
        compress=3,
    )
    (artifacts_dir / "model_metrics.json").write_text(json.dumps(metrics_payload, indent=2), encoding="utf-8")

    report_lines = [
        "# EstateIQ Lead Scoring Model Evaluation Report",
        "",
        f"- **Selected Model:** {best_label} (`{MODEL_VERSION}`)",
        f"- **Dataset:** `{data_path.name}` ({len(X):,} total rows: {len(X_train):,} train / {len(X_test):,} held-out test)",
        f"- **Trained At:** {trained_at}",
        "",
        "## 5-Fold Cross-Validation Comparison",
        "",
        "| Model | CV ROC-AUC | CV Accuracy | CV F1 |",
        "|---|---:|---:|---:|",
    ]
    for k, stats in cv_summary.items():
        mark = " **(selected)**" if k == best_key else ""
        report_lines.append(
            f"| {stats['label']}{mark} | {stats['cv_roc_auc']:.4f} | {stats['cv_accuracy']:.4f} | {stats['cv_f1']:.4f} |"
        )
    report_lines.extend(
        [
            "",
            "## Held-Out Test Set Metrics",
            "",
            f"- **Accuracy:** {accuracy:.4f}",
            f"- **Precision:** {precision:.4f}",
            f"- **Recall:** {recall:.4f}",
            f"- **F1 Score:** {f1:.4f}",
            f"- **ROC-AUC:** {roc_auc:.4f}",
            f"- **Brier Score:** {brier:.4f}",
            f"- **Confusion Matrix:** `{cm}`",
            "",
            "```text",
            cls_report.strip(),
            "```",
            "",
            "## Edge-Case Verification",
            "",
            "| Case | Probability | Score |",
            "|---|---:|---:|",
        ]
    )
    for ec in edge_checks:
        report_lines.append(f"| `{ec['case']}` | {ec['probability']:.4f} | {ec['score']} |")

    (artifacts_dir / "evaluation_report.md").write_text("\n".join(report_lines) + "\n", encoding="utf-8")
    return metrics_payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Train and evaluate EstateIQ ML lead scoring model.")
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA_PATH, help="Path to training CSV.")
    parser.add_argument("--artifacts", type=Path, default=ARTIFACTS_DIR, help="Directory for model artifacts.")
    parser.add_argument("--seed", type=int, default=42, help="Random seed.")
    args = parser.parse_args()

    result = train_and_evaluate(data_path=args.data, artifacts_dir=args.artifacts, seed=args.seed)
    print(f"Selected model: {result['algorithm']} ({result['version']})")
    print(
        f"Held-out metrics -> Accuracy: {result['accuracy']:.4f}, "
        f"Precision: {result['precision']:.4f}, Recall: {result['recall']:.4f}, "
        f"F1: {result['f1']:.4f}, ROC-AUC: {result['rocAuc']:.4f}"
    )
    print(f"Artifacts saved to {args.artifacts}")


if __name__ == "__main__":
    main()
