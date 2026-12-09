# EstateIQ Lead Scoring Model Evaluation Report

- **Selected Model:** Logistic Regression (L2) (`ml-ensemble-v1.0`)
- **Dataset:** `leads_synthetic.csv` (5,000 total rows: 4,000 train / 1,000 held-out test)
- **Trained At:** 2026-12-06T09:09:02Z

## 5-Fold Cross-Validation Comparison

| Model | CV ROC-AUC | CV Accuracy | CV F1 |
|---|---:|---:|---:|
| Logistic Regression (L2) **(selected)** | 0.9801 | 0.9597 | 0.9674 |
| Random Forest Classifier | 0.9592 | 0.8977 | 0.9185 |
| Gradient Boosting Classifier | 0.9706 | 0.9250 | 0.9398 |

## Held-Out Test Set Metrics

- **Accuracy:** 0.9610
- **Precision:** 0.9704
- **Recall:** 0.9657
- **F1 Score:** 0.9681
- **ROC-AUC:** 0.9851
- **Brier Score:** 0.0402
- **Confusion Matrix:** `[[370, 18], [21, 591]]`

```text
precision    recall  f1-score   support

           0     0.9463    0.9536    0.9499       388
           1     0.9704    0.9657    0.9681       612

    accuracy                         0.9610      1000
   macro avg     0.9584    0.9596    0.9590      1000
weighted avg     0.9611    0.9610    0.9610      1000
```

## Edge-Case Verification

| Case | Probability | Score |
|---|---:|---:|
| `empty_payload` | 0.0000 | 0 |
| `unknown_categories` | 0.0014 | 0 |
| `missing_contact_and_zero_budget` | 0.0000 | 0 |
| `negative_and_invalid_values` | 0.0000 | 0 |
| `extreme_high_value_hot_lead` | 1.0000 | 100 |
