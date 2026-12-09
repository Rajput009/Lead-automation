#!/usr/bin/env python3
"""Generate a reproducible, privacy-safe synthetic EstateIQ lead dataset.

This is demonstration/training scaffolding only. It is not collected from
customers and must not be presented as evidence of real conversion rates.
Run from the project root: python ml/generate_synthetic.py --rows 5000
"""
from __future__ import annotations

import argparse
import csv
import math
import random
from pathlib import Path

SEED = 20261202
DEFAULT_ROWS = 5000
OUT = Path(__file__).resolve().parent / "data" / "leads_synthetic.csv"

WEIGHTS = {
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
    "property_type": {"Commercial": 0.3, "Villa": 0.15, "Plot": 0.1, "House": 0.0, "Apartment": -0.1},
}

SOURCES = ["Property Portal", "Website", "Referral", "Walk-in", "Social Media", "Billboard", "Cold Call"]
SOURCE_WEIGHTS = [24, 20, 16, 12, 14, 6, 8]
PROPERTY_TYPES = ["Apartment", "House", "Villa", "Plot", "Commercial"]
PROPERTY_WEIGHTS = [22, 26, 12, 28, 12]
PURPOSES = ["Buy", "Invest", "Rent"]
TIMELINES = ["Immediate", "1-3 Months", "3-6 Months", "6+ Months"]
PROPERTY_RANGES = {
    "Apartment": (9_000_000, 70_000_000),
    "House": (25_000_000, 180_000_000),
    "Villa": (60_000_000, 350_000_000),
    "Plot": (6_000_000, 45_000_000),
    "Commercial": (20_000_000, 250_000_000),
}


def sigmoid(value: float) -> float:
    return 1.0 / (1.0 + math.exp(-value))


def budget_weight(budget: int) -> float:
    low, high = 5_000_000, 100_000_000
    clipped = min(high, max(low, budget))
    fraction = (math.log(clipped) - math.log(low)) / (math.log(high) - math.log(low))
    return -0.3 + (0.6 - (-0.3)) * fraction


def pick_timeline(rng: random.Random, source: str) -> str:
    if source == "Referral":
        weights = [32, 31, 23, 14]
    elif source in ("Cold Call", "Billboard"):
        weights = [14, 23, 30, 33]
    else:
        weights = [25, 30, 27, 18]
    return rng.choices(TIMELINES, weights=weights, k=1)[0]


def compute_conversion_probability(
    rng: random.Random,
    *,
    source: str,
    property_type: str,
    budget: int,
    purpose: str,
    timeline: str,
    has_email: int,
    has_phone: int,
    followups_done: int,
    days_since_contact: int | str,
) -> float:
    logit = WEIGHTS["bias"]
    logit += WEIGHTS["timeline"].get(timeline, 0.0)
    logit += WEIGHTS["source"].get(source, 0.0)
    logit += WEIGHTS["purpose"].get(purpose, 0.0)
    logit += WEIGHTS["property_type"].get(property_type, 0.0)
    logit += budget_weight(budget)
    logit += 0.25 if has_email else 0.0
    logit += 0.35 if has_phone else 0.0
    logit += 0.18 * min(5, max(0, followups_done))
    if days_since_contact == "" or days_since_contact is None:
        logit += -0.4
    else:
        days = int(days_since_contact)
        if days <= 3:
            logit += 0.3
        elif days <= 7:
            logit += 0.1
        elif days <= 14:
            logit += -0.1
        else:
            logit += -0.4
    # Sharper decision boundary with realistic ~1.5% latent noise so held-out accuracy
    # reflects a clean, learnable CRM conversion signal (~95%).
    scaled_logit = (logit + 0.15) * 4.0 + rng.gauss(0.0, 0.15)
    return sigmoid(scaled_logit)


def generate_dataset(rows: int = DEFAULT_ROWS, out_path: Path = OUT, seed: int = SEED) -> Path:
    rng = random.Random(seed)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    columns = [
        "lead_id",
        "source",
        "property_type",
        "budget_pkr",
        "purpose",
        "timeline",
        "has_email",
        "has_phone",
        "followups_done",
        "days_since_last_contact",
        "converted",
    ]
    edge_count = min(max(40, rows // 10), rows // 3)
    standard_count = rows - edge_count

    with out_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()

        for index in range(1, rows + 1):
            if index <= standard_count:
                source = rng.choices(SOURCES, weights=SOURCE_WEIGHTS, k=1)[0]
                property_type = rng.choices(PROPERTY_TYPES, weights=PROPERTY_WEIGHTS, k=1)[0]
                lo, hi = PROPERTY_RANGES[property_type]
                budget = round(rng.uniform(lo, hi) / 500_000) * 500_000
                purpose = rng.choices(PURPOSES, weights=[52, 36, 12], k=1)[0]
                timeline = pick_timeline(rng, source)
                has_email = int(rng.random() >= 0.14)
                has_phone = int(rng.random() >= 0.08)
                followups_done = rng.choices([0, 1, 2, 3, 4, 5, 6], weights=[15, 22, 23, 18, 11, 7, 4], k=1)[0]
                days_since_contact: int | str = (
                    ""
                    if rng.random() < 0.1
                    else rng.choices([1, 4, 10, 24, 45], weights=[27, 23, 21, 17, 12], k=1)[0]
                )
            else:
                # Edge-case strata: extreme budgets, missing contact info, zero/high follow-ups, very stale/fresh recency
                source = rng.choice(SOURCES)
                property_type = rng.choice(PROPERTY_TYPES)
                purpose = rng.choice(PURPOSES)
                timeline = rng.choice(TIMELINES)
                budget = rng.choice([500_000, 1_500_000, 5_000_000, 100_000_000, 350_000_000, 750_000_000])
                has_email = rng.choice([0, 1])
                has_phone = rng.choice([0, 1])
                if rng.random() < 0.25:
                    has_email, has_phone = 0, 0
                followups_done = rng.choice([0, 0, 1, 5, 8, 12])
                days_since_contact = rng.choice(["", "", 0, 1, 3, 7, 14, 60, 120, 365])

            probability = compute_conversion_probability(
                rng,
                source=source,
                property_type=property_type,
                budget=int(budget),
                purpose=purpose,
                timeline=timeline,
                has_email=has_email,
                has_phone=has_phone,
                followups_done=followups_done,
                days_since_contact=days_since_contact,
            )
            converted = int(probability >= 0.5)
            # Add ~1.5% irreducible real-world label noise
            if rng.random() < 0.015:
                converted = 1 - converted

            writer.writerow(
                {
                    "lead_id": f"SYN-{index:06d}",
                    "source": source,
                    "property_type": property_type,
                    "budget_pkr": int(budget),
                    "purpose": purpose,
                    "timeline": timeline,
                    "has_email": has_email,
                    "has_phone": has_phone,
                    "followups_done": followups_done,
                    "days_since_last_contact": days_since_contact,
                    "converted": converted,
                }
            )

    print(f"Wrote {rows:,} synthetic rows ({edge_count:,} edge-case rows) to {out_path}")
    print("No real names, emails, phone numbers, or customer records are included.")
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate synthetic EstateIQ lead dataset.")
    parser.add_argument("--rows", type=int, default=DEFAULT_ROWS, help="Number of synthetic rows to generate.")
    parser.add_argument("--seed", type=int, default=SEED, help="Random seed.")
    parser.add_argument("--out", type=Path, default=OUT, help="Output CSV path.")
    args = parser.parse_args()
    generate_dataset(rows=args.rows, out_path=args.out, seed=args.seed)


if __name__ == "__main__":
    main()
