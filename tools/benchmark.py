"""Reproducible API latency benchmark against a synthetic, realistically-sized database.

Usage:
    .venv/bin/python -m tools.benchmark            # default 20k leads
    .venv/bin/python -m tools.benchmark --leads 50000 --iterations 30

The benchmark never touches the configured database: it builds a scratch SQLite
file, seeds it directly (synthetic data only), and measures p50/p95 latency for
the endpoints the UI hits most often.
"""
from __future__ import annotations

import argparse
import os
import random
import sqlite3
import statistics
import tempfile
import time
from pathlib import Path

from backend.app import create_app
from backend.support.core import hash_password

AGENTS = ("u_ayesha", "u_hamza", "u_sara", "u_usman")
LOCATIONS = ("Lahore", "Islamabad", "Karachi", "Chakwal", "Rawalpindi", "Multan")
SOURCES = ("Website", "Referral", "Walk-in", "Social Media", "Billboard", "Cold Call", "Property Portal")
TYPES = ("House", "Flat", "Apartment", "Villa", "Plot", "Commercial")
STATUSES = ("New", "Contacted", "Qualified", "Site Visit", "Negotiation", "Booking", "Closed Won", "Closed Lost")
TEMPERATURES = ("Hot", "Warm", "Cold")


def build_database(path: Path, leads: int, followups_per_lead: float, payments: int, activities_per_lead: float) -> None:
    """Seed a scratch database directly with SQL so setup stays fast."""
    app = create_app({"DATABASE": str(path), "SEED_DEMO_DATA": False, "TESTING": True, "PASSWORD_ITERATIONS": 10_000})
    del app  # migrations have created the schema
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA synchronous = OFF")
    rng = random.Random(1234)
    now = "2026-12-01T09:00:00.000Z"

    conn.execute(
        """INSERT INTO users (id,name,email,password_hash,role,phone,title,active,created_at)
           VALUES ('u_admin','Bench Admin','admin@bench.test',?,'admin','','Administrator',1,?)""",
        (hash_password("Bench-Password-1", iterations=10_000), now),
    )
    for index, agent in enumerate(AGENTS):
        conn.execute(
            """INSERT INTO users (id,name,email,password_hash,role,phone,title,active,created_at)
               VALUES (?,?,?,?,'agent','','Sales Agent',1,?)""",
            (agent, f"Bench Agent {index}", f"agent{index}@bench.test", hash_password("Bench-Password-1", iterations=10_000), now),
        )

    lead_rows = []
    for index in range(leads):
        status = rng.choices(STATUSES, weights=(22, 18, 15, 10, 9, 8, 10, 8))[0]
        phone = f"+92 300 {rng.randint(1000000, 9999999)}"
        lead_rows.append(
            (
                f"lead_{index:06d}",
                f"Bench Lead {index}",
                f"lead{index}@example.com",
                phone,
                phone.replace(" ", "")[-10:],
                rng.choice(SOURCES),
                rng.choice(TYPES),
                f"{rng.choice(TYPES)} in {rng.choice(LOCATIONS)}",
                rng.choice(LOCATIONS),
                rng.randint(1_000_000, 20_000_000),
                rng.randint(20_000_000, 90_000_000),
                "Buy",
                rng.choice(("Immediate", "1-3 Months", "3-6 Months", "6+ Months")),
                status,
                rng.choices(TEMPERATURES, weights=(20, 40, 40))[0],
                rng.randint(0, 100),
                round(rng.random(), 4),
                "[]",
                "ml-ensemble-v1.0",
                rng.choice(AGENTS),
                "",
                f"2025-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}T09:00:00.000Z",
                now,
                None,
                rng.randint(0, 6),
            )
        )
    conn.executemany(
        """INSERT INTO leads (id,name,email,phone,phone_key,source,property_type,property_title,location,budget_min,budget_max,
                              purpose,timeline,status,temperature,score,probability,factors_json,model_version,agent_id,
                              notes,created_at,updated_at,last_contact_at,followups_done)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        lead_rows,
    )

    conn.executemany(
        """INSERT INTO followups (id,lead_id,agent_id,type,due_at,status,completed_at,outcome,notes,created_at,customer_response)
           VALUES (?,?,?,?,?,?,?,?,?,?,'')""",
        [
            (
                f"fu_{index}",
                lead_rows[index][0],
                lead_rows[index][18],
                rng.choice(("Call", "WhatsApp", "Email", "Meeting", "Site Visit")),
                f"2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}T07:00:00.000Z",
                rng.choices(("Pending", "Completed"), weights=(55, 45))[0],
                None,
                "",
                "Bench follow-up",
                now,
            )
            for index in range(min(int(leads * followups_per_lead), leads))
        ],
    )

    conn.executemany(
        """INSERT INTO activities (id,lead_id,agent_id,type,text,at) VALUES (?,?,?,?,?,?)""",
        [
            (
                f"act_{index}",
                lead_rows[rng.randrange(leads)][0],
                rng.choice(AGENTS),
                rng.choice(("lead_created", "stage_changed", "followup_completed", "payment_received")),
                f"Bench activity {index}",
                f"2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}T09:00:00.000Z",
            )
            for index in range(int(leads * activities_per_lead))
        ],
    )

    # A handful of properties so matching/deals have inventory.
    conn.executemany(
        """INSERT INTO properties (id,title,location,property_type,purpose,price,size,size_unit,bedrooms,
                                   features_json,status,image_url,created_at,updated_at)
           VALUES (?,?,?,?,'Buy',?,?, 'marla',3,'[]','Available','',?,?)""",
        [
            (f"prop_{index:04d}", f"Bench Property {index}", rng.choice(LOCATIONS), rng.choice(TYPES), rng.randint(5_000_000, 90_000_000), rng.randint(5, 40), now, now)
            for index in range(500)
        ],
    )

    # Installment plans + installments + payments for a slice of leads.
    plan_rows, installment_rows, payment_rows = [], [], []
    for index in range(min(payments // 12, 2_000)):
        lead = lead_rows[index]
        plan_id = f"plan_{index:05d}"
        plan_rows.append((plan_id, lead[0], lead[18], f"{rng.choice(TYPES)} in {lead[7]}", 12_000_000, 2_000_000, 10, "Monthly", "2025-06-01", "Active", now))
        for number in range(12):
            installment_rows.append((f"{plan_id}_i{number}", plan_id, number, f"2025-{(number % 12) + 1:02d}-01", 1_000_000, 0, "Pending", None))
    for index in range(payments):
        installment = installment_rows[index % len(installment_rows)]
        payment_rows.append(
            (f"pay_{index:06d}", installment[0], plan_rows[index % len(plan_rows)][0], plan_rows[index % len(plan_rows)][1],
             None, None, 500_000, "2026-01-15", "Bank Transfer", "", f"RCP-{index:08d}", now)
        )
    conn.executemany(
        """INSERT INTO installment_plans (id,lead_id,agent_id,property_title,total_amount,down_payment,
                                          installments_count,frequency,start_date,status,created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        plan_rows,
    )
    conn.executemany(
        """INSERT INTO installments (id,plan_id,number,due_date,amount,paid_amount,status,paid_date)
           VALUES (?,?,?,?,?,?,?,?)""",
        installment_rows,
    )
    conn.executemany(
        """INSERT INTO payments (id,installment_id,plan_id,lead_id,property_id,deal_id,amount,date,method,
                                 reference,receipt_no,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        payment_rows,
    )
    conn.commit()
    conn.close()


def measure(label: str, request, iterations: int, warmup: int = 2) -> tuple[str, float, float, int]:
    """Time ``request`` and return (label, p50 ms, p95 ms, status code)."""
    status = 0
    for _ in range(warmup):
        status = request().status_code
    samples = []
    for _ in range(iterations):
        started = time.perf_counter()
        response = request()
        samples.append((time.perf_counter() - started) * 1000)
        status = response.status_code
    samples.sort()
    p50 = statistics.median(samples)
    p95 = samples[min(len(samples) - 1, int(len(samples) * 0.95))]
    return label, p50, p95, status


def run(leads: int, iterations: int) -> int:
    with tempfile.TemporaryDirectory() as temp:
        db_path = Path(temp) / "bench.sqlite3"
        print(f"seeding {leads:,} leads ...", flush=True)
        build_database(db_path, leads, 1.5, 4_000, 2.0)

        app = create_app({"DATABASE": str(db_path), "TESTING": True, "PASSWORD_ITERATIONS": 10_000})
        client = app.test_client()
        login = client.post("/api/auth/login", json={"email": "admin@bench.test", "password": "Bench-Password-1"})
        assert login.status_code == 200, login.get_data(as_text=True)
        token = login.get_json()["token"]
        client.delete_cookie("estateiq_session", path="/")
        headers = {"Authorization": f"Bearer {token}"}
        first_lead = client.get("/api/leads?page=1&pageSize=1", headers=headers).get_json()["items"][0]["id"]

        cases = [
            ("GET /leads (page 1)", lambda: client.get("/api/leads?page=1&pageSize=25", headers=headers)),
            ("GET /leads (page 40)", lambda: client.get("/api/leads?page=40&pageSize=25", headers=headers)),
            ("GET /leads?sort=score", lambda: client.get("/api/leads?page=1&pageSize=25&sort=score", headers=headers)),
            ("GET /leads?q=Bench 12", lambda: client.get("/api/leads?page=1&pageSize=25&q=Bench%2012", headers=headers)),
            ("GET /leads (no pagination)", lambda: client.get("/api/leads", headers=headers)),
            ("GET /leads/{id}", lambda: client.get(f"/api/leads/{first_lead}", headers=headers)),
            ("GET /followups (pending)", lambda: client.get("/api/followups?status=Pending", headers=headers)),
            ("GET /activities?limit=20", lambda: client.get("/api/activities?limit=20", headers=headers)),
            ("GET /notifications", lambda: client.get("/api/notifications", headers=headers)),
            ("GET /payments", lambda: client.get("/api/payments?page=1&pageSize=25", headers=headers)),
            ("GET /installments/plans", lambda: client.get("/api/installments/plans?page=1&pageSize=25", headers=headers)),
            ("GET /leads/{id}/matches", lambda: client.get(f"/api/leads/{first_lead}/matches", headers=headers)),
            ("GET /health", lambda: client.get("/api/health")),
        ]

        print(f"\n{'endpoint':<32}{'p50':>9}{'p95':>9}   status")
        print("-" * 62)
        failures = 0
        for label, request in cases:
            name, p50, p95, status = measure(label, request, iterations)
            flag = "" if status == 200 else f"  <-- HTTP {status}"
            if status != 200:
                failures += 1
            print(f"{name:<32}{p50:>8.1f}ms{p95:>8.1f}ms   {status}{flag}")

        # Bulk operations are the slowest interactive paths; time a 200-row import.
        rows = [
            {
                "name": f"Import {index}",
                "phone": f"+92 311 {index:07d}",
                "source": "Website",
                "propertyType": "House",
                "location": "Lahore",
                "budgetMax": 20_000_000,
                "purpose": "Buy",
                "timeline": "Immediate",
            }
            for index in range(200)
        ]
        started = time.perf_counter()
        imported = client.post("/api/leads/import", json={"rows": rows}, headers=headers)
        elapsed = (time.perf_counter() - started) * 1000
        print(f"{'POST /leads/import (200 rows)':<32}{elapsed:>8.1f}ms{'':>9}   {imported.status_code}")
        return failures


def main() -> int:
    parser = argparse.ArgumentParser(description="EstateIQ API latency benchmark")
    parser.add_argument("--leads", type=int, default=20_000)
    parser.add_argument("--iterations", type=int, default=15)
    args = parser.parse_args()
    os.environ.setdefault("ESTATEIQ_LOG_LEVEL", "WARNING")
    return 1 if run(args.leads, args.iterations) else 0


if __name__ == "__main__":
    raise SystemExit(main())
