"""SQLite connection handling, the full EstateIQ schema, and atomic migrations.

The schema string here defines all 26 tables (16 original + 10 Phase 1), the
``prevent_lead_delete_with_installment_plan`` trigger, and the schema
indexes. ``initialize_database`` applies everything in ONE immediate
transaction guarded by ``schema_migrations`` (SCHEMA_VERSION), so concurrent
startups serialize and a failed migration rolls back completely.

Schema version 3 (Phase 2) widens ``communications.status`` to allow
``Queued`` and adds the provider columns (``provider``,
``provider_message_id``, ``queued_at``). SQLite cannot ``ALTER`` a CHECK
constraint, so a pre-existing table is rebuilt transactionally (rename →
recreate final shape → copy → drop → reindex) inside the same guarded
transaction; fresh databases receive the final shape directly from
``COMMUNICATIONS_DDL``.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from flask import Flask, current_app, g

from .seed import seed_demo_data

import json


ROOT = Path(__file__).resolve().parent.parent


# Phase 2 (schema v3): communications is defined exactly once here and injected
# into SCHEMA below; the same DDL transactionally rebuilds the table for
# pre-Queued databases (SQLite cannot ALTER a CHECK constraint).
COMMUNICATIONS_DDL = """CREATE TABLE IF NOT EXISTS communications (
    id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    agent_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    channel TEXT NOT NULL CHECK(channel IN ('Call','WhatsApp','SMS','Email','Meeting','Note')),
    direction TEXT NOT NULL CHECK(direction IN ('Outbound','Inbound','Internal')),
    status TEXT NOT NULL CHECK(status IN ('Logged','Draft','Queued','Sent','Delivered','Read','Failed','Received')),
    subject TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT '',
    outcome TEXT NOT NULL DEFAULT '',
    occurred_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT '',
    provider_message_id TEXT NOT NULL DEFAULT '',
    queued_at TEXT
);"""


SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL COLLATE NOCASE UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('admin','agent')),
    phone TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS password_resets (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS properties (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    location TEXT NOT NULL,
    property_type TEXT NOT NULL,
    purpose TEXT NOT NULL DEFAULT 'Buy',
    price INTEGER NOT NULL CHECK(price >= 0),
    size REAL,
    size_unit TEXT NOT NULL DEFAULT 'sqft',
    bedrooms INTEGER,
    features_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'Available' CHECK(status IN ('Available','Reserved','Sold')),
    image_url TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS leads (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL,
    property_type TEXT NOT NULL,
    property_title TEXT NOT NULL,
    location TEXT NOT NULL,
    budget_min INTEGER NOT NULL DEFAULT 0 CHECK(budget_min >= 0),
    budget_max INTEGER NOT NULL CHECK(budget_max > 0),
    purpose TEXT NOT NULL,
    timeline TEXT NOT NULL,
    status TEXT NOT NULL,
    temperature TEXT NOT NULL CHECK(temperature IN ('Hot','Warm','Cold')),
    score INTEGER NOT NULL CHECK(score BETWEEN 0 AND 100),
    probability REAL NOT NULL CHECK(probability BETWEEN 0 AND 1),
    factors_json TEXT NOT NULL DEFAULT '[]',
    model_version TEXT NOT NULL,
    agent_id TEXT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_contact_at TEXT,
    followups_done INTEGER NOT NULL DEFAULT 0 CHECK(followups_done >= 0),
    required_size REAL,
    required_bedrooms INTEGER,
    financing_readiness TEXT NOT NULL DEFAULT 'Unknown',
    preferred_contact_time TEXT NOT NULL DEFAULT '',
    outcome TEXT NOT NULL DEFAULT '',
    lost_reason TEXT NOT NULL DEFAULT '',
    preferred_channel TEXT NOT NULL DEFAULT '',
    preferred_language TEXT NOT NULL DEFAULT '',
    do_not_contact INTEGER NOT NULL DEFAULT 0 CHECK(do_not_contact IN (0,1)),
    next_action TEXT NOT NULL DEFAULT '',
    campaign_id TEXT REFERENCES campaigns(id) ON DELETE SET NULL,
    priority TEXT NOT NULL DEFAULT 'Normal' CHECK(priority IN ('Low','Normal','High','Urgent')),
    stage_entered_at TEXT,
    last_outbound_at TEXT,
    last_inbound_at TEXT
);
CREATE TABLE IF NOT EXISTS followups (
    id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    agent_id TEXT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    type TEXT NOT NULL,
    due_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('Pending','Completed')),
    completed_at TEXT,
    outcome TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    customer_response TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS property_matches (
    id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    property_id TEXT NOT NULL REFERENCES properties(id) ON DELETE CASCADE,
    match_score INTEGER NOT NULL CHECK(match_score BETWEEN 0 AND 100),
    matching_reasons_json TEXT NOT NULL DEFAULT '[]',
    unmet_requirements_json TEXT NOT NULL DEFAULT '[]',
    match_type TEXT NOT NULL DEFAULT 'exact' CHECK(match_type IN ('exact','alternative')),
    generated_at TEXT NOT NULL,
    UNIQUE(lead_id, property_id)
);
CREATE TABLE IF NOT EXISTS deals (
    id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL UNIQUE REFERENCES leads(id) ON DELETE CASCADE,
    property_id TEXT NOT NULL REFERENCES properties(id) ON DELETE RESTRICT,
    agent_id TEXT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    stage TEXT NOT NULL DEFAULT 'Booking' CHECK(stage IN ('Negotiation','Booking','Closed Won','Closed Lost')),
    agreed_price INTEGER NOT NULL CHECK(agreed_price >= 0),
    booking_amount INTEGER NOT NULL DEFAULT 0 CHECK(booking_amount >= 0),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notifications (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    lead_id TEXT REFERENCES leads(id) ON DELETE CASCADE,
    type TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    read_at TEXT
);
CREATE TABLE IF NOT EXISTS activities (
    id TEXT PRIMARY KEY,
    lead_id TEXT REFERENCES leads(id) ON DELETE CASCADE,
    agent_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    type TEXT NOT NULL,
    text TEXT NOT NULL,
    at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS installment_plans (
    id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL UNIQUE REFERENCES leads(id) ON DELETE CASCADE,
    agent_id TEXT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    property_title TEXT NOT NULL,
    property_id TEXT REFERENCES properties(id) ON DELETE RESTRICT,
    deal_id TEXT REFERENCES deals(id) ON DELETE SET NULL,
    total_amount INTEGER NOT NULL CHECK(total_amount > 0),
    down_payment INTEGER NOT NULL DEFAULT 0 CHECK(down_payment >= 0),
    installments_count INTEGER NOT NULL CHECK(installments_count BETWEEN 1 AND 60),
    frequency TEXT NOT NULL CHECK(frequency IN ('Monthly','Quarterly')),
    start_date TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('Active','Completed')),
    created_at TEXT NOT NULL,
    CHECK(down_payment < total_amount)
);
CREATE TABLE IF NOT EXISTS installments (
    id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL REFERENCES installment_plans(id) ON DELETE CASCADE,
    number INTEGER NOT NULL CHECK(number >= 0),
    due_date TEXT NOT NULL,
    amount INTEGER NOT NULL CHECK(amount > 0),
    paid_amount INTEGER NOT NULL DEFAULT 0 CHECK(paid_amount >= 0),
    status TEXT NOT NULL CHECK(status IN ('Pending','Partial','Paid')),
    paid_date TEXT,
    UNIQUE(plan_id, number),
    CHECK(paid_amount <= amount)
);
CREATE TABLE IF NOT EXISTS payments (
    id TEXT PRIMARY KEY,
    installment_id TEXT NOT NULL REFERENCES installments(id) ON DELETE CASCADE,
    plan_id TEXT NOT NULL REFERENCES installment_plans(id) ON DELETE CASCADE,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    property_id TEXT REFERENCES properties(id) ON DELETE RESTRICT,
    deal_id TEXT REFERENCES deals(id) ON DELETE SET NULL,
    amount INTEGER NOT NULL CHECK(amount > 0),
    date TEXT NOT NULL,
    method TEXT NOT NULL,
    reference TEXT NOT NULL DEFAULT '',
    receipt_no TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS payment_idempotency (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    idempotency_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(user_id,idempotency_key)
);
CREATE TABLE IF NOT EXISTS auth_rate_limits (
    key_hash TEXT PRIMARY KEY,
    window_started INTEGER NOT NULL,
    request_count INTEGER NOT NULL CHECK(request_count >= 1)
);
CREATE TABLE IF NOT EXISTS campaigns (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'Active' CHECK(status IN ('Active','Paused','Completed')),
    notes TEXT NOT NULL DEFAULT '',
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pipeline_stages (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL COLLATE NOCASE UNIQUE,
    position INTEGER NOT NULL,
    color TEXT NOT NULL DEFAULT '',
    is_won INTEGER NOT NULL DEFAULT 0 CHECK(is_won IN (0,1)),
    is_lost INTEGER NOT NULL DEFAULT 0 CHECK(is_lost IN (0,1)),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS contact_consents (
    id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    channel TEXT NOT NULL CHECK(channel IN ('WhatsApp','SMS','Email','Call')),
    status TEXT NOT NULL CHECK(status IN ('Granted','Denied','OptedOut','Unknown')),
    source TEXT NOT NULL DEFAULT '',
    recorded_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    recorded_at TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT ''
);
""" + COMMUNICATIONS_DDL + """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    agent_id TEXT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    title TEXT NOT NULL,
    type TEXT NOT NULL CHECK(type IN ('Call','WhatsApp','SMS','Email','Meeting','Site Visit','Document','Escalation','General')),
    priority TEXT NOT NULL DEFAULT 'Normal' CHECK(priority IN ('Low','Normal','High','Urgent')),
    status TEXT NOT NULL DEFAULT 'Pending' CHECK(status IN ('Pending','InProgress','Completed','Cancelled')),
    due_at TEXT NOT NULL,
    completed_at TEXT,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tags (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL COLLATE NOCASE UNIQUE,
    color TEXT NOT NULL DEFAULT '',
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lead_tags (
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    tag_id TEXT NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    PRIMARY KEY(lead_id, tag_id)
);
CREATE TABLE IF NOT EXISTS automation_rules (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    trigger_type TEXT NOT NULL,
    condition_json TEXT NOT NULL DEFAULT '{}',
    action_json TEXT NOT NULL DEFAULT '{}',
    is_active INTEGER NOT NULL DEFAULT 0 CHECK(is_active IN (0,1)),
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS automation_runs (
    id TEXT PRIMARY KEY,
    rule_id TEXT REFERENCES automation_rules(id) ON DELETE SET NULL,
    lead_id TEXT REFERENCES leads(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK(status IN ('Queued','Executed','Skipped','Failed')),
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sla_policies (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL COLLATE NOCASE UNIQUE,
    first_response_hours INTEGER NOT NULL DEFAULT 24 CHECK(first_response_hours > 0),
    followup_overdue_hours INTEGER NOT NULL DEFAULT 24 CHECK(followup_overdue_hours > 0),
    escalate_to_admin INTEGER NOT NULL DEFAULT 1 CHECK(escalate_to_admin IN (0,1)),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_leads_agent_created ON leads(agent_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_followups_agent_due ON followups(agent_id, due_at);
CREATE INDEX IF NOT EXISTS idx_property_matches_lead ON property_matches(lead_id, match_score DESC);
CREATE INDEX IF NOT EXISTS idx_deals_property_stage ON deals(property_id, stage);
CREATE INDEX IF NOT EXISTS idx_notifications_user_read ON notifications(user_id, read_at, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_activities_lead_at ON activities(lead_id, at DESC);
CREATE INDEX IF NOT EXISTS idx_payments_lead_date ON payments(lead_id, date DESC);
CREATE INDEX IF NOT EXISTS idx_auth_rate_limits_window ON auth_rate_limits(window_started);
CREATE INDEX IF NOT EXISTS idx_pipeline_stages_position ON pipeline_stages(position);
CREATE INDEX IF NOT EXISTS idx_consents_lead ON contact_consents(lead_id, recorded_at DESC);
CREATE INDEX IF NOT EXISTS idx_communications_lead_occurred ON communications(lead_id, occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_tasks_agent_due ON tasks(agent_id, due_at);
CREATE INDEX IF NOT EXISTS idx_tasks_lead ON tasks(lead_id, due_at);
CREATE INDEX IF NOT EXISTS idx_lead_tags_tag ON lead_tags(tag_id);
CREATE INDEX IF NOT EXISTS idx_automation_runs_lead ON automation_runs(lead_id, created_at DESC);
CREATE TRIGGER IF NOT EXISTS prevent_lead_delete_with_installment_plan
BEFORE DELETE ON leads
WHEN EXISTS (SELECT 1 FROM installment_plans WHERE lead_id=OLD.id)
BEGIN
    SELECT RAISE(ABORT, 'Lead has an installment plan and cannot be deleted.');
END;
"""


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        path = str(current_app.config["DATABASE"])
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=10, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 10000")
        g.db = conn
    return g.db


