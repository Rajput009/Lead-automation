# EstateIQ Project & Machine Learning Documentation

**Last updated:** 2026-12-06  
**Active model version:** `ml-ensemble-v1.0` (`Logistic Regression (L2)`)

---

## 1. Project Overview

EstateIQ is a full-stack real-estate CRM and analytics application consisting of:

- **Frontend (`index.html`, `login.html`, `register.html`, `pages/*.html`, `assets/js/*.js`):** Responsive Bootstrap/Chart.js UI for lead management, follow-ups, installment plans, payments, and analytics. Calls same-origin `/api/*` endpoints via `assets/js/api.js`.
- **Same-Origin Dev Proxy (`tools/dev-server.mjs`):** Serves allowlisted static frontend pages/assets and forwards `/api/*` requests to the Flask backend (`ESTATEIQ_API_TARGET`).
- **Backend API (`backend/app.py`, `backend/seed.py`, `backend/scoring.py`):** Flask + SQLite REST API with PBKDF2 password hashing, bearer-token sessions, role/ownership isolation, idempotent payments, and ML lead-conversion scoring.
- **ML Pipeline (`ml/`):** Synthetic dataset generator (`ml/generate_synthetic.py`), edge-case feature normalizer (`ml/pipeline.py`), training/evaluation pipeline (`ml/train.py`), Google Colab notebook (`ml/train_estateiq_colab.ipynb`), and exported artifacts (`ml/artifacts/`).

---

## 2. Training Data (`ml/data/leads_synthetic.csv`)

The dataset is generated reproducibly by `ml/generate_synthetic.py` (`SEED = 20261202`, `5,000` rows total):

- **4,500 standard rows:** Sampled from realistic Pakistani real-estate CRM distributions across sources (`Property Portal`, `Website`, `Referral`, `Walk-in`, `Social Media`, `Billboard`, `Cold Call`), property types (`Apartment`, `House`, `Villa`, `Plot`, `Commercial`), purposes (`Buy`, `Invest`, `Rent`), timelines (`Immediate`, `1-3 Months`, `3-6 Months`, `6+ Months`), budgets in PKR, contact flags (`has_email`, `has_phone`), follow-up counts (`0–6`), and contact recency (`days_since_last_contact`, including ~10% missing).
- **500 explicit edge-case rows:** Covers extreme budgets (`500,000` to `750,000,000` PKR), missing both email and phone (`has_email = 0, has_phone = 0`), zero and high follow-up counts (`0, 5, 8, 12`), and missing or very stale contact recency (`""`, `0`, `120`, `365` days).
- **Target (`converted`):** Binary `0/1` label (61.22% positive rate) generated from a calibrated logistic decision boundary (`scaled_logit = (logit + 0.15) * 4.0 + gauss(0, 0.15)`) with ~1.5% label noise.

> **Data caveat:** All rows are synthetic and non-PII (`SYN-` IDs, no real customer names, emails, or phones). Replace with approved historical CRM outcomes and re-evaluate before making production business claims.

---

## 3. Model & Feature Pipeline (`ml/pipeline.py`, `ml/train.py`)

### Feature Engineering & Edge-Case Hardening
`ml/pipeline.py` normalizes both camelCase API payloads and snake_case CSV rows into 13 model columns:
- **Categorical (`source`, `property_type`, `purpose`, `timeline`, `recency_bucket`):** Missing, null, or blank strings map to `"Unknown"`. `OneHotEncoder(handle_unknown="ignore")` prevents crashes on unseen categories at inference time.
- **Numeric (`budget_pkr`, `log_budget`, `has_email`, `has_phone`, `followups_done`, `followups_capped`, `days_since_last_contact`, `has_last_contact`):**
  - Non-numeric, `NaN`, `Inf`, and negative values are safely sanitized.
  - Domain clipping prevents linear extrapolation blowup on extreme inputs: `budget_pkr` is clipped to `[0, 350,000,000]`, `followups_done` to `[0, 20]`, and `days_since_last_contact` to `[0, 365]`.
  - Missing `days_since_last_contact` is imputed with the training median (`SimpleImputer(strategy="median")`) alongside an explicit `has_last_contact` indicator and `recency_bucket` (`never`, `fresh`, `recent`, `aging`, `stale`).
  - Numeric features are standardized via `StandardScaler()`.

### Why Logistic Regression (L2) Was Selected
Three candidate architectures were compared:
1. **Logistic Regression (L2, `C=1.0`)**
2. **Gradient Boosting Classifier** (`n_estimators=200`, `learning_rate=0.05`, `max_depth=3`)
3. **Random Forest Classifier** (`n_estimators=250`, `max_depth=10`, `min_samples_leaf=5`)

`Logistic Regression (L2)` achieved the highest cross-validated ROC-AUC (`0.9801`) and held-out ROC-AUC (`0.9851`) with well-calibrated probabilities (`Brier Score = 0.0402`), low inference latency, and high interpretability for tabular CRM data.

---

