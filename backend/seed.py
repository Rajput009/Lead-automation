"""Seed the local SQLite database with reproducible, fictional demo CRM records."""
from __future__ import annotations

import csv
import json
import random
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from .scoring import MODEL_VERSION, features_from_lead, predict

DEMO_USERS = [
    {"id": "u_admin", "name": "Bilal Ahmed", "email": "admin@estateiq.com", "password": "Admin@123", "role": "admin", "phone": "+92 300 1112233", "title": "Managing Director"},
    {"id": "u_ayesha", "name": "Ayesha Khan", "email": "ayesha@estateiq.com", "password": "Agent@123", "role": "agent", "phone": "+92 301 2345678", "title": "Senior Sales Agent"},
    {"id": "u_hamza", "name": "Hamza Tariq", "email": "hamza@estateiq.com", "password": "Agent@123", "role": "agent", "phone": "+92 302 3456789", "title": "Sales Agent"},
    {"id": "u_sara", "name": "Sara Mahmood", "email": "sara@estateiq.com", "password": "Agent@123", "role": "agent", "phone": "+92 303 4567890", "title": "Sales Agent"},
    {"id": "u_usman", "name": "Usman Raza", "email": "usman@estateiq.com", "password": "Agent@123", "role": "agent", "phone": "+92 304 5678901", "title": "Sales Agent"},
]

_LEAD_NAMES = [
    "Ahmed Raza", "Fatima Zahra", "Muhammad Usman", "Zainab Bibi", "Ali Haider", "Bilal Sheikh", "Hina Tariq", "Kamran Malik",
    "Sadia Islam", "Farhan Siddiqui", "Ayesha Siddiqua", "Omer Farooq", "Nida Javed", "Salman Qureshi", "Rabia Basri", "Taimoor Khan",
    "Amna Sheikh", "Waleed Akram", "Sanaullah Khan", "Iqra Rasheed", "Danish Iqbal", "Mahnoor Shah", "Shahzaib Alam", "Anamta Tariq",
    "Haris Javed", "Komal Pasha", "Zeeshan Haider", "Maryam Siddiqui", "Adeel Chaudhry", "Bushra Aftab", "Naveed Aslam", "Saima Bibi",
    "Rizwan Ali", "Nazia Kausar", "Faisal Karim", "Amina Gul", "Junaid Akhtar", "Sehrish Nadeem", "Kashif Mehmood", "Rabiya Noor",
    "Sohail Anjum", "Huma Qasim", "Asadullah Khan", "Sana Jabeen", "Waqas Ahmad", "Tehmina Durrani", "Shazia Kausar", "Mubashir Ali",
    "Lubna Zafar", "Khawaja Saad", "Noman Siddiqui", "Palwasha Khan", "Arslan Qadir", "Humaira Sheikh", "Tariq Mehmood", "Zoya Khan",
    "Saad Rafique", "Maira Hussain", "Rehan Baig", "Anila Raza",
]
_LOCATIONS = [
    "DHA Phase 6, Lahore", "Bahria Town, Lahore", "Gulberg III, Lahore", "Johar Town, Lahore", "Model Town, Lahore",
    "F-10, Islamabad", "F-7, Islamabad", "Bahria Enclave, Islamabad", "Blue Area, Islamabad", "DHA Phase 2, Karachi",
    "Clifton, Karachi", "Chakwal City", "Rawalpindi", "Faisalabad", "Multan", "Gujranwala",
]
_TYPE_SIZES = {
    "Apartment": ["2 Bed Apartment", "3 Bed Apartment", "Penthouse Apartment"],
    "House": ["5 Marla House", "10 Marla House", "1 Kanal House"],
    "Villa": ["1 Kanal Villa", "2 Kanal Villa"],
    "Plot": ["5 Marla Plot", "10 Marla Plot", "1 Kanal Plot"],
    "Commercial": ["Shop", "Office", "Plaza"],
}
_STATUS_WEIGHTS = [("New", 22), ("Contacted", 20), ("Qualified", 16), ("Site Visit", 14), ("Negotiation", 10), ("Closed Won", 12), ("Closed Lost", 6)]
_STATUS_AGE = {"New": (0, 25), "Contacted": (2, 60), "Qualified": (5, 90), "Site Visit": (10, 120), "Negotiation": (20, 160), "Closed Won": (60, 330), "Closed Lost": (30, 240)}
_FOLLOWUP_TYPES = ["Call", "WhatsApp", "Email", "Meeting", "Site Visit"]
_FOLLOWUP_NOTES = [
    "Share the updated price list and floor plan.", "Confirm the site visit time.", "Explain the installment plan and down payment.",
    "Ask about the preferred payment method.", "Follow up on the documents sent last time.", "Discuss the discount options with the manager.",
    "Send the location pin and directions.",
]
_OUTCOMES = ["Interested, requested details", "Call not answered", "Site visit confirmed", "Asked to call back later", "Sent brochure and price list", "Negotiating on price", "Not interested anymore", "Documents shared"]
_METHODS = ["Bank Transfer", "Cash", "Card", "Cheque"]
_AGENT_IDS = ["u_ayesha", "u_hamza", "u_sara", "u_usman"]
_PAKISTAN = ZoneInfo("Asia/Karachi")


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _local_now(now: datetime) -> datetime:
    return now.astimezone(_PAKISTAN)