def close_db(_error: BaseException | None = None) -> None:
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    """Small forward-only migration for existing EstateIQ SQLite databases."""
    columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


SCHEMA_VERSION = 3


def initialize_database(app: Flask) -> None:
    from .app import DEFAULT_PIPELINE_STAGES, hash_password, iso_datetime, make_id  # lazy: avoids an import cycle at module load
    path = str(app.config["DATABASE"])
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    if path != ":memory:":
        try:
            conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower():
                conn.close()
                raise
            # Another initializer holds SQLite; it can enable WAL before releasing the lock.
            # BEGIN IMMEDIATE below still waits and serializes the actual migration.

    migration_schema = SCHEMA + """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);
"""
    try:
        # SQLite DDL is transactional. BEGIN IMMEDIATE serializes concurrent migrators;
        # schema, versioning, optional synthetic seeding, and repairs share one transaction.
        conn.executescript("BEGIN IMMEDIATE;\n" + migration_schema)

        # CREATE TABLE IF NOT EXISTS does not upgrade pre-existing tables.
        ensure_column(conn, "leads", "required_size", "REAL")
        ensure_column(conn, "leads", "required_bedrooms", "INTEGER")
        ensure_column(conn, "leads", "financing_readiness", "TEXT NOT NULL DEFAULT 'Unknown'")
        ensure_column(conn, "leads", "preferred_contact_time", "TEXT NOT NULL DEFAULT ''")
        ensure_column(conn, "leads", "outcome", "TEXT NOT NULL DEFAULT ''")
        ensure_column(conn, "leads", "lost_reason", "TEXT NOT NULL DEFAULT ''")
        ensure_column(conn, "followups", "customer_response", "TEXT NOT NULL DEFAULT ''")
        ensure_column(conn, "installment_plans", "property_id", "TEXT REFERENCES properties(id) ON DELETE RESTRICT")
        ensure_column(conn, "installment_plans", "deal_id", "TEXT REFERENCES deals(id) ON DELETE SET NULL")
        ensure_column(conn, "payments", "property_id", "TEXT REFERENCES properties(id) ON DELETE RESTRICT")
        ensure_column(conn, "payments", "deal_id", "TEXT REFERENCES deals(id) ON DELETE SET NULL")
        # Phase 1 CRM foundation columns on leads (existing databases).
        ensure_column(conn, "leads", "preferred_channel", "TEXT NOT NULL DEFAULT ''")
        ensure_column(conn, "leads", "preferred_language", "TEXT NOT NULL DEFAULT ''")
        ensure_column(conn, "leads", "do_not_contact", "INTEGER NOT NULL DEFAULT 0 CHECK(do_not_contact IN (0,1))")
        ensure_column(conn, "leads", "next_action", "TEXT NOT NULL DEFAULT ''")
        ensure_column(conn, "leads", "campaign_id", "TEXT REFERENCES campaigns(id) ON DELETE SET NULL")
        ensure_column(conn, "leads", "priority", "TEXT NOT NULL DEFAULT 'Normal' CHECK(priority IN ('Low','Normal','High','Urgent'))")
        ensure_column(conn, "leads", "stage_entered_at", "TEXT")
        ensure_column(conn, "leads", "last_outbound_at", "TEXT")
        ensure_column(conn, "leads", "last_inbound_at", "TEXT")
        # Phase 2 (schema v3) provider columns on communications (existing databases).
        ensure_column(conn, "communications", "provider", "TEXT NOT NULL DEFAULT ''")
        ensure_column(conn, "communications", "provider_message_id", "TEXT NOT NULL DEFAULT ''")
        ensure_column(conn, "communications", "queued_at", "TEXT")
        # Phase 2 widens communications.status to include 'Queued'. SQLite cannot
        # ALTER a CHECK constraint, so a pre-Queued table is rebuilt inside this
        # same transaction: rename → recreate the final shape from
        # COMMUNICATIONS_DDL → copy rows → drop the old table → reindex. Fresh
        # databases already have the final shape, so the guard skips them.
        _comm_row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='communications'").fetchone()
        if _comm_row is not None and "Queued" not in (_comm_row["sql"] or ""):
            conn.execute("ALTER TABLE communications RENAME TO communications_pre_v3")
            conn.execute(COMMUNICATIONS_DDL)
            conn.execute("INSERT INTO communications SELECT * FROM communications_pre_v3")
            conn.execute("DROP TABLE communications_pre_v3")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_communications_lead_occurred ON communications(lead_id, occurred_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_payments_property_date ON payments(property_id, date DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_payments_deal_date ON payments(deal_id, date DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_leads_campaign ON leads(campaign_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_leads_dnc ON leads(do_not_contact)")
        # One-shot data migration flag: backfills below must run only when this
        # version is first applied so retries stay no-ops (migration atomicity tests).
        first_apply = (
            conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (SCHEMA_VERSION,)).fetchone() is None
        )
        conn.execute("INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES (?,?)", (SCHEMA_VERSION, iso_datetime()))
        # Phase 1 seed data: configurable pipeline, default SLA, starter (disabled) automation rules, starter tags.
        _now = iso_datetime()
        if first_apply and conn.execute("SELECT COUNT(*) FROM pipeline_stages").fetchone()[0] == 0:
            for _name, _pos, _color, _won, _lost in DEFAULT_PIPELINE_STAGES:
                conn.execute(
                    "INSERT OR IGNORE INTO pipeline_stages (id,name,position,color,is_won,is_lost,is_active,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (make_id("stage"), _name, _pos, _color, _won, _lost, 1, _now, _now),
                )
        if first_apply and conn.execute("SELECT COUNT(*) FROM sla_policies").fetchone()[0] == 0:
            conn.execute(
                "INSERT OR IGNORE INTO sla_policies (id,name,first_response_hours,followup_overdue_hours,escalate_to_admin,is_active,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                (make_id("sla"), "Default SLA", 24, 24, 1, 1, _now, _now),
            )
        if first_apply and conn.execute("SELECT COUNT(*) FROM automation_rules").fetchone()[0] == 0:
            _starter_rules = [
                ("New lead → create first-contact task", "lead_created", {"stage": "New"}, {"action": "create_task", "taskType": "Call", "dueHours": 24}),
                ("High-score lead → draft welcome message", "lead_created", {"minScore": 70}, {"action": "create_draft", "channel": "WhatsApp"}),
                ("No response → schedule follow-up", "no_response", {"hours": 48}, {"action": "create_followup", "type": "Call"}),
                ("Opt-out → mark do-not-contact", "opt_out", {}, {"action": "set_dnc"}),
            ]
            for _rname, _trigger, _cond, _act in _starter_rules:
                conn.execute(
                    "INSERT INTO automation_rules (id,name,trigger_type,condition_json,action_json,is_active,created_by,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (make_id("rule"), _rname, _trigger, json.dumps(_cond), json.dumps(_act), 0, None, _now, _now),
                )
        if first_apply and conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0] == 0:
            for _tag, _color in [("Hot", "#e5484d"), ("VIP", "#7c3aed"), ("Investor", "#2563eb"), ("Ready to Buy", "#059669")]:
                conn.execute(
                    "INSERT OR IGNORE INTO tags (id,name,color,created_by,created_at) VALUES (?,?,?,?,?)",
                    (make_id("tag"), _tag, _color, None, _now),
                )
        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            seed_demo_data(
                conn,
                csv_path=Path(app.config["SYNTHETIC_CSV"]),
                password_hasher=hash_password,
                iterations=app.config["PASSWORD_ITERATIONS"],
                commit=False,
            )
        if first_apply:
            # One-shot stage-entry backfill: give every lead a stage-entry timestamp
            # (and every seeded lead one too) so SLA timers have a start point.
            conn.execute("UPDATE leads SET stage_entered_at=created_at WHERE stage_entered_at IS NULL")
        # Repair denormalized owner columns left stale by pre-fix lead transfers.
        # The activities table is intentionally untouched: its agent_id is audit history.
        conn.execute(
            """UPDATE followups SET agent_id=(SELECT leads.agent_id FROM leads WHERE leads.id=followups.lead_id)
               WHERE agent_id<>(SELECT leads.agent_id FROM leads WHERE leads.id=followups.lead_id)"""
        )
        conn.execute(
            """UPDATE installment_plans SET agent_id=(SELECT leads.agent_id FROM leads WHERE leads.id=installment_plans.lead_id)
               WHERE agent_id<>(SELECT leads.agent_id FROM leads WHERE leads.id=installment_plans.lead_id)"""
        )
        conn.execute(
            """UPDATE tasks SET agent_id=(SELECT leads.agent_id FROM leads WHERE leads.id=tasks.lead_id)
               WHERE agent_id<>(SELECT leads.agent_id FROM leads WHERE leads.id=tasks.lead_id)"""
        )
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except sqlite3.Error:
            pass  # preserve the original migration failure; close releases the connection
        finally:
            conn.close()
        raise
    conn.close()
