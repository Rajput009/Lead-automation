# Synthetic lead dataset

`data/leads_synthetic.csv` contains 5,000 generated rows for training and testing the ML pipeline. The CSV contains **no real people, contact information, or customer records**.

Generate the same seeded sample again from the repository root:

```bash
python3 ml/generate_synthetic.py
```

## Columns

| Column | Meaning |
|---|---|
| `lead_id` | Artificial `SYN-` identifier; not a CRM customer ID |
| `source` | Property lead acquisition channel |
| `property_type` | Apartment, House, Villa, Plot, or Commercial |
| `budget_pkr` | Synthetic budget in Pakistani rupees |
| `purpose` | Buy, Invest, or Rent |
| `timeline` | Immediate, 1–3 months, 3–6 months, or 6+ months |
| `has_email`, `has_phone` | Binary contact-availability flags; no addresses/numbers are stored |
| `followups_done` | Synthetic count of completed follow-ups |
| `days_since_last_contact` | Days since last contact; blank means no contact recorded |
| `converted` | Synthetic 0/1 target label generated probabilistically from the feature values |

The labels are generated from a rule-based logistic process loosely aligned with the frontend score preview, plus a small seeded random component. This makes the dataset useful for code exercises, testing a preprocessing pipeline, and demonstrating a train/test workflow. It is **not** a representative sample of any Pakistani property market and must not be used to claim real predictive accuracy or make business decisions.

Before a final FYP evaluation, replace or supplement this data with properly approved and documented data if available, agree on a realistic prediction target/window with the supervisor, split data without leakage, and report held-out results with class-wise metrics.