def _add_months(value: date, months: int) -> date:
    month = value.month - 1 + months
    year = value.year + month // 12
    month = month % 12 + 1
    import calendar
    day = min(value.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _slug(name: str) -> str:
    return re.sub(r"[^a-z]+", ".", name.lower()).strip(".")


def ensure_demo_users(conn: sqlite3.Connection, password_hasher: Callable[[str], str], *, iterations: int) -> None:
    created_at = _iso(datetime.now(timezone.utc) - timedelta(days=400))
    for user in DEMO_USERS:
        conn.execute(
            """INSERT OR IGNORE INTO users
               (id,name,email,password_hash,role,phone,title,active,created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (user["id"], user["name"], user["email"], password_hasher(user["password"], iterations=iterations), user["role"], user["phone"], user["title"], 1, created_at),
        )


def seed_demo_data(
    conn: sqlite3.Connection,
    *,
    csv_path: Path,
    password_hasher: Callable[[str], str],
    iterations: int,
    seed_users: bool = True,
    commit: bool = True,
) -> None:
    """Insert users plus 60 reproducible synthetic leads and linked CRM records."""
    if seed_users:
        ensure_demo_users(conn, password_hasher, iterations=iterations)

    path = Path(csv_path)
    if not path.is_file():
        raise FileNotFoundError(f"Synthetic lead CSV not found at {path}; regenerate it with `npm run data:synthetic`.")
    with path.open("r", encoding="utf-8", newline="") as handle:
        csv_rows = list(csv.DictReader(handle))
    if len(csv_rows) < 60:
        raise ValueError("The synthetic training CSV must contain at least 60 rows to seed the demo CRM.")

    rng = random.Random(20261202)
    sample = rng.sample(csv_rows, 60)
    now_utc = datetime.now(timezone.utc)
    now_local = _local_now(now_utc)
    today_local = now_local.date()
    status_choices = [item[0] for item in _STATUS_WEIGHTS]
    status_weights = [item[1] for item in _STATUS_WEIGHTS]
    agent_weights = [30, 26, 24, 20]
    note_texts = [
        "Looking for a corner unit; prefers possession-ready.", "Wants to visit the site this weekend with family.",
        "Comparing prices with a similar listing nearby.", "Needs payment-plan details before deciding.",
        "Interested in rental yield; budget is flexible.", "Relocating and prefers a straightforward closing.",
        "Prefers a quiet street close to local amenities.", "Asked for payment-plan details on WhatsApp.",
        "Only interested if the price is negotiable.", "Wants to review the proposal with family.",
        "Can arrange a down payment after reviewing the schedule.", "Looking for a long-term property investment.",
    ]
    leads: list[dict] = []
    users_by_id = {row["id"]: row for row in conn.execute("SELECT id,name FROM users WHERE active=1")}
    # Phase 1 demo campaign (attribution target for ~1/3 of the leads).
    seed_now = _iso(now_utc)
    conn.execute(
        """INSERT INTO campaigns (id,name,source,status,notes,created_by,created_at,updated_at)
           VALUES (?,?,?,?,?,?,?,?)""",
        ("camp_winter", "Winter Property Drive", "Social Media", "Active",
         "Seasonal campaign — Phase 1 demo attribution.", "u_admin", seed_now, seed_now),
    )
    _TASK_TITLES = [
        "Send brochure and price list", "Confirm the site visit", "Call back after 6pm",
        "Share the installment plan", "Follow up on the inquiry",
    ]
    for index, source_row in enumerate(sample):
        lead_id = f"lead_{1001 + index}"
        name = _LEAD_NAMES[index]
        status = rng.choices(status_choices, weights=status_weights, k=1)[0]
        property_type = source_row.get("property_type") or "House"
        if property_type not in _TYPE_SIZES:
            property_type = "House"
        location = rng.choice(_LOCATIONS)
        title = rng.choice(_TYPE_SIZES[property_type])
        if property_type == "Commercial":
            property_title = f"{title} – {location}"
        else:
            property_title = f"{title} – {location}"
        budget_max = max(1, int(float(source_row.get("budget_pkr") or 0)))
        budget_min = int(round(budget_max * rng.uniform(0.8, 0.9) / 500_000) * 500_000)
        budget_min = min(budget_min, budget_max)
        agent_id = rng.choices(_AGENT_IDS, weights=agent_weights, k=1)[0]
        timeline = source_row.get("timeline") or "1-3 Months"
        source = source_row.get("source") or "Referral"
        purpose = source_row.get("purpose") or "Buy"
        age_days = rng.randint(*_STATUS_AGE.get(status, (5, 90)))
        created_at = now_utc - timedelta(days=age_days, hours=rng.randint(0, 23), minutes=rng.randint(0, 59))
        followups_done = max(0, min(5, int(source_row.get("followups_done") or 0)))
        raw_last_days = source_row.get("days_since_last_contact")
        if raw_last_days not in (None, ""):
            last_days = max(0, min(int(float(raw_last_days)), max(0, age_days - 1)))
            last_contact_at = now_utc - timedelta(days=last_days, hours=rng.randint(0, 8))
        elif followups_done:
            last_days = min(rng.randint(1, 30), max(0, age_days - 1))
            last_contact_at = now_utc - timedelta(days=last_days)
        elif status == "New" and rng.random() < 0.45:
            last_contact_at = created_at
        else:
            last_contact_at = None
        # Keep at least one synthetic contact field so the UI's contact links are usable.
        email = f"{_slug(name)}@example.com" if str(source_row.get("has_email", "1")) == "1" else ""
        has_phone = str(source_row.get("has_phone", "1")) == "1"
        phone = f"+92 300 555 {1001 + index:04d}" if has_phone or not email else ""
        lead = {
            "id": lead_id, "name": name, "email": email, "phone": phone, "source": source,
            "propertyType": property_type, "propertyTitle": property_title, "location": location,
            "budgetMin": budget_min, "budgetMax": budget_max, "purpose": purpose, "timeline": timeline,
            "status": status, "agentId": agent_id, "notes": rng.choice(note_texts),
            "createdAt": _iso(created_at), "updatedAt": _iso(last_contact_at or created_at),
            "lastContactAt": _iso(last_contact_at), "followupsDone": followups_done,
        }
        prediction = predict(features_from_lead(lead, now=now_utc))
        lead.update(prediction)
        # Phase 1 profile fields: preferences, priority, campaign attribution, DNC demo lead.
        phase1_priority = rng.choices(["Low", "Normal", "High", "Urgent"], weights=[10, 60, 20, 10])[0]
        preferred_channel = rng.choice(["", "", "Call", "WhatsApp", "Email"])
        preferred_language = rng.choice(["", "", "English", "English/Urdu", "Urdu"])
        campaign_id = "camp_winter" if index % 3 == 0 else None
        do_not_contact = 1 if index == 7 else 0
        next_action = rng.choice(["", "", "Send brochure", "Confirm site visit", "Call back after 6pm"])
        # Any recorded contact history counts as an attempted first response, so the
        # SLA first-response check only fires for leads that were never contacted.
        last_outbound_at = _iso(last_contact_at) if last_contact_at else None
        leads.append(lead)
        conn.execute(
            """INSERT INTO leads
               (id,name,email,phone,source,property_type,property_title,location,budget_min,budget_max,purpose,timeline,status,
                temperature,score,probability,factors_json,model_version,agent_id,notes,created_at,updated_at,last_contact_at,followups_done,
                preferred_channel,preferred_language,do_not_contact,next_action,campaign_id,priority,last_outbound_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (lead["id"], lead["name"], lead["email"], lead["phone"], lead["source"], lead["propertyType"], lead["propertyTitle"],
             lead["location"], lead["budgetMin"], lead["budgetMax"], lead["purpose"], lead["timeline"], lead["status"],
             lead["temperature"], lead["score"], lead["probability"], json.dumps(lead["factors"], ensure_ascii=False), lead["modelVersion"],
             lead["agentId"], lead["notes"], lead["createdAt"], lead["updatedAt"], lead["lastContactAt"], lead["followupsDone"],
             preferred_channel, preferred_language, do_not_contact, next_action, campaign_id, phase1_priority, last_outbound_at),
        )
        agent_name = users_by_id.get(agent_id, {"name": "Sales agent"})["name"]
        conn.execute(
            "INSERT INTO activities (id,lead_id,agent_id,type,text,at) VALUES (?,?,?,?,?,?)",
            (f"act_l{index}", lead_id, agent_id, "lead_created", f"{agent_name} added lead {name}", lead["createdAt"]),
        )

        first_touch = created_at
        last_touch = last_contact_at or created_at
        span_seconds = max(0.0, (last_touch - first_touch).total_seconds())
        for completed_index in range(followups_done):
            touch_at = first_touch + timedelta(seconds=span_seconds * (completed_index + 1) / (followups_done + 1))
            touch_type = rng.choice(_FOLLOWUP_TYPES)
            followup_id = f"fu_{lead_id}_{completed_index + 1}"
            conn.execute(
                """INSERT INTO followups
                   (id,lead_id,agent_id,type,due_at,status,completed_at,outcome,notes,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (followup_id, lead_id, agent_id, touch_type, _iso(touch_at), "Completed", _iso(touch_at), rng.choice(_OUTCOMES), "", _iso(touch_at - timedelta(days=2))),
            )
            conn.execute(
                "INSERT INTO activities (id,lead_id,agent_id,type,text,at) VALUES (?,?,?,?,?,?)",
                (f"act_f{index}_{completed_index}", lead_id, agent_id, "followup_completed", f"{agent_name} completed a {touch_type} follow-up with {name}", _iso(touch_at)),
            )
        if status in {"New", "Contacted", "Qualified", "Site Visit", "Negotiation"}:
            roll = rng.random()
            if roll < 0.36:
                due_local = datetime.combine(today_local, datetime.min.time(), tzinfo=_PAKISTAN) + timedelta(hours=rng.randint(9, 18), minutes=rng.choice([0, 15, 30, 45]))
            elif roll < 0.54:
                due_day = today_local - timedelta(days=rng.randint(1, 5))
                due_local = datetime.combine(due_day, datetime.min.time(), tzinfo=_PAKISTAN) + timedelta(hours=rng.randint(9, 17))
            else:
                due_day = today_local + timedelta(days=rng.randint(1, 12))
                due_local = datetime.combine(due_day, datetime.min.time(), tzinfo=_PAKISTAN) + timedelta(hours=rng.randint(9, 18))
            due_at = _iso(due_local)
            touch_type = rng.choice(_FOLLOWUP_TYPES)
            conn.execute(
                """INSERT INTO followups
                   (id,lead_id,agent_id,type,due_at,status,completed_at,outcome,notes,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (f"fu_{lead_id}_next", lead_id, agent_id, touch_type, due_at, "Pending", None, "", rng.choice(_FOLLOWUP_NOTES), _iso(now_utc - timedelta(days=rng.randint(1, 3)))),
            )
        if status == "Closed Won" and last_contact_at:
            conn.execute(
                "INSERT INTO activities (id,lead_id,agent_id,type,text,at) VALUES (?,?,?,?,?,?)",
                (f"act_w{index}", lead_id, agent_id, "deal_won", f"Deal closed with {name}", _iso(last_contact_at)),
            )

        # Phase 1 consent history: one demo grant and one hard opt-out (lead index 7).
        if index == 7:
            conn.execute(
                """INSERT INTO contact_consents (id,lead_id,channel,status,source,recorded_by,recorded_at,notes)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (f"consent_{lead_id}_optout", lead_id, "WhatsApp", "OptedOut", "SMS reply", agent_id,
                 _iso(last_contact_at or created_at), "Replied STOP to the campaign message."),
            )
        elif index == 0:
            conn.execute(
                """INSERT INTO contact_consents (id,lead_id,channel,status,source,recorded_by,recorded_at,notes)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (f"consent_{lead_id}_granted", lead_id, "WhatsApp", "Granted", "Call", agent_id,
                 _iso(last_contact_at or created_at), "Verbal consent recorded during call."),
            )

        # Phase 1 unified timeline: one outbound record for every contacted lead,
        # plus an inbound reply when there were multiple touches.
        if last_contact_at:
            comm_channel = rng.choice(["Call", "WhatsApp", "Email"])
            conn.execute(
                """INSERT INTO communications
                   (id,lead_id,agent_id,channel,direction,status,subject,body,outcome,occurred_at,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (f"comm_{lead_id}_out", lead_id, agent_id, comm_channel, "Outbound", "Logged", "",
                 rng.choice(_FOLLOWUP_NOTES), rng.choice(_OUTCOMES),
                 _iso(last_contact_at), _iso(last_contact_at), _iso(last_contact_at)),
            )
            if followups_done >= 2:
                reply_at = last_contact_at + timedelta(hours=rng.randint(1, 8))
                conn.execute(
                    """INSERT INTO communications
                       (id,lead_id,agent_id,channel,direction,status,subject,body,outcome,occurred_at,created_at,updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (f"comm_{lead_id}_in", lead_id, agent_id, comm_channel, "Inbound", "Received", "",
                     "Thanks, I will review the details and get back to you.", "",
                     _iso(reply_at), _iso(reply_at), _iso(reply_at)),
                )

        # Phase 1 general tasks for roughly a third of the leads.
        if index % 3 == 0:
            due_roll = rng.random()
            if due_roll < 0.35:
                due_at = datetime.combine(today_local - timedelta(days=rng.randint(1, 4)), datetime.min.time(), tzinfo=_PAKISTAN) + timedelta(hours=rng.randint(10, 17))
            elif due_roll < 0.6:
                due_at = datetime.combine(today_local, datetime.min.time(), tzinfo=_PAKISTAN) + timedelta(hours=rng.randint(15, 19))
            else:
                due_at = datetime.combine(today_local + timedelta(days=rng.randint(2, 9)), datetime.min.time(), tzinfo=_PAKISTAN) + timedelta(hours=rng.randint(10, 17))
            conn.execute(
                """INSERT INTO tasks
                   (id,lead_id,agent_id,title,type,priority,status,due_at,notes,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (f"task_{lead_id}", lead_id, agent_id, rng.choice(_TASK_TITLES),
                 rng.choice(["Call", "WhatsApp", "Email", "Document", "Meeting"]),
                 rng.choice(["Normal", "Normal", "High", "Urgent"]), "Pending", _iso(due_at),
                 rng.choice(_FOLLOWUP_NOTES), seed_now, seed_now),
            )

    receipt_sequence = 1000
    for lead in leads:
        if lead["status"] != "Closed Won" and not (lead["status"] == "Negotiation" and rng.random() < 0.45):
            continue
        total = int(lead["budgetMax"])
        down_payment = int(round(total * rng.uniform(0.2, 0.3) / 100_000) * 100_000)
        count = rng.choice([6, 8, 10, 12, 18, 24])
        financed = total - down_payment
        per_installment = financed // count
        lead_created_date = datetime.fromisoformat(lead["createdAt"].replace("Z", "+00:00")).astimezone(_PAKISTAN).date()
        start_date = lead_created_date + timedelta(days=rng.randint(10, 30))
        plan_id = f"plan_{lead['id']}"
        conn.execute(
            """INSERT INTO installment_plans
               (id,lead_id,agent_id,property_title,total_amount,down_payment,installments_count,frequency,start_date,status,created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (plan_id, lead["id"], lead["agentId"], lead["propertyTitle"], total, down_payment, count, "Monthly", start_date.isoformat(), "Active", _iso(datetime.combine(start_date, datetime.min.time(), tzinfo=_PAKISTAN))),
        )
        plan_installments: list[dict] = []
        plan_installments.append({"id": f"{plan_id}_i0", "number": 0, "due": start_date, "amount": down_payment, "paid": down_payment, "status": "Paid", "paid_date": start_date})
        for installment_number in range(1, count + 1):
            due = _add_months(start_date, installment_number)
            amount = financed - per_installment * (count - 1) if installment_number == count else per_installment
            paid = due < today_local and rng.random() < 0.84
            paid_date = due - timedelta(days=rng.randint(0, 4)) if paid else None
            plan_installments.append({"id": f"{plan_id}_i{installment_number}", "number": installment_number, "due": due, "amount": amount, "paid": amount if paid else 0, "status": "Paid" if paid else "Pending", "paid_date": paid_date})
        for item in plan_installments:
            conn.execute(
                """INSERT INTO installments (id,plan_id,number,due_date,amount,paid_amount,status,paid_date)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (item["id"], plan_id, item["number"], item["due"].isoformat(), item["amount"], item["paid"], item["status"], item["paid_date"].isoformat() if item["paid_date"] else None),
            )
            if item["status"] != "Paid":
                continue
            receipt_sequence += 1
            receipt = f"RCP-{now_utc.year}-{receipt_sequence:06d}"
            payment_date = item["paid_date"] or item["due"]
            amount = int(item["paid"])
            reference = f"TXN-{rng.randint(100000, 999999)}"
            conn.execute(
                """INSERT INTO payments (id,installment_id,plan_id,lead_id,amount,date,method,reference,receipt_no,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (f"pay_{receipt_sequence}", item["id"], plan_id, lead["id"], amount, payment_date.isoformat(), rng.choice(_METHODS), reference, receipt, _iso(datetime.combine(payment_date, datetime.min.time(), tzinfo=_PAKISTAN))),
            )
            text = f"Payment of PKR {amount:,} received from {lead['name']}" + (" (down payment)" if item["number"] == 0 else f" (installment #{item['number']})")
            conn.execute(
                "INSERT INTO activities (id,lead_id,agent_id,type,text,at) VALUES (?,?,?,?,?,?)",
                (f"act_p{receipt_sequence}", lead["id"], lead["agentId"], "payment_received", text, _iso(datetime.combine(payment_date, datetime.min.time(), tzinfo=_PAKISTAN))),
            )
        all_paid = all(item["status"] == "Paid" for item in plan_installments)
        if all_paid:
            conn.execute("UPDATE installment_plans SET status='Completed' WHERE id=?", (plan_id,))

    conn.execute("CREATE INDEX IF NOT EXISTS idx_leads_agent_created ON leads(agent_id,created_at DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_followups_agent_due ON followups(agent_id,due_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_activities_lead_at ON activities(lead_id,at DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_payments_agent_date ON payments(lead_id,date DESC)")
    if commit:
        conn.commit()
