"""SQLite connection handling, the full EstateIQ schema, and atomic migrations.

The schema string here defines all 26 tables (16 original + 10 Phase 1),
the ``prevent_lead_delete_with_installment_plan`` trigger, and the schema
indexes. ``initialize_database`` applies everything in ONE immediate
transaction guarded by ``schema_migrations`` (SCHEMA_VERSION), so concurrent
startups serialize and a failed migration rolls back completely.

Structure of this module:
1. ``SCHEMA`` - the single source of truth for tables, indexes and the trigger.
2. ``get_db`` / ``close_db`` - request-scoped connection kept on Flask's ``g``.
3. ``ensure_column`` - tiny forward-only ALTER TABLE helper for old databases.
4. ``initialize_database`` - one-time startup step that creates/migrates/seeds.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from flask import Flask, current_app, g

from .seed import seed_demo_data

import json


ROOT = Path(__file__).resolve().parent.parent


# Full database definition. Every statement is idempotent ("IF NOT EXISTS")
# so initialize_database can safely replay it on every startup.
SCHEMA = """
PRAGMA foreign_keys = ON;

-- ===========================================================================
-- Identity & authentication
-- ===========================================================================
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
-- Opaque bearer tokens are stored only as SHA-256 hashes, never in plain text.
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
-- Short-lived password-reset tokens (hashed, same idea as sessions).
CREATE TABLE IF NOT EXISTS password_resets (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

-- ===========================================================================
-- Core CRM: property inventory, leads, follow-ups, matches, deals
-- ===========================================================================
-- Available/Reserved/Sold inventory used by the deterministic matching engine.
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
-- Main CRM record. temperature/score/probability/model_version are written by
-- save_prediction() (app.py) whenever the trained model scores the lead.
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
-- Scheduled calls/WhatsApp/email/meetings/site visits for a lead.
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
-- Cached output of backend/matching.py (rule-based, independent of the ML model).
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
-- One deal/booking per lead, tied to a specific property.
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
-- Append-only audit trail of lead actions shown on the lead profile timeline.
CREATE TABLE IF NOT EXISTS activities (
    id TEXT PRIMARY KEY,
    lead_id TEXT REFERENCES leads(id) ON DELETE CASCADE,
    agent_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    type TEXT NOT NULL,
    text TEXT NOT NULL,
    at TEXT NOT NULL
);

-- ===========================================================================
-- Payments & installments
-- ===========================================================================
-- One plan per lead. Deleting such a lead is blocked by the trigger below.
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
-- Scheduled rows generated from a plan (down payment is number 0, then 1..N).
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
-- Actual money received against an installment; receipt_no is the unique receipt.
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
-- Remembers each (user, Idempotency-Key) -> response so retried payment POSTs
-- return the original payment instead of charging twice.
CREATE TABLE IF NOT EXISTS payment_idempotency (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    idempotency_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(user_id,idempotency_key)
);

-- ===========================================================================
-- Rate limiting (login/register/password-reset attempts)
-- ===========================================================================
CREATE TABLE IF NOT EXISTS auth_rate_limits (
    key_hash TEXT PRIMARY KEY,
    window_started INTEGER NOT NULL,
    request_count INTEGER NOT NULL CHECK(request_count >= 1)
);

-- ===========================================================================
-- Phase 1 CRM foundation: campaigns, pipeline config, consent, comms,
-- tasks, tags, automation rules/runs, SLA policies
-- ===========================================================================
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
-- Admin-editable lead stages (seeded with DEFAULT_PIPELINE_STAGES on first run).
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
-- Per-channel consent state (Granted/Denied/OptedOut/Unknown) used as a send gate.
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
-- Unified interaction log: calls, WhatsApp, SMS, email, meetings, notes.
CREATE TABLE IF NOT EXISTS communications (
    id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    agent_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    channel TEXT NOT NULL CHECK(channel IN ('Call','WhatsApp','SMS','Email','Meeting','Note')),
    direction TEXT NOT NULL CHECK(direction IN ('Outbound','Inbound','Internal')),
    status TEXT NOT NULL CHECK(status IN ('Logged','Draft','Sent','Delivered','Read','Failed','Received')),
    subject TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT '',
    outcome TEXT NOT NULL DEFAULT '',
    provider TEXT NOT NULL DEFAULT '',
    provider_message_id TEXT NOT NULL DEFAULT '',
    queued_at TEXT,
    occurred_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS call_sessions (
    id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    communication_id TEXT NOT NULL UNIQUE REFERENCES communications(id) ON DELETE CASCADE,
    agent_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    request_id TEXT NOT NULL,
    consent_id TEXT NOT NULL REFERENCES contact_consents(id) ON DELETE CASCADE,
    purpose TEXT NOT NULL,
    language TEXT NOT NULL,
    evidence TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('greeting','conversation','ended','reviewed')),
    revision INTEGER NOT NULL DEFAULT 1,
    transcript TEXT NOT NULL DEFAULT '[]',
    summary TEXT NOT NULL DEFAULT '',
    outcome TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    ended_at TEXT,
    task_id TEXT REFERENCES tasks(id) ON DELETE SET NULL,
    UNIQUE(lead_id,request_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS active_call_per_lead ON call_sessions(lead_id)
    WHERE state IN ('greeting','conversation');
CREATE TABLE IF NOT EXISTS voice_calls (
    id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    agent_id TEXT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    communication_id TEXT NOT NULL UNIQUE REFERENCES communications(id) ON DELETE CASCADE,
    request_id TEXT NOT NULL,
    consent_id TEXT NOT NULL,
    agent_phone TEXT NOT NULL,
    lead_phone TEXT NOT NULL,
    parent_sid TEXT UNIQUE,
    child_sid TEXT UNIQUE,
    state TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    duration INTEGER,
    UNIQUE(lead_id,request_id)
);
CREATE TABLE IF NOT EXISTS voice_checks (
    call_id TEXT PRIMARY KEY REFERENCES voice_calls(id) ON DELETE CASCADE,
    checked_at TEXT,
    result TEXT,
    staff_test INTEGER NOT NULL DEFAULT 0,
    verdict TEXT,
    verdict_at TEXT
);
CREATE TABLE IF NOT EXISTS phone_reviews (
    call_id TEXT PRIMARY KEY REFERENCES voice_calls(id) ON DELETE CASCADE,
    summary TEXT NOT NULL,
    title TEXT NOT NULL,
    kind TEXT NOT NULL,
    source TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    reviewed_at TEXT,
    reviewed_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    task_id TEXT REFERENCES tasks(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS phone_ai (
    call_id TEXT PRIMARY KEY REFERENCES voice_calls(id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    evidence TEXT NOT NULL,
    capability TEXT NOT NULL UNIQUE,
    stream_started INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS active_voice_lead ON voice_calls(lead_id) WHERE finished_at IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS active_voice_agent ON voice_calls(agent_id) WHERE finished_at IS NULL;
-- The source message and its review enter the database in the same transaction.
CREATE TABLE IF NOT EXISTS message_reviews (
    message_id TEXT PRIMARY KEY REFERENCES communications(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL DEFAULT 1,
    decision TEXT CHECK(decision IN ('approved','dismissed')),
    reviewer_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    reviewed_at TEXT,
    task_id TEXT REFERENCES tasks(id) ON DELETE SET NULL,
    snoozed_until TEXT,
    action TEXT
);
CREATE TRIGGER IF NOT EXISTS queue_inbound_message AFTER INSERT ON communications
WHEN NEW.direction='Inbound' AND NEW.channel IN ('Email','SMS','WhatsApp')
BEGIN
    INSERT INTO message_reviews(message_id) VALUES(NEW.id);
END;
-- Operational to-dos (distinct from lead follow-ups); overdue ones drive badges.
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
CREATE TABLE IF NOT EXISTS customer_facts (
    id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    field TEXT NOT NULL,
    value TEXT NOT NULL,
    source_id TEXT REFERENCES communications(id) ON DELETE SET NULL,
    source_revision INTEGER,
    agent_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    confirmed_at TEXT NOT NULL,
    superseded_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS active_customer_fact
    ON customer_facts(lead_id,field) WHERE superseded_at IS NULL;
CREATE TABLE IF NOT EXISTS lead_events (
    id TEXT PRIMARY KEY,
    lead_id TEXT REFERENCES leads(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    source_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    processed_at TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    decision TEXT,
    reviewer_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    reviewed_at TEXT,
    task_id TEXT REFERENCES tasks(id) ON DELETE SET NULL,
    snoozed_until TEXT,
    action TEXT,
    revision INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS lead_event_runs (
    id INTEGER PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES lead_events(id) ON DELETE CASCADE,
    at TEXT NOT NULL,
    result TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS pending_lead_events ON lead_events(processed_at,created_at);
CREATE INDEX IF NOT EXISTS events_by_lead ON lead_events(lead_id);
CREATE TRIGGER IF NOT EXISTS queue_new_lead AFTER INSERT ON leads
BEGIN
    INSERT INTO lead_events(id,lead_id,kind,source_id,created_at)
    VALUES('new_'||NEW.id,NEW.id,'new',NEW.id,NEW.created_at);
END;
CREATE TRIGGER IF NOT EXISTS queue_property_added AFTER INSERT ON properties
WHEN NEW.status='Available'
BEGIN
    INSERT INTO lead_events(id,kind,source_id,created_at)
    VALUES('inventory_'||lower(hex(randomblob(12))),'inventory',NEW.id,NEW.updated_at);
END;
CREATE TRIGGER IF NOT EXISTS queue_property_update AFTER UPDATE ON properties
WHEN NEW.status='Available' OR OLD.status='Available'
BEGIN
    INSERT INTO lead_events(id,kind,source_id,created_at)
    VALUES('inventory_'||lower(hex(randomblob(12))),'inventory',NEW.id,NEW.updated_at);
END;
CREATE TRIGGER IF NOT EXISTS retire_deleted_source BEFORE DELETE ON communications
BEGIN
    UPDATE customer_facts SET superseded_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
    WHERE source_id=OLD.id AND superseded_at IS NULL;
END;
CREATE TRIGGER IF NOT EXISTS invalidate_review_fact AFTER UPDATE OF revision ON message_reviews
WHEN NEW.snoozed_until IS NULL
BEGIN
    UPDATE customer_facts SET superseded_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
    WHERE source_id=NEW.message_id AND superseded_at IS NULL;
END;
CREATE TABLE IF NOT EXISTS property_excerpts (
    id TEXT PRIMARY KEY,
    property_id TEXT NOT NULL REFERENCES properties(id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    excerpt TEXT NOT NULL,
    approved_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    approved_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS excerpts_property ON property_excerpts(property_id);
CREATE TABLE IF NOT EXISTS appointments (
    id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    property_id TEXT REFERENCES properties(id) ON DELETE RESTRICT,
    starts_at TEXT NOT NULL,
    ends_at TEXT NOT NULL CHECK(ends_at>starts_at),
    status TEXT NOT NULL CHECK(status IN ('Scheduled','Completed','Cancelled')),
    revision INTEGER NOT NULL DEFAULT 1,
    outcome TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS appointments_lead ON appointments(lead_id,starts_at);
CREATE TABLE IF NOT EXISTS agent_blocks (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    starts_at TEXT NOT NULL,
    ends_at TEXT NOT NULL CHECK(ends_at>starts_at)
);
-- Free-form labels; lead_tags is the many-to-many join table.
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
-- Phase 5 groundwork: rules are stored now but disabled by default, and the
-- engine only writes audit rows into automation_runs.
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
-- Audit log for future rule executions (Phase 5); no automatic sending exists yet.
CREATE TABLE IF NOT EXISTS automation_runs (
    id TEXT PRIMARY KEY,
    rule_id TEXT REFERENCES automation_rules(id) ON DELETE SET NULL,
    lead_id TEXT REFERENCES leads(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK(status IN ('Queued','Executed','Skipped','Failed')),
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
-- First-response / overdue thresholds used for SLA badges and escalation.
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

-- ===========================================================================
-- Indexes for the hot query paths (owner scoping, due dates, lookups)
-- ===========================================================================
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

-- Financial-history protection: a lead with an installment plan cannot be
-- deleted even if a route forgets to check (the API also returns a clear 409).
CREATE TRIGGER IF NOT EXISTS prevent_lead_delete_with_installment_plan
BEFORE DELETE ON leads
WHEN EXISTS (SELECT 1 FROM installment_plans WHERE lead_id=OLD.id)
BEGIN
    SELECT RAISE(ABORT, 'Lead has an installment plan and cannot be deleted.');
END;
"""


def get_db() -> sqlite3.Connection:
    """Return the request-scoped SQLite connection, creating it on first use.

    Route handlers call this directly; Flask tears it down via close_db().
    """
    if "db" not in g:
        path = str(current_app.config["DATABASE"])
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        # timeout/busy_timeout guard against "database is locked" under WAL concurrency.
        conn = sqlite3.connect(path, timeout=10, check_same_thread=False)
        # sqlite3.Row lets handlers access columns by name (row["email"]).
        conn.row_factory = sqlite3.Row
        # SQLite disables FK enforcement per connection by default; turn it on explicitly.
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 10000")
        g.db = conn
    return g.db


def close_db(_error: BaseException | None = None) -> None:
    """Release the request-scoped connection at app-context teardown."""
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    """Small forward-only migration for existing EstateIQ SQLite databases."""
    columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


# Bump when adding migrations in initialize_database(); stored in schema_migrations.
SCHEMA_VERSION = 11


def initialize_database(app: Flask) -> None:
    """Create/migrate/seed the database once at application startup.

    Opens its own short-lived connection (NOT get_db) because it runs before
    any request exists, then closes it before returning.
    """
    from .app import DEFAULT_PIPELINE_STAGES, hash_password, iso_datetime, make_id  # lazy: avoids an import cycle at module load
    path = str(app.config["DATABASE"])
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    # Dedicated connection for schema work; longer timeouts because startup may
    # collide with another process initializing the same file.
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    if path != ":memory:":
        try:
            # WAL allows readers during writes; :memory: databases don't support it.
            conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower():
                conn.close()
                raise
            # Another initializer holds SQLite; it can enable WAL before releasing the lock.
            # BEGIN IMMEDIATE below still waits and serializes the actual migration.

    # schema_migrations is created alongside SCHEMA so both exist in the same transaction.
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

        # Replace the v4 trigger so edits also clear snooze and action state.
        if not conn.execute("SELECT 1 FROM schema_migrations WHERE version>=5").fetchone():
            conn.execute("DROP TRIGGER IF EXISTS revise_inbound_message")
            conn.execute("""CREATE TRIGGER revise_inbound_message
                AFTER UPDATE OF body,subject,channel,direction ON communications
                WHEN (NEW.direction='Inbound' OR OLD.direction='Inbound')
                AND (NEW.body<>OLD.body OR NEW.subject<>OLD.subject OR NEW.channel<>OLD.channel OR NEW.direction<>OLD.direction)
                BEGIN
                    INSERT INTO message_reviews(message_id) VALUES(NEW.id)
                    ON CONFLICT(message_id) DO UPDATE SET revision=revision+1, decision=NULL,
                        reviewer_id=NULL, reviewed_at=NULL, task_id=NULL, snoozed_until=NULL, action=NULL;
                END""")
        # CREATE TABLE IF NOT EXISTS does not upgrade pre-existing tables.
        # ensure_column() adds any columns introduced after the table was first created.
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
        ensure_column(conn, "message_reviews", "snoozed_until", "TEXT")
        ensure_column(conn, "message_reviews", "action", "TEXT")
        ensure_column(conn, "lead_events", "action", "TEXT")
        ensure_column(conn, "communications", "provider", "TEXT NOT NULL DEFAULT ''")
        ensure_column(conn, "communications", "provider_message_id", "TEXT NOT NULL DEFAULT ''")
        ensure_column(conn, "communications", "queued_at", "TEXT")
        conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_communications_provider_id
                        ON communications(provider, provider_message_id) WHERE provider_message_id <> ''""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_payments_property_date ON payments(property_id, date DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_payments_deal_date ON payments(deal_id, date DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_leads_campaign ON leads(campaign_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_leads_dnc ON leads(do_not_contact)")
        # One-shot data migration flag: backfills below must run only when this
        # version is first applied so retries stay no-ops (migration atomicity tests).
        v2_first_apply = (
            conn.execute("SELECT 1 FROM schema_migrations WHERE version >= 2").fetchone() is None
        )
        conn.execute("INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES (?,?)", (SCHEMA_VERSION, iso_datetime()))
        # Phase 1 seed data: configurable pipeline, default SLA, starter (disabled) automation rules, starter tags.
        _now = iso_datetime()
        if v2_first_apply and conn.execute("SELECT COUNT(*) FROM pipeline_stages").fetchone()[0] == 0:
            for _name, _pos, _color, _won, _lost in DEFAULT_PIPELINE_STAGES:
                conn.execute(
                    "INSERT OR IGNORE INTO pipeline_stages (id,name,position,color,is_won,is_lost,is_active,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (make_id("stage"), _name, _pos, _color, _won, _lost, 1, _now, _now),
                )
        if v2_first_apply and conn.execute("SELECT COUNT(*) FROM sla_policies").fetchone()[0] == 0:
            conn.execute(
                "INSERT OR IGNORE INTO sla_policies (id,name,first_response_hours,followup_overdue_hours,escalate_to_admin,is_active,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                (make_id("sla"), "Default SLA", 24, 24, 1, 1, _now, _now),
            )
        if v2_first_apply and conn.execute("SELECT COUNT(*) FROM automation_rules").fetchone()[0] == 0:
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
        if v2_first_apply and conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0] == 0:
            for _tag, _color in [("Hot", "#e5484d"), ("VIP", "#7c3aed"), ("Investor", "#2563eb"), ("Ready to Buy", "#059669")]:
                conn.execute(
                    "INSERT OR IGNORE INTO tags (id,name,color,created_by,created_at) VALUES (?,?,?,?,?)",
                    (make_id("tag"), _tag, _color, None, _now),
                )
        # Seed the demo workspace only on an empty database. seed_demo_data
        # uses the same connection/transaction (commit=False) and scores its
        # synthetic leads with the trained ML model.
        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            seed_demo_data(
                conn,
                csv_path=Path(app.config["SYNTHETIC_CSV"]),
                password_hasher=hash_password,
                iterations=app.config["PASSWORD_ITERATIONS"],
                commit=False,
            )
            # Demo history is already established when the workspace opens.
            conn.execute("DELETE FROM lead_events")
        if v2_first_apply:
            # One-shot v2 data migration: give every lead a stage-entry timestamp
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
        # Everything above (schema + migrations + seed + repairs) is one atomic unit.
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except sqlite3.Error:
            pass  # preserve the original migration failure; close releases the connection
        finally:
            conn.close()
        raise
    # Startup connection is intentionally short-lived; requests use get_db().
    conn.close()