## 4. How We Trained the Model

1. **Stratified Split:** The 5,000-row dataset was split **80% training (4,000 rows)** and **20% strictly held-out test (1,000 rows)** using `train_test_split(..., stratify=y, random_state=42)`.
2. **Cross-Validation Model Selection:** Each candidate pipeline ran **5-fold `StratifiedKFold`** cross-validation (`shuffle=True, random_state=42`) on the 4,000 training rows, scored on `roc_auc`, `accuracy`, and `f1`.
3. **Execution Environments:**
   - **Google Colab (via `colab-mcp`):** Executed identically in the connected Colab notebook (`ml/train_estateiq_colab.ipynb`).
   - **Local Environment (`D:\estateiq-venv`):** Executed via `python -m ml.train`, exporting:
     - `ml/artifacts/lead_scoring_model.joblib`
     - `ml/artifacts/model_metrics.json`
     - `ml/artifacts/evaluation_report.md`

---

## 5. How We Evaluated the Model & Exact Scores

### 5-Fold Cross-Validation Comparison (4,000 Training Rows)

| Model | CV ROC-AUC | CV Accuracy | CV F1 |
|---|---:|---:|---:|
| **Logistic Regression (L2)** *(selected)* | **0.9801** | **0.9597** | **0.9674** |
| Gradient Boosting Classifier | 0.9706 | 0.9250 | 0.9398 |
| Random Forest Classifier | 0.9592 | 0.8977 | 0.9185 |

### Held-Out Test Set Scores (1,000 Unseen Rows)

| Metric | Score |
|---|---:|
| **Accuracy** | **0.9610** (96.10%) |
| **Precision** | **0.9704** (97.04%) |
| **Recall** | **0.9657** (96.57%) |
| **F1 Score** | **0.9681** (96.81%) |
| **ROC-AUC** | **0.9851** |
| **Brier Score** | **0.0402** |

**Confusion Matrix (`[[TN, FP], [FN, TP]]`):**
```text
[[370,  18],
 [ 21, 591]]
```

### Grouped Permutation Feature Importance (Held-Out Test Set)

| Feature | Normalized Importance |
|---|---:|
| `timeline` | 0.5086 (50.9%) |
| `source` | 0.1872 (18.7%) |
| `budget_pkr` | 0.1063 (10.6%) |
| `days_since_last_contact` | 0.0718 (7.2%) |
| `followups_done` | 0.0668 (6.7%) |
| `purpose` | 0.0227 (2.3%) |
| `property_type` | 0.0193 (1.9%) |
| `has_phone` | 0.0097 (1.0%) |
| `has_email` | 0.0076 (0.8%) |

---

## 6. How We Tested the Model & Full-Stack Integration

### Edge-Case Stress Tests (`ml/train.py` & Colab)
All 5 boundary/malformed cases returned finite probabilities in `[0.0, 1.0]` and scores in `[0, 100]`:

| Case | Probability | Score |
|---|---:|---:|
| `empty_payload` | 0.0000 | 0 |
| `unknown_categories` | 0.0014 | 0 |
| `missing_contact_and_zero_budget` | 0.0000 | 0 |
| `negative_and_invalid_values` | 0.0000 | 0 |
| `extreme_high_value_hot_lead` | 1.0000 | 100 |

### Automated Integration & Regression Suites
- **Backend (`D:\estateiq-venv\Scripts\python.exe -m unittest backend.test_backend`):** **8/8 tests passed**, covering `/api/health`, auth & role isolation, pagination, lead creation & scoring, installment plans & idempotent payments, `create_plan` validation rollback, follow-up audit attribution, `POST /api/ml/predict` and `GET /api/ml/metrics` (verifying `ml-ensemble-v1.0`, `evaluated: true`, API & direct edge-case inputs, 400 validation on negative/malformed numbers, `ESTATEIQ_USE_BASELINE=1` fallback, and metrics gating on an active model artifact).
- **Frontend (`npm test`):** **21/21 tests passed**, covering auth/remember-me storage, CSV formula neutralization & 5,000-row export cap, dev-server allowlist & API proxy, pagination, ownership transfer, payment idempotency, plan-stage eligibility, agent reassignment blocking, and mock scope/sort/pagination parity.

---

## 7. Backend Integration (`backend/scoring.py`)

- `backend/scoring.py` loads `ml/artifacts/lead_scoring_model.joblib` and `ml/artifacts/model_metrics.json` automatically (cached by file path and modification time).
- `POST /api/ml/predict` and lead creation/update routes return `probability`, `score` (`0–100`), `temperature` (`Hot >= 70`, `Warm >= 40`, `Cold < 40`), top 6 `factors`, and `modelVersion` (`ml-ensemble-v1.0`).
- `GET /api/ml/metrics` serves the held-out evaluation metrics and feature importance to the Analytics page (`pages/analytics.html`).
- Setting `ESTATEIQ_USE_BASELINE=1` (or removing the artifacts) cleanly falls back to `baseline-rules-v1`.
