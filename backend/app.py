"""EstateIQ JSON API using Flask and SQLite.

Run locally with ``python3 -m backend.app``. This built-in Flask server is for
local development only; use a production WSGI server and HTTPS in deployment.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import sqlite3
import sys
import uuid
from datetime import date, datetime, time, timedelta, timezone
from functools import wraps
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

from flask import Flask, current_app, g, jsonify, request
from werkzeug.serving import WSGIRequestHandler
from werkzeug.exceptions import HTTPException

from .matching import match_properties
from .scoring import MODEL_VERSION, ModelUnavailableError, features_from_lead, metrics as model_metrics, predict
from .seed import seed_demo_data

if __name__ == "__main__":
    # `python -m backend.app` runs this file as __main__, but sibling route
    # modules do `from .app import ...`, which would execute a SECOND copy of
    # this module with a divergent ApiError class — error handlers registered
    # for the first class then miss the siblings' exceptions (401s came back
    # as 500s). Alias the running module under its real name so every import
    # resolves to this single instance.
    sys.modules.setdefault("backend.app", sys.modules[__name__])
    _parent = sys.modules.get("backend")
    if _parent is not None:
        _parent.app = sys.modules[__name__]

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = Path(__file__).resolve().parent / "instance" / "estateiq.sqlite3"
DEFAULT_SYNTHETIC_CSV = ROOT / "ml" / "data" / "leads_synthetic.csv"
PAKISTAN_TZ = ZoneInfo("Asia/Karachi")

SOURCES = {"Property Portal", "Website", "Referral", "Walk-in", "Social Media", "Billboard", "Cold Call"}
PROPERTY_TYPES = {"Apartment", "Flat", "House", "Villa", "Plot", "Commercial"}
PROPERTY_STATUSES = {"Available", "Reserved", "Sold"}
PROPERTY_SIZE_UNITS = {"sqft", "sqm", "marla", "kanal", "acre"}
PURPOSES = {"Buy", "Invest", "Rent"}
TIMELINES = {"Immediate", "1-3 Months", "3-6 Months", "6+ Months"}
LEAD_STATUSES = {"New", "Contacted", "Qualified", "Site Visit", "Negotiation", "Booking", "Closed Won", "Closed Lost"}
LEAD_OUTCOMES = {"", "Information Only", "Pending Response", "Interested", "Not Interested", "No Match", "Property Unavailable"}
LEAD_LOST_REASONS = {"", "Budget", "Chose competitor", "No response", "Location mismatch", "Timing", "Other"}
FINANCING_READINESS = {"", "Unknown", "Ready / Self-funded", "Financing Required", "Bank Approval Pending", "Bank Approved"}
PLAN_ELIGIBLE_STATUSES = {"Qualified", "Site Visit", "Negotiation", "Booking", "Closed Won"}
FOLLOWUP_TYPES = {"Call", "WhatsApp", "Email", "Meeting", "Site Visit"}
FOLLOWUP_RESPONSES = {
    "",
    "Interested",
    "Not Interested",
    "Pending Response",
    "Requested Alternatives",
    "Requested Callback",
    "Site Visit Scheduled",
    "No Match",
    "Property Unavailable",
    "Information Only",
}
FOLLOWUP_RESPONSE_TO_LEAD_OUTCOME = {
    "Interested": "Interested",
    "Not Interested": "Not Interested",
    "Pending Response": "Pending Response",
    "Requested Alternatives": "Pending Response",
    "Requested Callback": "Pending Response",
    "Site Visit Scheduled": "Interested",
    "No Match": "No Match",
    "Property Unavailable": "Property Unavailable",
    "Information Only": "Information Only",
}
PAYMENT_METHODS = {"Bank Transfer", "Cash", "Card", "Cheque"}
FREQUENCIES = {"Monthly", "Quarterly"}
# Phase 1 CRM foundation: contact preferences, tasks, communications, consent.
PREFERRED_CHANNELS = {"", "Call", "WhatsApp", "SMS", "Email"}
PREFERRED_LANGUAGES = {"", "English", "Urdu", "English/Urdu"}
LEAD_PRIORITIES = {"Low", "Normal", "High", "Urgent"}
TASK_TYPES = {"Call", "WhatsApp", "SMS", "Email", "Meeting", "Site Visit", "Document", "Escalation", "General"}
TASK_STATUSES = {"Pending", "InProgress", "Completed", "Cancelled"}
TASK_PRIORITIES = {"Low", "Normal", "High", "Urgent"}
COMMUNICATION_CHANNELS = {"Call", "WhatsApp", "SMS", "Email", "Meeting", "Note"}
COMMUNICATION_DIRECTIONS = {"Outbound", "Inbound", "Internal"}
COMMUNICATION_STATUSES = {"Logged", "Draft", "Sent", "Delivered", "Read", "Failed", "Received"}
CONSENT_CHANNELS = {"WhatsApp", "SMS", "Email", "Call"}
CONSENT_STATUSES = {"Granted", "Denied", "OptedOut", "Unknown"}
CAMPAIGN_STATUSES = {"Active", "Paused", "Completed"}
AUTOMATION_RUN_STATUSES = {"Queued", "Executed", "Skipped", "Failed"}
# Default pipeline seeded into pipeline_stages on first migration (admin-configurable thereafter).
DEFAULT_PIPELINE_STAGES = [
    ("New", 1, "#4d8de8", 0, 0),
    ("Contacted", 2, "#36a4cc", 0, 0),
    ("Qualified", 3, "#8168df", 0, 0),
    ("Site Visit", 4, "#dd79a8", 0, 0),
    ("Negotiation", 5, "#eaa149", 0, 0),
    ("Booking", 6, "#4386e8", 0, 0),
    ("Closed Won", 7, "#27a77d", 1, 0),
    ("Closed Lost", 8, "#a0aab5", 0, 1),
]
EMAIL_PATTERN = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
MAX_REMEMBERED_SESSION_SECONDS = 7 * 24 * 60 * 60
MAX_TAB_SESSION_SECONDS = 12 * 60 * 60
MAX_PAGE_SIZE = 5000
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
    occurred_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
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
CREATE INDEX IF NOT EXISTS idx_leads_campaign ON leads(campaign_id);
CREATE INDEX IF NOT EXISTS idx_leads_dnc ON leads(do_not_contact);
CREATE TRIGGER IF NOT EXISTS prevent_lead_delete_with_installment_plan
BEFORE DELETE ON leads
WHEN EXISTS (SELECT 1 FROM installment_plans WHERE lead_id=OLD.id)
BEGIN
    SELECT RAISE(ABORT, 'Lead has an installment plan and cannot be deleted.');
END;
"""


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400, headers: dict[str, str] | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.headers = headers or {}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_datetime(value: datetime | None = None) -> str:
    value = value or utc_now()
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def local_today() -> date:
    return datetime.now(PAKISTAN_TZ).date()


def make_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:14]}"


def hash_password(password: str, *, iterations: int | None = None) -> str:
    iterations = int(iterations or current_app.config.get("PASSWORD_ITERATIONS", 260_000))
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), iterations)
    return f"pbkdf2_sha256${iterations}${salt}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, raw_iterations, salt, expected = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        iterations = int(raw_iterations)
        if iterations < 10_000 or iterations > 2_000_000:
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), iterations).hex()
        return hmac.compare_digest(actual, expected)
    except (AttributeError, TypeError, ValueError):
        return False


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


SCHEMA_VERSION = 2


def initialize_database(app: Flask) -> None:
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
        conn.execute("CREATE INDEX IF NOT EXISTS idx_payments_property_date ON payments(property_id, date DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_payments_deal_date ON payments(deal_id, date DESC)")
        # One-shot data migration flag: backfills below must run only when this
        # version is first applied so retries stay no-ops (migration atomicity tests).
        v2_first_apply = (
            conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (SCHEMA_VERSION,)).fetchone() is None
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
        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            seed_demo_data(
                conn,
                csv_path=Path(app.config["SYNTHETIC_CSV"]),
                password_hasher=hash_password,
                iterations=app.config["PASSWORD_ITERATIONS"],
                commit=False,
            )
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


def parse_json_object() -> dict[str, Any]:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError("Send a JSON object in the request body.", 400)
    return data


def clean_text(value: Any, field: str, *, required: bool = False, max_length: int = 300, default: str = "") -> str:
    text = str(value if value is not None else default).strip()
    if required and not text:
        raise ApiError(f"{field} is required.")
    if len(text) > max_length:
        raise ApiError(f"{field} must be {max_length} characters or fewer.")
    return text


def parse_optional_number(value: Any, field: str, *, minimum: float = 0.0, maximum: float | None = None) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ApiError(f"{field} must be a number.")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ApiError(f"{field} must be a number.") from None
    if not math.isfinite(number):
        raise ApiError(f"{field} must be a finite number.")
    if number < minimum:
        raise ApiError(f"{field} must be at least {minimum}.")
    if maximum is not None and number > maximum:
        raise ApiError(f"{field} must be no more than {maximum}.")
    return number


def parse_integer(value: Any, field: str, *, minimum: int | None = None, maximum: int | None = None, default: int | None = None) -> int:
    if value is None or value == "":
        if default is not None:
            return default
        raise ApiError(f"{field} is required.")
    if isinstance(value, bool):
        raise ApiError(f"{field} must be a whole number.")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ApiError(f"{field} must be a whole number.") from None
    if not math.isfinite(number) or not number.is_integer():
        raise ApiError(f"{field} must be a whole number.")
    result = int(number)
    if minimum is not None and result < minimum:
        raise ApiError(f"{field} must be at least {minimum}.")
    if maximum is not None and result > maximum:
        raise ApiError(f"{field} must be no more than {maximum}.")
    return result


def parse_pagination(*, default_page_size: int = 50) -> dict[str, int] | None:
    """Parse optional 1-based pagination. Omitting both params preserves array responses."""
    if "page" not in request.args and "pageSize" not in request.args:
        return None
    page = parse_integer(request.args.get("page", 1), "page", minimum=1, maximum=1_000_000, default=1)
    page_size = parse_integer(
        request.args.get("pageSize", default_page_size),
        "pageSize",
        minimum=1,
        maximum=MAX_PAGE_SIZE,
        default=default_page_size,
    )
    return {"page": page, "pageSize": page_size}


def list_response(
    conn: sqlite3.Connection,
    select_sql: str,
    count_sql: str,
    args: list[Any],
    serializer: Callable[[sqlite3.Row], dict[str, Any]],
    pagination: dict[str, int] | None,
    *,
    extra: dict[str, Any] | None = None,
):
    """Return the legacy array or a bounded page envelope for a collection route."""
    if pagination is None:
        rows = conn.execute(select_sql, args).fetchall()
        return jsonify([serializer(row) for row in rows])

    total = int(conn.execute(count_sql, args).fetchone()[0])
    page_size = pagination["pageSize"]
    total_pages = max(1, math.ceil(total / page_size))
    page_number = min(pagination["page"], total_pages)
    offset = (page_number - 1) * page_size
    rows = conn.execute(f"{select_sql} LIMIT ? OFFSET ?", [*args, page_size, offset]).fetchall()
    result: dict[str, Any] = {
        "items": [serializer(row) for row in rows],
        "pagination": {
            "page": page_number,
            "pageSize": page_size,
            "totalItems": total,
            "totalPages": total_pages,
            "hasNext": page_number < total_pages,
            "hasPrevious": page_number > 1,
        },
    }
    if extra:
        result.update(extra)
    return jsonify(result)


def session_ttl_seconds(remember_me: bool) -> int:
    remembered = min(
        MAX_REMEMBERED_SESSION_SECONDS,
        max(1, int(current_app.config["TOKEN_TTL_SECONDS"])),
    )
    if remember_me:
        return remembered
    tab_ttl = min(
        MAX_TAB_SESSION_SECONDS,
        max(1, int(current_app.config["NON_REMEMBERED_TOKEN_TTL_SECONDS"])),
    )
    return min(remembered, tab_ttl)


def client_ip_address() -> str:
    """Resolve a client address only through explicitly trusted proxies.

    Proxies must replace (not append untrusted client values to) the forwarded
    header. ``TRUSTED_PROXY_COUNT`` controls how many rightmost proxy hops are
    trusted; with the default zero, forwarded headers are ignored.
    """
    remote = request.remote_addr or "unknown"
    trusted_count = max(0, int(current_app.config.get("TRUSTED_PROXY_COUNT", 0)))
    if trusted_count <= 0:
        return remote
    raw_forwarded = request.headers.get("X-Forwarded-For", "")
    forwarded: list[str] = []
    for item in raw_forwarded.split(","):
        candidate = item.strip()
        if not candidate:
            continue
        try:
            forwarded.append(str(ipaddress.ip_address(candidate)))
        except ValueError:
            continue
    if not forwarded:
        return remote
    chain = forwarded + [remote]
    client_index = max(0, len(chain) - trusted_count - 1)
    return chain[client_index]


def _auth_rate_limit_key(scope: str) -> str:
    client_address = client_ip_address()
    secret = current_app.config["AUTH_RATE_LIMIT_HASH_SECRET"]
    if isinstance(secret, str):
        secret = secret.encode("utf-8")
    key_material = f"{scope}\0{client_address}".encode("utf-8")
    return hmac.new(secret, key_material, hashlib.sha256).hexdigest()


def enforce_auth_rate_limit(scope: str, *, check_only: bool = False) -> None:
    """Apply a persistent per-client fixed-window limit.

    Public registration/recovery requests count on every attempt. Login calls
    this in check-only mode before auth, then records only failed credentials.
    """
    window_seconds = max(1, int(current_app.config["AUTH_RATE_LIMIT_WINDOW_SECONDS"]))
    max_attempts = max(1, int(current_app.config[f"{scope.upper()}_RATE_LIMIT_ATTEMPTS"]))
    key_hash = _auth_rate_limit_key(scope)
    now = int(utc_now().timestamp())
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT window_started,request_count FROM auth_rate_limits WHERE key_hash=?",
            (key_hash,),
        ).fetchone()
        expired = row is None or now >= int(row["window_started"]) + window_seconds
        if not expired and int(row["request_count"]) >= max_attempts:
            retry_after = max(1, int(row["window_started"]) + window_seconds - now)
            conn.commit()
            label = {"login": "sign-in", "register": "registration", "forgot": "password reset", "reset": "password reset"}.get(scope, "request")
            raise ApiError(
                f"Too many {label} attempts. Try again in {retry_after} seconds.",
                429,
                {"Retry-After": str(retry_after)},
            )
        if not check_only:
            if expired:
                conn.execute(
                    """INSERT INTO auth_rate_limits (key_hash,window_started,request_count) VALUES (?,?,1)
                       ON CONFLICT(key_hash) DO UPDATE SET window_started=excluded.window_started,request_count=1""",
                    (key_hash, now),
                )
            else:
                conn.execute(
                    "UPDATE auth_rate_limits SET request_count=request_count+1 WHERE key_hash=?",
                    (key_hash,),
                )
        conn.execute("DELETE FROM auth_rate_limits WHERE window_started<?", (now - 2 * window_seconds,))
        conn.commit()
    except ApiError:
        if conn.in_transaction:
            conn.rollback()
        raise
    except sqlite3.Error:
        if conn.in_transaction:
            conn.rollback()
        raise


def clear_auth_rate_limit(scope: str) -> None:
    key_hash = _auth_rate_limit_key(scope)
    conn = get_db()
    conn.execute("DELETE FROM auth_rate_limits WHERE key_hash=?", (key_hash,))
    conn.commit()


def parse_date(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise ApiError(f"{field} must use YYYY-MM-DD format.")
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except (TypeError, ValueError):
        raise ApiError(f"{field} must use YYYY-MM-DD format.") from None


def parse_timestamp(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ApiError(f"{field} must be a valid ISO 8601 date/time.")
    raw = value.strip()
    try:
        if len(raw) == 10:
            parsed = datetime.combine(date.fromisoformat(raw), time.min, tzinfo=timezone.utc)
        else:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        raise ApiError(f"{field} must be a valid ISO 8601 date/time.") from None
    return iso_datetime(parsed)


def enum_value(value: Any, field: str, options: set[str], *, default: str | None = None) -> str:
    normalized = str(value if value is not None else default or "").strip()
    if normalized not in options:
        valid = ", ".join(sorted(options))
        raise ApiError(f"{field} must be one of: {valid}.")
    return normalized


def serialize_user(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "name": row["name"], "email": row["email"], "role": row["role"],
        "phone": row["phone"], "title": row["title"], "active": bool(row["active"]), "createdAt": row["created_at"],
    }


def serialize_lead(row: sqlite3.Row) -> dict[str, Any]:
    try:
        factors = json.loads(row["factors_json"] or "[]")
    except (TypeError, json.JSONDecodeError):
        factors = []
    return {
        "id": row["id"], "name": row["name"], "email": row["email"], "phone": row["phone"],
        "source": row["source"], "propertyType": row["property_type"], "propertyTitle": row["property_title"],
        "location": row["location"], "budgetMin": row["budget_min"], "budgetMax": row["budget_max"],
        "purpose": row["purpose"], "timeline": row["timeline"], "status": row["status"],
        "temperature": row["temperature"], "score": row["score"], "probability": row["probability"],
        "factors": factors, "modelVersion": row["model_version"], "agentId": row["agent_id"], "notes": row["notes"],
        "createdAt": row["created_at"], "updatedAt": row["updated_at"], "lastContactAt": row["last_contact_at"],
        "followupsDone": row["followups_done"],
        "requiredSize": row["required_size"] if "required_size" in row.keys() else None,
        "requiredBedrooms": row["required_bedrooms"] if "required_bedrooms" in row.keys() else None,
        "financingReadiness": row["financing_readiness"] if "financing_readiness" in row.keys() else "Unknown",
        "preferredContactTime": row["preferred_contact_time"] if "preferred_contact_time" in row.keys() else "",
        "outcome": row["outcome"] if "outcome" in row.keys() else "",
        "lostReason": row["lost_reason"] if "lost_reason" in row.keys() else "",
        "preferredChannel": row["preferred_channel"] if "preferred_channel" in row.keys() else "",
        "preferredLanguage": row["preferred_language"] if "preferred_language" in row.keys() else "",
        "doNotContact": bool(row["do_not_contact"]) if "do_not_contact" in row.keys() else False,
        "nextAction": row["next_action"] if "next_action" in row.keys() else "",
        "campaignId": row["campaign_id"] if "campaign_id" in row.keys() else None,
        "priority": row["priority"] if "priority" in row.keys() else "Normal",
        "stageEnteredAt": row["stage_entered_at"] if "stage_entered_at" in row.keys() else None,
        "lastOutboundAt": row["last_outbound_at"] if "last_outbound_at" in row.keys() else None,
        "lastInboundAt": row["last_inbound_at"] if "last_inbound_at" in row.keys() else None,
    }


def serialize_followup(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "leadId": row["lead_id"], "agentId": row["agent_id"], "type": row["type"],
        "dueAt": row["due_at"], "status": row["status"], "completedAt": row["completed_at"],
        "outcome": row["outcome"], "notes": row["notes"], "createdAt": row["created_at"],
        "customerResponse": row["customer_response"] if "customer_response" in row.keys() else "",
    }


def serialize_property(row: sqlite3.Row) -> dict[str, Any]:
    try:
        features = json.loads(row["features_json"] or "[]")
    except (TypeError, json.JSONDecodeError):
        features = []
    return {
        "id": row["id"], "propertyTitle": row["title"], "title": row["title"], "location": row["location"],
        "propertyType": row["property_type"], "purpose": row["purpose"], "price": row["price"],
        "size": row["size"], "sizeUnit": row["size_unit"], "bedrooms": row["bedrooms"],
        "features": features if isinstance(features, list) else [], "status": row["status"],
        "imageUrl": row["image_url"], "createdAt": row["created_at"], "updatedAt": row["updated_at"],
    }


def serialize_plan(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "leadId": row["lead_id"], "agentId": row["agent_id"],
        "propertyTitle": row["property_title"],
        "propertyId": row["property_id"] if "property_id" in row.keys() else None,
        "dealId": row["deal_id"] if "deal_id" in row.keys() else None,
        "totalAmount": row["total_amount"], "downPayment": row["down_payment"],
        "installmentsCount": row["installments_count"], "frequency": row["frequency"], "startDate": row["start_date"],
        "status": row["status"], "createdAt": row["created_at"],
    }


def serialize_deal(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "leadId": row["lead_id"], "propertyId": row["property_id"], "agentId": row["agent_id"],
        "stage": row["stage"], "agreedPrice": row["agreed_price"], "bookingAmount": row["booking_amount"],
        "notes": row["notes"], "createdAt": row["created_at"], "updatedAt": row["updated_at"],
    }


def serialize_notification(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "leadId": row["lead_id"], "type": row["type"], "title": row["title"],
        "body": row["body"], "createdAt": row["created_at"], "readAt": row["read_at"],
        "unread": row["read_at"] is None,
    }


def serialize_installment(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "planId": row["plan_id"], "number": row["number"], "dueDate": row["due_date"],
        "amount": row["amount"], "paidAmount": row["paid_amount"], "status": row["status"], "paidDate": row["paid_date"],
    }


def serialize_payment(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "installmentId": row["installment_id"], "planId": row["plan_id"], "leadId": row["lead_id"],
        "propertyId": row["property_id"] if "property_id" in row.keys() else None,
        "dealId": row["deal_id"] if "deal_id" in row.keys() else None,
        "amount": row["amount"], "date": row["date"], "method": row["method"], "reference": row["reference"],
        "receiptNo": row["receipt_no"],
    }


def serialize_activity(row: sqlite3.Row) -> dict[str, Any]:
    return {"id": row["id"], "leadId": row["lead_id"], "agentId": row["agent_id"], "type": row["type"], "text": row["text"], "at": row["at"]}


def serialize_pipeline_stage(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "name": row["name"], "position": row["position"], "color": row["color"],
        "isWon": bool(row["is_won"]), "isLost": bool(row["is_lost"]), "isActive": bool(row["is_active"]),
        "createdAt": row["created_at"], "updatedAt": row["updated_at"],
    }


def serialize_consent(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "leadId": row["lead_id"], "channel": row["channel"], "status": row["status"],
        "source": row["source"], "recordedBy": row["recorded_by"], "recordedAt": row["recorded_at"], "notes": row["notes"],
    }


def serialize_communication(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "leadId": row["lead_id"], "agentId": row["agent_id"], "channel": row["channel"],
        "direction": row["direction"], "status": row["status"], "subject": row["subject"], "body": row["body"],
        "outcome": row["outcome"], "occurredAt": row["occurred_at"], "createdAt": row["created_at"], "updatedAt": row["updated_at"],
    }


def serialize_task(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "leadId": row["lead_id"], "agentId": row["agent_id"], "title": row["title"],
        "type": row["type"], "priority": row["priority"], "status": row["status"], "dueAt": row["due_at"],
        "completedAt": row["completed_at"], "notes": row["notes"], "createdAt": row["created_at"], "updatedAt": row["updated_at"],
    }


def serialize_tag(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "name": row["name"], "color": row["color"], "createdBy": row["created_by"], "createdAt": row["created_at"],
    }


def serialize_campaign(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "name": row["name"], "source": row["source"], "status": row["status"], "notes": row["notes"],
        "createdBy": row["created_by"], "createdAt": row["created_at"], "updatedAt": row["updated_at"],
    }


def serialize_automation_rule(row: sqlite3.Row) -> dict[str, Any]:
    try:
        condition = json.loads(row["condition_json"] or "{}")
    except (TypeError, json.JSONDecodeError):
        condition = {}
    try:
        action = json.loads(row["action_json"] or "{}")
    except (TypeError, json.JSONDecodeError):
        action = {}
    return {
        "id": row["id"], "name": row["name"], "triggerType": row["trigger_type"], "condition": condition, "action": action,
        "isActive": bool(row["is_active"]), "createdBy": row["created_by"], "createdAt": row["created_at"], "updatedAt": row["updated_at"],
    }


def serialize_automation_run(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "ruleId": row["rule_id"], "leadId": row["lead_id"], "status": row["status"],
        "detail": row["detail"], "createdAt": row["created_at"],
    }


def serialize_sla_policy(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "name": row["name"], "firstResponseHours": row["first_response_hours"],
        "followupOverdueHours": row["followup_overdue_hours"], "escalateToAdmin": bool(row["escalate_to_admin"]),
        "isActive": bool(row["is_active"]), "createdAt": row["created_at"], "updatedAt": row["updated_at"],
    }


def record_activity(conn: sqlite3.Connection, lead_id: str | None, agent_id: str | None, event_type: str, text: str, *, at: str | None = None) -> None:
    conn.execute(
        "INSERT INTO activities (id,lead_id,agent_id,type,text,at) VALUES (?,?,?,?,?,?)",
        (make_id("act"), lead_id, agent_id, event_type, text, at or iso_datetime()),
    )


def create_notification(
    conn: sqlite3.Connection,
    user_id: str | None,
    lead_id: str | None,
    notification_type: str,
    title: str,
    body: str = "",
    *,
    notification_id: str | None = None,
) -> None:
    if not user_id:
        return
    conn.execute(
        """INSERT OR IGNORE INTO notifications (id,user_id,lead_id,type,title,body,created_at,read_at)
           VALUES (?,?,?,?,?,?,?,NULL)""",
        (notification_id or make_id("notification"), user_id, lead_id, notification_type, title, body, iso_datetime()),
    )


def sync_due_notifications(conn: sqlite3.Connection, user_id: str, is_admin: bool) -> None:
    """Create/retire due reminder notifications without duplicating them."""
    now = iso_datetime()
    today = local_today().isoformat()

    if is_admin:
        followups = conn.execute(
            """SELECT f.*,l.name AS lead_name FROM followups f JOIN leads l ON l.id=f.lead_id
               WHERE f.status='Pending' AND f.due_at<=? ORDER BY f.due_at LIMIT 100""",
            (now,),
        ).fetchall()
    else:
        followups = conn.execute(
            """SELECT f.*,l.name AS lead_name FROM followups f JOIN leads l ON l.id=f.lead_id
               WHERE f.status='Pending' AND f.due_at<=? AND f.agent_id=? AND l.agent_id=?
               ORDER BY f.due_at LIMIT 100""",
            (now, user_id, user_id),
        ).fetchall()

    for item in followups:
        conn.execute(
            """INSERT OR IGNORE INTO notifications (id,user_id,lead_id,type,title,body,created_at,read_at)
               VALUES (?,?,?,?,?,?,?,NULL)""",
            (
                f"followup_due_{item['id']}", item["agent_id"], item["lead_id"], "followup",
                f"{item['type']} due", f"{item['lead_name']} · {item['notes'] or 'Follow-up scheduled'}", now,
            ),
        )
    active_followup_notifications = {f"followup_due_{item['id']}" for item in followups}

    if is_admin:
        payments = conn.execute(
            """SELECT i.*,p.agent_id,p.lead_id,p.property_title,l.name AS lead_name
               FROM installments i JOIN installment_plans p ON p.id=i.plan_id JOIN leads l ON l.id=p.lead_id
               WHERE i.status<>'Paid' AND i.due_date<=? ORDER BY i.due_date LIMIT 100""",
            (today,),
        ).fetchall()
    else:
        payments = conn.execute(
            """SELECT i.*,p.agent_id,p.lead_id,p.property_title,l.name AS lead_name
               FROM installments i JOIN installment_plans p ON p.id=i.plan_id JOIN leads l ON l.id=p.lead_id
               WHERE i.status<>'Paid' AND i.due_date<=? AND p.agent_id=? AND l.agent_id=?
               ORDER BY i.due_date LIMIT 100""",
            (today, user_id, user_id),
        ).fetchall()

    for item in payments:
        outstanding = max(0, int(item["amount"] or 0) - int(item["paid_amount"] or 0))
        conn.execute(
            """INSERT OR IGNORE INTO notifications (id,user_id,lead_id,type,title,body,created_at,read_at)
               VALUES (?,?,?,?,?,?,?,NULL)""",
            (
                f"payment_due_{item['id']}", item["agent_id"], item["lead_id"], "payment",
                "Overdue payment" if item["due_date"] < today else "Payment due today",
                f"{item['lead_name']} · {item['property_title']} · PKR {outstanding:,}", now,
            ),
        )
    active_payment_notifications = {f"payment_due_{item['id']}" for item in payments}

    # Phase 1: overdue tasks also surface as notifications (same idempotent pattern).
    try:
        if is_admin:
            tasks = conn.execute(
                """SELECT t.*,l.name AS lead_name FROM tasks t JOIN leads l ON l.id=t.lead_id
                   WHERE t.status IN ('Pending','InProgress') AND t.due_at<=? ORDER BY t.due_at LIMIT 100""",
                (now,),
            ).fetchall()
        else:
            tasks = conn.execute(
                """SELECT t.*,l.name AS lead_name FROM tasks t JOIN leads l ON l.id=t.lead_id
                   WHERE t.status IN ('Pending','InProgress') AND t.due_at<=? AND t.agent_id=? AND l.agent_id=?
                   ORDER BY t.due_at LIMIT 100""",
                (now, user_id, user_id),
            ).fetchall()
    except sqlite3.OperationalError:
        tasks = []
    for item in tasks:
        conn.execute(
            """INSERT OR IGNORE INTO notifications (id,user_id,lead_id,type,title,body,created_at,read_at)
               VALUES (?,?,?,?,?,?,?,NULL)""",
            (
                f"task_due_{item['id']}", item["agent_id"], item["lead_id"], "task",
                f"Task overdue: {item['title']}", f"{item['lead_name']} · {item['type']} · {item['priority']}", now,
            ),
        )
    active_task_notifications = {f"task_due_{item['id']}" for item in tasks}

    # Phase 1 SLA rules: first-response timer + overdue-task escalation to admins.
    sla_first_response: set[str] = set()
    sla_task_escalations: set[str] = set()
    try:
        policy = conn.execute("SELECT * FROM sla_policies WHERE is_active=1 ORDER BY created_at LIMIT 1").fetchone()
    except sqlite3.OperationalError:
        policy = None
    if policy is not None:
        fr_cutoff = iso_datetime(utc_now() - timedelta(hours=int(policy["first_response_hours"])))
        fu_cutoff = iso_datetime(utc_now() - timedelta(hours=int(policy["followup_overdue_hours"])))
        sla_scope = "" if is_admin else " AND l.agent_id=?"
        sla_args: list[Any] = [] if is_admin else [user_id]
        breaches = conn.execute(
            f"""SELECT l.id,l.name,l.agent_id FROM leads l
                WHERE l.do_not_contact=0
                  AND COALESCE(l.stage_entered_at,l.created_at) < ?
                  AND (l.last_outbound_at IS NULL OR l.last_outbound_at < COALESCE(l.stage_entered_at,l.created_at))
                  AND l.status NOT IN (SELECT name FROM pipeline_stages WHERE is_won=1 OR is_lost=1)
                  {sla_scope}""",
            [fr_cutoff, *sla_args],
        ).fetchall()
        admin_ids: list[str] = []
        if is_admin and policy["escalate_to_admin"]:
            admin_ids = [r["id"] for r in conn.execute("SELECT id FROM users WHERE role='admin' AND active=1").fetchall()]
        for item in breaches:
            conn.execute(
                """INSERT OR IGNORE INTO notifications (id,user_id,lead_id,type,title,body,created_at,read_at)
                   VALUES (?,?,?,?,?,?,?,NULL)""",
                (
                    f"sla_first_{item['id']}", item["agent_id"], item["id"], "sla",
                    "First response SLA breached",
                    f"{item['name']} has had no outbound contact since entering the pipeline", now,
                ),
            )
            sla_first_response.add(f"sla_first_{item['id']}")
            for admin_id in admin_ids:
                if admin_id == item["agent_id"]:
                    continue
                esc_id = f"sla_first_{item['id']}_a{admin_id}"
                conn.execute(
                    """INSERT OR IGNORE INTO notifications (id,user_id,lead_id,type,title,body,created_at,read_at)
                       VALUES (?,?,?,?,?,?,?,NULL)""",
                    (
                        esc_id, admin_id, item["id"], "sla",
                        "First response SLA breached (escalated)",
                        f"{item['name']} has had no outbound contact since entering the pipeline", now,
                    ),
                )
                sla_first_response.add(esc_id)
        if policy["escalate_to_admin"] and admin_ids:
            overdue_tasks = conn.execute(
                f"""SELECT t.id,t.title,t.lead_id,l.name AS lead_name FROM tasks t JOIN leads l ON l.id=t.lead_id
                    WHERE t.status IN ('Pending','InProgress') AND t.due_at < ?
                      {'AND t.agent_id=?' if not is_admin else ''}""",
                [fu_cutoff, *([] if is_admin else [user_id])],
            ).fetchall()
            for item in overdue_tasks:
                for admin_id in admin_ids:
                    esc_id = f"task_escal_{item['id']}_a{admin_id}"
                    conn.execute(
                        """INSERT OR IGNORE INTO notifications (id,user_id,lead_id,type,title,body,created_at,read_at)
                           VALUES (?,?,?,?,?,?,?,NULL)""",
                        (
                            esc_id, admin_id, item["lead_id"], "sla",
                            "Overdue task escalated",
                            f"{item['lead_name']} · {item['title']}", now,
                        ),
                    )
                    sla_task_escalations.add(esc_id)
    active_notification_ids = (
        active_followup_notifications | active_payment_notifications | active_task_notifications
        | sla_first_response | sla_task_escalations
    )

    stale = conn.execute(
        """SELECT id FROM notifications WHERE user_id=? AND read_at IS NULL
           AND (id LIKE 'followup_due_%' OR id LIKE 'payment_due_%' OR id LIKE 'task_due_%'
                OR id LIKE 'sla_first_%' OR id LIKE 'task_escal_%')""",
        (user_id,),
    ).fetchall()
    for item in stale:
        if item["id"] not in active_notification_ids:
            conn.execute("UPDATE notifications SET read_at=? WHERE id=?", (now, item["id"]))
    conn.commit()


def persist_property_matches(conn: sqlite3.Connection, lead_id: str, result: dict[str, Any]) -> None:
    conn.execute("DELETE FROM property_matches WHERE lead_id=?", (lead_id,))
    generated_at = iso_datetime()
    for item in result.get("matches") or []:
        conn.execute(
            """INSERT OR REPLACE INTO property_matches
               (id,lead_id,property_id,match_score,matching_reasons_json,unmet_requirements_json,match_type,generated_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (
                make_id("match"), lead_id, item.get("propertyId"), int(item.get("matchScore") or 0),
                json.dumps(item.get("matchingReasons") or [], ensure_ascii=False),
                json.dumps(item.get("unmetRequirements") or [], ensure_ascii=False),
                item.get("matchType") or "exact", generated_at,
            ),
        )


def lead_matching_response(conn: sqlite3.Connection, lead_id: str, *, limit: int = 5) -> dict[str, Any]:
    lead_row = conn.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
    if lead_row is None:
        raise ApiError("Lead not found.", 404)
    property_rows = conn.execute("SELECT * FROM properties WHERE status='Available' ORDER BY title COLLATE NOCASE").fetchall()
    result = match_properties(serialize_lead(lead_row), [serialize_property(row) for row in property_rows], limit=limit)
    persist_property_matches(conn, lead_id, result)
    return result


# HttpOnly mirror of the bearer token, set at login. It lets the browser
# authenticate automatically even when a proxy/tunnel in front of the app
# (e.g. the Arena LM preview) strips the Authorization header.
SESSION_COOKIE_NAME = "estateiq_session"


def require_auth(fn: Callable) -> Callable:
    """Accept bearer/custom token headers first, then the HttpOnly session cookie."""

    @wraps(fn)
    def wrapped(*args: Any, **kwargs: Any):
        header = request.headers.get("Authorization", "")
        scheme, _, bearer_token = header.partition(" ")
        candidates: list[tuple[str, str]] = []
        if scheme.lower() == "bearer" and bearer_token.strip():
            candidates.append(("authorization", bearer_token.strip()))
        x_token = (request.headers.get("X-EstateIQ-Token") or "").strip()
        if x_token:
            candidates.append(("x-token", x_token))
        cookie_token = (request.cookies.get(SESSION_COOKIE_NAME) or "").strip()
        if cookie_token:
            candidates.append(("cookie", cookie_token))
        if not candidates:
            current_app.logger.info("Auth rejected (no bearer): %s %s", request.method, request.path)
            raise ApiError("Authentication required. Sign in and retry.", 401)
        conn = get_db()
        now = iso_datetime()
        for _, token in candidates:
            token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
            row = conn.execute(
                """SELECT users.* FROM sessions
                   JOIN users ON users.id=sessions.user_id
                   WHERE sessions.token_hash=? AND sessions.expires_at>? AND users.active=1""",
                (token_hash, now),
            ).fetchone()
            if row is not None:
                g.current_user = row
                return fn(*args, **kwargs)
            # The presented token did not authenticate: drop its row if it is
            # an expired/revoked leftover, then try the next candidate.
            conn.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,))
            conn.commit()
        current_app.logger.info("Auth rejected (unknown/expired token): %s %s", request.method, request.path)
        raise ApiError("Your session is invalid or has expired. Please sign in again.", 401)
    return wrapped


def current_user() -> sqlite3.Row:
    return g.current_user


def require_admin() -> None:
    if current_user()["role"] != "admin":
        raise ApiError("Administrator access is required for this action.", 403)


def active_agent(conn: sqlite3.Connection, agent_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM users WHERE id=? AND role='agent' AND active=1", (agent_id,)).fetchone()
    if row is None:
        raise ApiError("Choose an active sales agent.", 400)
    return row


def get_visible_lead(conn: sqlite3.Connection, lead_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
    if row is None or (current_user()["role"] != "admin" and row["agent_id"] != current_user()["id"]):
        raise ApiError("Lead not found.", 404)
    return row


def active_stage_names(conn: sqlite3.Connection) -> set[str]:
    """Active pipeline stage names from the configurable table (fallback to defaults)."""
    try:
        rows = conn.execute("SELECT name FROM pipeline_stages WHERE is_active=1").fetchall()
    except sqlite3.OperationalError:
        return set(LEAD_STATUSES)
    names = {row["name"] for row in rows}
    return names if names else set(LEAD_STATUSES)


def get_visible_plan(conn: sqlite3.Connection, plan_id: str) -> sqlite3.Row:
    row = conn.execute(
        """SELECT p.*,l.agent_id AS lead_agent_id
           FROM installment_plans p JOIN leads l ON l.id=p.lead_id WHERE p.id=?""",
        (plan_id,),
    ).fetchone()
    user = current_user()
    if row is None or (user["role"] != "admin" and (row["agent_id"] != user["id"] or row["lead_agent_id"] != user["id"])):
        raise ApiError("Installment plan not found.", 404)
    return row


def property_values(data: dict[str, Any], *, existing: dict[str, Any] | None = None) -> dict[str, Any]:
    old = existing or {}
    merged: dict[str, Any] = dict(old)
    merged.update(data)
    if data.get("title") is not None and data.get("propertyTitle") is None:
        merged["propertyTitle"] = data["title"]
    title = clean_text(merged.get("propertyTitle") or merged.get("title"), "Property title", required=True, max_length=200)
    location = clean_text(merged.get("location"), "Location", required=True, max_length=200)
    property_type = enum_value(merged.get("propertyType"), "Property type", PROPERTY_TYPES)
    purpose = enum_value(merged.get("purpose", "Buy"), "Purpose", PURPOSES, default="Buy")
    if merged.get("price") is None or merged.get("price") == "":
        raise ApiError("Price is required.")
    price = parse_integer(merged.get("price"), "Price", minimum=0, maximum=10**15)
    size = parse_optional_number(merged.get("size"), "Size", minimum=0, maximum=10**12)
    size_unit = enum_value(merged.get("sizeUnit", "sqft"), "Size unit", PROPERTY_SIZE_UNITS, default="sqft")
    bedrooms_raw = merged.get("bedrooms")
    bedrooms = None if bedrooms_raw is None or bedrooms_raw == "" else parse_integer(bedrooms_raw, "Bedrooms", minimum=0, maximum=100, default=0)
    status = enum_value(merged.get("status", "Available"), "Property status", PROPERTY_STATUSES, default="Available")
    image_url = clean_text(merged.get("imageUrl"), "Image URL", max_length=1000)
    raw_features = merged.get("features") or []
    if isinstance(raw_features, str):
        raw_features = [part.strip() for part in raw_features.split(",") if part.strip()]
    if not isinstance(raw_features, list):
        raise ApiError("Features must be a list or comma-separated string.")
    features = [clean_text(item, "Feature", max_length=120) for item in raw_features if clean_text(item, "Feature", max_length=120)]
    return {
        "title": title, "location": location, "property_type": property_type, "purpose": purpose,
        "price": price, "size": size, "size_unit": size_unit, "bedrooms": bedrooms,
        "features_json": json.dumps(features, ensure_ascii=False), "status": status, "image_url": image_url,
    }


def default_stage_name(conn: sqlite3.Connection | None) -> str:
    """Default lead stage = the first ACTIVE pipeline stage by position.

    Falls back to the shipped default only when the pipeline table is
    unavailable (conn=None callers), never silently to the literal "New" —
    an admin may rename that stage out of the pipeline.
    """
    if conn is not None:
        row = conn.execute(
            "SELECT name FROM pipeline_stages WHERE is_active=1 ORDER BY position LIMIT 1"
        ).fetchone()
        if row is not None:
            return row["name"]
    return DEFAULT_PIPELINE_STAGES[0][0]


def sync_lead_contact_clocks(conn: sqlite3.Connection, lead_id: str) -> None:
    """Recompute a lead's last-inbound / last-outbound / last-contact clocks
    from history.

    Qualifying outbound = communications that represent an actual contact
    attempt (Logged/Sent/Delivered/Read — Draft and Failed never move the
    clock) plus Completed follow-ups, so a quick-log stamp survives later
    edits. Rebuilding from history means draft saves, record edits, status
    reverts and deletions can never corrupt the SLA first-response clock.
    Timestamps are canonical UTC ISO strings, so string comparison orders them.
    """

    def _latest(*values: str | None) -> str | None:
        best: str | None = None
        for value in values:
            if value and (best is None or value > best):
                best = value
        return best

    outbound = conn.execute(
        """SELECT MAX(occurred_at) FROM communications
           WHERE lead_id=? AND direction='Outbound'
             AND status IN ('Logged','Sent','Delivered','Read')""",
        (lead_id,),
    ).fetchone()[0]
    followups = conn.execute(
        "SELECT MAX(completed_at) FROM followups WHERE lead_id=? AND status='Completed'",
        (lead_id,),
    ).fetchone()[0]
    inbound = conn.execute(
        "SELECT MAX(occurred_at) FROM communications WHERE lead_id=? AND direction='Inbound'",
        (lead_id,),
    ).fetchone()[0]
    last_outbound = _latest(outbound, followups)
    last_contact = _latest(last_outbound, inbound)
    conn.execute(
        "UPDATE leads SET last_outbound_at=?, last_inbound_at=?, last_contact_at=?, updated_at=? WHERE id=?",
        (last_outbound, inbound, last_contact, iso_datetime(), lead_id),
    )


def build_lead_values(
    data: dict[str, Any], *, existing: sqlite3.Row | None = None, conn: sqlite3.Connection | None = None
) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    old = serialize_lead(existing) if existing else {}
    allowed = {
        "name", "email", "phone", "source", "propertyType", "propertyTitle", "location", "budgetMin", "budgetMax",
        "purpose", "timeline", "status", "agentId", "notes", "requiredSize", "requiredBedrooms",
        "financingReadiness", "preferredContactTime", "outcome", "lostReason",
        "preferredChannel", "preferredLanguage", "doNotContact", "nextAction", "campaignId", "priority",
    }
    for key in allowed:
        if key in data:
            merged[key] = data[key]
        elif key in old:
            merged[key] = old[key]

    name = clean_text(merged.get("name"), "Name", required=True, max_length=100)
    if len(name) < 2:
        raise ApiError("Name must contain at least 2 characters.")
    email = clean_text(merged.get("email"), "Email", max_length=254).lower()
    if email and not EMAIL_PATTERN.fullmatch(email):
        raise ApiError("Enter a valid email address.")
    phone = clean_text(merged.get("phone"), "Phone number", max_length=40)
    if not email and not phone:
        raise ApiError("Provide a phone number or email address so the team can contact this lead.")
    source = enum_value(merged.get("source"), "Lead source", SOURCES)
    property_type = enum_value(merged.get("propertyType"), "Property type", PROPERTY_TYPES)
    location = clean_text(merged.get("location"), "Location", required=True, max_length=200)
    property_title = clean_text(merged.get("propertyTitle"), "Property title", max_length=200, default=f"{property_type} · {location}") or f"{property_type} · {location}"
    purpose = enum_value(merged.get("purpose"), "Purpose", PURPOSES)
    timeline = enum_value(merged.get("timeline"), "Timeline", TIMELINES)
    valid_stages = active_stage_names(conn) if conn is not None else set(LEAD_STATUSES)
    # No explicit status (public inquiries, minimal creates) → first ACTIVE
    # stage by position; never the literal "New", which may have been renamed.
    status = enum_value(merged.get("status") or default_stage_name(conn), "Pipeline stage", valid_stages)
    budget_min = parse_integer(merged.get("budgetMin", 0), "Minimum budget", minimum=0, default=0)
    budget_max = parse_integer(merged.get("budgetMax"), "Maximum budget", minimum=1)
    if budget_min > budget_max:
        raise ApiError("Minimum budget must be less than or equal to maximum budget.")
    notes = clean_text(merged.get("notes"), "Notes", max_length=4000)
    agent_id = clean_text(merged.get("agentId"), "Assigned agent", max_length=100)
    required_size = parse_optional_number(merged.get("requiredSize"), "Required size", minimum=0, maximum=10**12)
    required_bedrooms_raw = merged.get("requiredBedrooms")
    required_bedrooms = (
        None
        if required_bedrooms_raw is None or required_bedrooms_raw == ""
        else parse_integer(required_bedrooms_raw, "Required bedrooms", minimum=0, maximum=100, default=0)
    )
    financing_readiness = enum_value(merged.get("financingReadiness", "Unknown"), "Financing readiness", FINANCING_READINESS, default="Unknown")
    preferred_contact_time = clean_text(merged.get("preferredContactTime"), "Preferred contact time", max_length=100)
    outcome = enum_value(merged.get("outcome", ""), "Lead outcome", LEAD_OUTCOMES, default="")
    lost_reason = enum_value(merged.get("lostReason", ""), "Lost reason", LEAD_LOST_REASONS, default="")
    if status != "Closed Lost":
        lost_reason = ""
    preferred_channel = enum_value(merged.get("preferredChannel", ""), "Preferred channel", PREFERRED_CHANNELS, default="")
    preferred_language = enum_value(merged.get("preferredLanguage", ""), "Preferred language", PREFERRED_LANGUAGES, default="")
    dnc_raw = merged.get("doNotContact", False)
    if isinstance(dnc_raw, bool):
        do_not_contact = 1 if dnc_raw else 0
    elif isinstance(dnc_raw, int) and dnc_raw in (0, 1):
        do_not_contact = dnc_raw
    elif isinstance(dnc_raw, str) and dnc_raw.strip().lower() in {"true", "1", "yes"}:
        do_not_contact = 1
    elif isinstance(dnc_raw, str) and dnc_raw.strip().lower() in {"false", "0", "no", ""}:
        do_not_contact = 0
    else:
        raise ApiError("doNotContact must be true or false.")
    next_action = clean_text(merged.get("nextAction"), "Next action", max_length=500)
    campaign_id = clean_text(merged.get("campaignId"), "Campaign", max_length=100) or None
    if conn is not None and campaign_id:
        if conn.execute("SELECT 1 FROM campaigns WHERE id=?", (campaign_id,)).fetchone() is None:
            raise ApiError("Campaign not found.")
    priority = enum_value(merged.get("priority", "Normal"), "Priority", LEAD_PRIORITIES, default="Normal")
    return {
        "name": name, "email": email, "phone": phone, "source": source, "property_type": property_type,
        "property_title": property_title, "location": location, "budget_min": budget_min, "budget_max": budget_max,
        "purpose": purpose, "timeline": timeline, "status": status, "notes": notes, "agent_id": agent_id,
        "required_size": required_size, "required_bedrooms": required_bedrooms,
        "financing_readiness": financing_readiness, "preferred_contact_time": preferred_contact_time,
        "outcome": outcome, "lost_reason": lost_reason,
        "preferred_channel": preferred_channel, "preferred_language": preferred_language,
        "do_not_contact": do_not_contact, "next_action": next_action, "campaign_id": campaign_id, "priority": priority,
    }


def save_prediction(conn: sqlite3.Connection, lead_id: str, *, now: datetime | None = None) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
    lead = serialize_lead(row)
    prediction = predict(
        features_from_lead(lead, now=now),
        hot_threshold=current_app.config["HOT_SCORE_THRESHOLD"],
        warm_threshold=current_app.config["WARM_SCORE_THRESHOLD"],
    )
    conn.execute(
        "UPDATE leads SET temperature=?,score=?,probability=?,factors_json=?,model_version=? WHERE id=?",
        (prediction["temperature"], prediction["score"], prediction["probability"], json.dumps(prediction["factors"], ensure_ascii=False), prediction["modelVersion"], lead_id),
    )
    return conn.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()


def normalize_phone_digits(value: str) -> str:
    return re.sub(r"\D", "", value or "")


def find_duplicate_lead(
    conn: sqlite3.Connection, values: dict[str, Any], *, exclude_id: str | None = None
) -> sqlite3.Row | None:
    """Find an existing lead sharing this email or the last 10 phone digits."""
    clauses: list[str] = []
    args: list[Any] = []
    if values.get("email"):
        clauses.append("email=? COLLATE NOCASE")
        args.append(values["email"])
    digits = normalize_phone_digits(values.get("phone", ""))
    suffix = digits[-10:] if len(digits) >= 7 else ""
    if suffix:
        normalized_phone = (
            "replace(replace(replace(replace(replace(phone,' ',''),'-',''),'+',''),'(',''),')','')"
        )
        clauses.append(f"{normalized_phone} LIKE '%' || ?")
        args.append(suffix)
    if not clauses:
        return None
    sql = f"SELECT id,name,created_at FROM leads WHERE ({' OR '.join(clauses)})"
    if exclude_id:
        sql += " AND id<>?"
        args.append(exclude_id)
    sql += " ORDER BY created_at DESC,id DESC LIMIT 1"
    return conn.execute(sql, args).fetchone()


def insert_lead_record(conn: sqlite3.Connection, values: dict[str, Any], assigned: str) -> sqlite3.Row:
    now = iso_datetime()
    lead_id = make_id("lead")
    conn.execute(
        """INSERT INTO leads
           (id,name,email,phone,source,property_type,property_title,location,budget_min,budget_max,purpose,timeline,status,
            temperature,score,probability,factors_json,model_version,agent_id,notes,created_at,updated_at,last_contact_at,followups_done,
            required_size,required_bedrooms,financing_readiness,preferred_contact_time,outcome,lost_reason,
            preferred_channel,preferred_language,do_not_contact,next_action,campaign_id,priority,stage_entered_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (lead_id, values["name"], values["email"], values["phone"], values["source"], values["property_type"], values["property_title"],
         values["location"], values["budget_min"], values["budget_max"], values["purpose"], values["timeline"], values["status"],
         "Cold", 0, 0.0, "[]", MODEL_VERSION, assigned, values["notes"], now, now, None, 0,
         values["required_size"], values["required_bedrooms"], values["financing_readiness"],
         values["preferred_contact_time"], values["outcome"], values["lost_reason"],
         values.get("preferred_channel", ""), values.get("preferred_language", ""), values.get("do_not_contact", 0),
         values.get("next_action", ""), values.get("campaign_id"), values.get("priority", "Normal"), now),
    )
    saved = save_prediction(conn, lead_id)
    agent = conn.execute("SELECT name FROM users WHERE id=?", (assigned,)).fetchone()
    record_activity(
        conn, lead_id, assigned, "lead_created",
        f"{agent['name'] if agent else 'Someone'} added lead {values['name']}", at=now,
    )
    return saved


def create_app(config: dict[str, Any] | None = None) -> Flask:
    app = Flask(__name__)
    app.logger.setLevel(logging.INFO)
    app.config.from_mapping(
        DATABASE=os.environ.get("ESTATEIQ_DATABASE", str(DEFAULT_DB_PATH)),
        SYNTHETIC_CSV=os.environ.get("ESTATEIQ_SYNTHETIC_CSV", str(DEFAULT_SYNTHETIC_CSV)),
        PASSWORD_ITERATIONS=int(os.environ.get("ESTATEIQ_PASSWORD_ITERATIONS", "260000")),
        TOKEN_TTL_SECONDS=int(os.environ.get("ESTATEIQ_TOKEN_TTL_SECONDS", str(7 * 24 * 60 * 60))),
        NON_REMEMBERED_TOKEN_TTL_SECONDS=int(os.environ.get("ESTATEIQ_NON_REMEMBERED_TOKEN_TTL_SECONDS", str(12 * 60 * 60))),
        AUTH_RATE_LIMIT_WINDOW_SECONDS=int(os.environ.get("ESTATEIQ_AUTH_RATE_LIMIT_WINDOW_SECONDS", "900")),
        LOGIN_RATE_LIMIT_ATTEMPTS=int(os.environ.get("ESTATEIQ_LOGIN_RATE_LIMIT_ATTEMPTS", "5")),
        REGISTER_RATE_LIMIT_ATTEMPTS=int(os.environ.get("ESTATEIQ_REGISTER_RATE_LIMIT_ATTEMPTS", "5")),
        INQUIRY_RATE_LIMIT_ATTEMPTS=int(os.environ.get("ESTATEIQ_INQUIRY_RATE_LIMIT_ATTEMPTS", "10")),
        FORGOT_RATE_LIMIT_ATTEMPTS=int(os.environ.get("ESTATEIQ_FORGOT_RATE_LIMIT_ATTEMPTS", "10")),
        RESET_RATE_LIMIT_ATTEMPTS=int(os.environ.get("ESTATEIQ_RESET_RATE_LIMIT_ATTEMPTS", "10")),
        AUTH_RATE_LIMIT_HASH_SECRET=os.environ.get("ESTATEIQ_AUTH_RATE_LIMIT_HASH_SECRET", "estateiq-auth-rate-limit-v1"),
        TRUSTED_PROXY_COUNT=max(0, int(os.environ.get("ESTATEIQ_TRUSTED_PROXY_COUNT", "0"))),
        HOT_SCORE_THRESHOLD=70,
        WARM_SCORE_THRESHOLD=40,
        DEMO_RESET_ENABLED=os.environ.get("ESTATEIQ_DEMO_RESET", "0").lower() in {"1", "true", "yes"},
        MAX_CONTENT_LENGTH=1_000_000,
    )
    if config:
        app.config.update(config)
    app.teardown_appcontext(close_db)

    @app.errorhandler(ModelUnavailableError)
    def handle_model_unavailable(error: ModelUnavailableError):
        return jsonify({"message": str(error), "code": "model_unavailable"}), 503

    @app.errorhandler(ApiError)
    def handle_api_error(error: ApiError):
        response = jsonify({"message": error.message})
        response.status_code = error.status
        for name, value in error.headers.items():
            response.headers[name] = value
        return response

    @app.errorhandler(HTTPException)
    def handle_http_error(error: HTTPException):
        return jsonify({"message": error.description or "Request failed."}), error.code or 500

    @app.errorhandler(sqlite3.IntegrityError)
    def handle_integrity_error(error: sqlite3.IntegrityError):
        current_app.logger.info("Rejected conflicting database write: %s", error)
        return jsonify({"message": "The request conflicts with an existing record or violates a data rule."}), 409

    @app.errorhandler(Exception)
    def handle_unexpected_error(error: Exception):
        current_app.logger.exception("Unhandled EstateIQ API error")
        if app.testing:
            raise error
        return jsonify({"message": "An unexpected server error occurred."}), 500

    @app.get("/api/health")
    def health():
        conn = get_db()
        conn.execute("SELECT 1").fetchone()
        return jsonify({"status": "ok", "service": "estateiq-api", "database": "sqlite", "model": MODEL_VERSION})

    @app.post("/api/auth/login")
    def login():
        enforce_auth_rate_limit("login", check_only=True)
        data = parse_json_object()
        email = clean_text(data.get("email"), "Email", required=True, max_length=254).lower()
        password = str(data.get("password") or "")
        remember_me = data.get("rememberMe", True)
        if not isinstance(remember_me, bool):
            raise ApiError("rememberMe must be true or false.")
        if len(password) > 1024:
            enforce_auth_rate_limit("login")
            raise ApiError("Email or password is incorrect.", 401)
        conn = get_db()
        user_row = conn.execute("SELECT * FROM users WHERE email=? COLLATE NOCASE", (email,)).fetchone()
        if user_row is None or not user_row["active"] or not verify_password(password, user_row["password_hash"]):
            enforce_auth_rate_limit("login")
            raise ApiError("Email or password is incorrect.", 401)
        token = secrets.token_urlsafe(36)
        now = utc_now()
        expires = now + timedelta(seconds=session_ttl_seconds(remember_me))
        expires_at = iso_datetime(expires)
        conn.execute("DELETE FROM sessions WHERE expires_at<=?", (iso_datetime(now),))
        conn.execute(
            "INSERT INTO sessions (token_hash,user_id,created_at,expires_at) VALUES (?,?,?,?)",
            (hashlib.sha256(token.encode("utf-8")).hexdigest(), user_row["id"], iso_datetime(now), expires_at),
        )
        conn.commit()
        clear_auth_rate_limit("login")
        current_app.logger.info("Login issued session for user_id=%s", user_row["id"])
        resp = jsonify({"user": serialize_user(user_row), "token": token, "expiresAt": expires_at})
        resp.set_cookie(
            SESSION_COOKIE_NAME,
            token,
            httponly=True,
            samesite="Lax",
            max_age=session_ttl_seconds(remember_me),
            path="/",
        )
        return resp

    @app.post("/api/auth/register")
    def register():
        enforce_auth_rate_limit("register")
        data = parse_json_object()
        name = clean_text(data.get("name"), "Name", required=True, max_length=100)
        if len(name) < 2:
            raise ApiError("Name must contain at least 2 characters.")
        email = clean_text(data.get("email"), "Email", required=True, max_length=254).lower()
        if not EMAIL_PATTERN.fullmatch(email):
            raise ApiError("Enter a valid email address.")
        password = str(data.get("password") or "")
        if len(password) < 8 or len(password) > 1024:
            raise ApiError("Password must be at least 8 characters and no more than 1024 characters.")
        phone = clean_text(data.get("phone"), "Phone number", max_length=40)
        conn = get_db()
        user_id = make_id("user")
        created_at = iso_datetime()
        try:
            conn.execute(
                """INSERT INTO users (id,name,email,password_hash,role,phone,title,active,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (user_id, name, email, hash_password(password), "agent", phone, "Sales Agent", 1, created_at),
            )
            token = secrets.token_urlsafe(36)
            expires_at = iso_datetime(utc_now() + timedelta(seconds=session_ttl_seconds(True)))
            conn.execute(
                "INSERT INTO sessions (token_hash,user_id,created_at,expires_at) VALUES (?,?,?,?)",
                (hashlib.sha256(token.encode("utf-8")).hexdigest(), user_id, created_at, expires_at),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("An account with this email already exists.", 409) from None
        user_row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        resp = jsonify({"user": serialize_user(user_row), "token": token, "expiresAt": expires_at})
        resp.set_cookie(
            SESSION_COOKIE_NAME,
            token,
            httponly=True,
            samesite="Lax",
            max_age=session_ttl_seconds(True),
            path="/",
        )
        return resp, 201

    @app.get("/api/auth/me")
    @require_auth
    def current_session_user():
        return jsonify(serialize_user(current_user()))

    @app.post("/api/auth/logout")
    @require_auth
    def logout():
        header = request.headers.get("Authorization", "")
        scheme, _, bearer_token = header.partition(" ")
        tokens = set()
        if scheme.lower() == "bearer" and bearer_token.strip():
            tokens.add(bearer_token.strip())
        x_token = (request.headers.get("X-EstateIQ-Token") or "").strip()
        if x_token:
            tokens.add(x_token)
        cookie_token = (request.cookies.get(SESSION_COOKIE_NAME) or "").strip()
        if cookie_token:
            tokens.add(cookie_token)
        for token in tokens:
            get_db().execute(
                "DELETE FROM sessions WHERE token_hash=?",
                (hashlib.sha256(token.encode("utf-8")).hexdigest(),),
            )
        get_db().commit()
        resp = jsonify({"success": True})
        resp.delete_cookie(SESSION_COOKIE_NAME, path="/")
        return resp

    @app.post("/api/auth/forgot")
    def forgot_password():
        """Issue a reset token; expose it only when local demo delivery is enabled."""
        enforce_auth_rate_limit("forgot")
        data = parse_json_object()
        email = clean_text(data.get("email"), "Email", required=True, max_length=254).lower()
        conn = get_db()
        user_row = conn.execute("SELECT * FROM users WHERE email=? COLLATE NOCASE", (email,)).fetchone()
        dev_code = None
        if user_row is not None and user_row["active"]:
            token = secrets.token_urlsafe(24)
            now = utc_now()
            conn.execute(
                "DELETE FROM password_resets WHERE user_id=? OR expires_at<=?",
                (user_row["id"], iso_datetime(now)),
            )
            conn.execute(
                "INSERT INTO password_resets (id,user_id,token_hash,created_at,expires_at) VALUES (?,?,?,?,?)",
                (
                    make_id("reset"),
                    user_row["id"],
                    hashlib.sha256(token.encode("utf-8")).hexdigest(),
                    iso_datetime(now),
                    iso_datetime(now + timedelta(minutes=30)),
                ),
            )
            conn.commit()
            if current_app.config.get("DEMO_RESET_ENABLED", False):
                dev_code = token
        response = {
            "ok": True,
            "message": "If that email exists in this workspace, a reset code has been issued.",
        }
        if current_app.config.get("DEMO_RESET_ENABLED", False):
            response["devCode"] = dev_code
        return jsonify(response)

    @app.post("/api/auth/reset")
    def reset_password():
        enforce_auth_rate_limit("reset")
        data = parse_json_object()
        email = clean_text(data.get("email"), "Email", required=True, max_length=254).lower()
        code = str(data.get("code") or "").strip()
        password = str(data.get("newPassword") or "")
        if not code:
            raise ApiError("Enter the reset code.")
        if len(password) < 8 or len(password) > 1024:
            raise ApiError("Password must be at least 8 characters and no more than 1024 characters.")
        conn = get_db()
        user_row = conn.execute("SELECT * FROM users WHERE email=? COLLATE NOCASE", (email,)).fetchone()
        token_hash = hashlib.sha256(code.encode("utf-8")).hexdigest()
        row = None
        if user_row is not None:
            row = conn.execute(
                "SELECT * FROM password_resets WHERE user_id=? AND token_hash=? AND expires_at>?",
                (user_row["id"], token_hash, iso_datetime()),
            ).fetchone()
        if row is None:
            raise ApiError("That reset code is invalid or has expired.", 400)
        conn.execute("UPDATE users SET password_hash=? WHERE id=?", (hash_password(password), user_row["id"]))
        conn.execute("DELETE FROM password_resets WHERE user_id=?", (user_row["id"],))
        conn.execute("DELETE FROM sessions WHERE user_id=?", (user_row["id"],))
        conn.commit()
        current_app.logger.info("Password reset completed email=%s", email)
        return jsonify({"ok": True, "message": "Password updated. Sign in with your new password."})

    @app.get("/api/backup")
    @require_auth
    def backup_database():
        require_admin()
        from flask import send_file

        db_path = current_app.config["DATABASE"]
        if not os.path.exists(db_path):
            raise ApiError("Database file not found.", 404)
        stamp = utc_now().strftime("%Y%m%d-%H%M%S")
        return send_file(db_path, as_attachment=True, download_name=f"estateiq-backup-{stamp}.sqlite3")

    @app.get("/api/users")
    @require_auth
    def users():
        conn = get_db()
        select_sql = "SELECT * FROM users WHERE active=1 ORDER BY CASE role WHEN 'admin' THEN 0 ELSE 1 END,name COLLATE NOCASE"
        return list_response(
            conn,
            select_sql,
            "SELECT COUNT(*) FROM users WHERE active=1",
            [],
            serialize_user,
            parse_pagination(default_page_size=50),
        )

    @app.get("/api/bootstrap")
    @require_auth
    def bootstrap():
        """One shell request for current user, unread badge and follow-up badges."""
        user = current_user()
        conn = get_db()
        sync_due_notifications(conn, user["id"], user["role"] == "admin")
        unread = conn.execute(
            "SELECT COUNT(*) FROM notifications WHERE user_id=? AND read_at IS NULL",
            (user["id"],),
        ).fetchone()[0]
        today = local_today().isoformat()
        scope = ""
        scope_args: list[Any] = []
        if user["role"] != "admin":
            scope = " AND f.agent_id=? AND EXISTS (SELECT 1 FROM leads owned WHERE owned.id=f.lead_id AND owned.agent_id=?)"
            scope_args = [user["id"], user["id"]]
        counts = conn.execute(
            f"""SELECT
                  COALESCE(SUM(CASE WHEN f.status='Pending' AND date(f.due_at,'+5 hours') < ? THEN 1 ELSE 0 END),0) AS overdue,
                  COALESCE(SUM(CASE WHEN f.status='Pending' AND date(f.due_at,'+5 hours') = ? THEN 1 ELSE 0 END),0) AS today
                FROM followups f WHERE 1=1{scope}""",
            [today, today, *scope_args],
        ).fetchone()
        task_scope = scope.replace("f.agent_id", "t.agent_id").replace("f.lead_id", "t.lead_id")
        task_counts = conn.execute(
            f"""SELECT
                  COALESCE(SUM(CASE WHEN t.status IN ('Pending','InProgress') AND date(t.due_at,'+5 hours') < ? THEN 1 ELSE 0 END),0) AS overdue,
                  COALESCE(SUM(CASE WHEN t.status IN ('Pending','InProgress') AND date(t.due_at,'+5 hours') = ? THEN 1 ELSE 0 END),0) AS today,
                  COALESCE(SUM(CASE WHEN t.status IN ('Pending','InProgress') THEN 1 ELSE 0 END),0) AS open
                FROM tasks t WHERE 1=1{task_scope}""",
            [today, today, *scope_args],
        ).fetchone()
        stages = [serialize_pipeline_stage(row) for row in conn.execute(
            "SELECT * FROM pipeline_stages WHERE is_active=1 ORDER BY position"
        ).fetchall()]
        tags = [serialize_tag(row) for row in conn.execute("SELECT * FROM tags ORDER BY name COLLATE NOCASE").fetchall()]
        campaigns = [serialize_campaign(row) for row in conn.execute(
            "SELECT * FROM campaigns WHERE status='Active' ORDER BY created_at DESC"
        ).fetchall()]
        sla_row = conn.execute("SELECT * FROM sla_policies WHERE is_active=1 ORDER BY created_at LIMIT 1").fetchone()
        return jsonify({
            "user": serialize_user(user),
            "unreadCount": int(unread),
            "followupCounts": {"today": int(counts["today"]), "overdue": int(counts["overdue"])},
            "taskCounts": {"today": int(task_counts["today"]), "overdue": int(task_counts["overdue"]), "open": int(task_counts["open"])},
            "crm": {
                "stages": stages,
                "stageNames": [stage["name"] for stage in stages],
                "tags": tags,
                "campaigns": campaigns,
                "sla": serialize_sla_policy(sla_row) if sla_row else None,
                "options": {
                    "preferredChannels": sorted(PREFERRED_CHANNELS - {""}),
                    "preferredLanguages": sorted(PREFERRED_LANGUAGES - {""}),
                    "priorities": sorted(LEAD_PRIORITIES),
                    "taskTypes": sorted(TASK_TYPES),
                    "taskStatuses": sorted(TASK_STATUSES),
                    "communicationChannels": sorted(COMMUNICATION_CHANNELS),
                    "communicationDirections": sorted(COMMUNICATION_DIRECTIONS),
                    "communicationStatuses": sorted(COMMUNICATION_STATUSES),
                    "consentChannels": sorted(CONSENT_CHANNELS),
                    "consentStatuses": sorted(CONSENT_STATUSES),
                },
            },
        })

    @app.get("/api/leads")
    @require_auth
    def leads():
        conn = get_db()
        clauses: list[str] = []
        args: list[Any] = []
        user = current_user()
        if user["role"] != "admin":
            clauses.append("agent_id=?")
            args.append(user["id"])
        elif request.args.get("agentId"):
            clauses.append("agent_id=?")
            args.append(request.args["agentId"])
        filter_map = {"temperature": "temperature", "status": "status", "source": "source", "propertyType": "property_type", "purpose": "purpose"}
        for query_name, column in filter_map.items():
            val = request.args.get(query_name, "").strip()
            if val:
                clauses.append(f"{column}=?")
                args.append(val)
        # Phase 1 filters: campaign, priority, do-not-contact, tag.
        campaign_id = request.args.get("campaignId", "").strip()
        if campaign_id:
            clauses.append("campaign_id=?")
            args.append(campaign_id)
        priority = request.args.get("priority", "").strip()
        if priority:
            clauses.append("priority=?")
            args.append(enum_value(priority, "Priority", LEAD_PRIORITIES))
        dnc = request.args.get("doNotContact", "").strip().lower()
        if dnc in {"1", "true", "yes"}:
            clauses.append("do_not_contact=1")
        elif dnc in {"0", "false", "no"}:
            clauses.append("do_not_contact=0")
        elif dnc:
            raise ApiError("doNotContact must be true or false.")
        tag_id = request.args.get("tagId", "").strip()
        if tag_id:
            clauses.append("EXISTS (SELECT 1 FROM lead_tags ft WHERE ft.lead_id=leads.id AND ft.tag_id=?)")
            args.append(tag_id)
        search = request.args.get("q", request.args.get("search", "")).strip()
        if search:
            pattern = f"%{search}%"
            clauses.append("(name LIKE ? OR email LIKE ? OR phone LIKE ? OR location LIKE ? OR property_title LIKE ? OR source LIKE ?)")
            args.extend([pattern] * 6)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        sort_key = request.args.get("sort", "newest").strip()
        sort_sql = {
            "newest": "created_at DESC,id",
            "score": "score DESC,created_at DESC,id",
            "score-asc": "score ASC,created_at DESC,id",
            "budget": "budget_max DESC,created_at DESC,id",
        }.get(sort_key)
        if sort_sql is None:
            raise ApiError("sort must be newest, score, score-asc or budget.")
        select_sql = f"SELECT * FROM leads{where} ORDER BY {sort_sql}"
        scope_clauses = []
        scope_args: list[Any] = []
        if user["role"] != "admin":
            scope_clauses.append("agent_id=?")
            scope_args.append(user["id"])
        scope_where = " WHERE " + " AND ".join(scope_clauses) if scope_clauses else ""
        temperature_rows = conn.execute(
            f"SELECT temperature,COUNT(*) AS count FROM leads{scope_where} GROUP BY temperature",
            scope_args,
        ).fetchall()
        temperature_counts = {"All": sum(int(row["count"]) for row in temperature_rows)}
        temperature_counts.update({row["temperature"]: int(row["count"]) for row in temperature_rows})
        return list_response(
            conn,
            select_sql,
            f"SELECT COUNT(*) FROM leads{where}",
            args,
            serialize_lead,
            parse_pagination(default_page_size=25),
            extra={"temperatureCounts": temperature_counts},
        )

    @app.post("/api/leads")
    @require_auth
    def create_lead():
        data = parse_json_object()
        user = current_user()
        conn = get_db()
        values = build_lead_values(data, conn=conn)
        if not data.get("allowDuplicate"):
            duplicate = find_duplicate_lead(conn, values)
            if duplicate:
                raise ApiError(
                    f"A lead with this phone or email already exists: {duplicate['name']} "
                    f"(added {duplicate['created_at'][:10]}). Open that lead instead, or confirm to create a duplicate.",
                    409,
                )
        if user["role"] == "admin":
            assigned = values["agent_id"]
            if not assigned:
                row = conn.execute("SELECT id FROM users WHERE role='agent' AND active=1 ORDER BY name LIMIT 1").fetchone()
                if row is None:
                    raise ApiError("Create an active sales agent before adding a lead.", 400)
                assigned = row["id"]
            active_agent(conn, assigned)
        else:
            assigned = user["id"]
        try:
            saved = insert_lead_record(conn, values, assigned)
            conn.commit()
        except ModelUnavailableError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The lead could not be saved because it conflicts with existing data.", 409) from None
        return jsonify(serialize_lead(saved)), 201

    @app.post("/api/leads/import")
    @require_auth
    def import_leads():
        data = parse_json_object()
        rows = data.get("rows")
        if not isinstance(rows, list) or not rows:
            raise ApiError("Provide a rows array to import.", 400)
        if len(rows) > 500:
            raise ApiError("Import up to 500 rows at a time.", 400)
        user = current_user()
        conn = get_db()
        created: list[str] = []
        skipped: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        for index, raw in enumerate(rows):
            if not isinstance(raw, dict):
                skipped.append({"index": index, "reason": "Row is not an object."})
                continue
            try:
                values = build_lead_values(raw, conn=conn)
            except ApiError as err:
                skipped.append({"index": index, "reason": str(err)})
                continue
            batch_key = f"{values['email']}|{normalize_phone_digits(values['phone'])[-10:]}"
            duplicate = find_duplicate_lead(conn, values)
            if duplicate or batch_key in seen_keys:
                skipped.append({"index": index, "name": values["name"], "reason": "Duplicate phone or email."})
                continue
            if user["role"] == "admin":
                assigned = values["agent_id"]
                if not assigned:
                    row = conn.execute("SELECT id FROM users WHERE role='agent' AND active=1 ORDER BY name LIMIT 1").fetchone()
                    assigned = row["id"] if row else None
                if not assigned:
                    skipped.append({"index": index, "reason": "No active sales agent is available."})
                    continue
                try:
                    active_agent(conn, assigned)
                except ApiError as err:
                    skipped.append({"index": index, "reason": str(err)})
                    continue
            else:
                assigned = user["id"]
            try:
                saved = insert_lead_record(conn, values, assigned)
            except ModelUnavailableError:
                conn.rollback()
                raise
            except sqlite3.IntegrityError:
                skipped.append({"index": index, "reason": "Conflicts with existing data."})
                continue
            created.append(saved["id"])
            seen_keys.add(batch_key)
        conn.commit()
        return jsonify(
            {
                "created": created,
                "skipped": skipped,
                "imported": len(created),
                "skippedCount": len(skipped),
            }
        ), 201

    @app.get("/api/leads/<lead_id>")
    @require_auth
    def get_lead(lead_id: str):
        return jsonify(serialize_lead(get_visible_lead(get_db(), lead_id)))

    @app.patch("/api/leads/<lead_id>")
    @require_auth
    def update_lead(lead_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            # Read and authorize only after taking the write lock so a stale owner
            # cannot overwrite a concurrent admin transfer.
            existing = get_visible_lead(conn, lead_id)
            data = parse_json_object()
            values = build_lead_values(data, existing=existing, conn=conn)
            if not data.get("allowDuplicate"):
                duplicate = find_duplicate_lead(conn, values, exclude_id=lead_id)
                if duplicate:
                    raise ApiError(
                        f"A lead with this phone or email already exists: {duplicate['name']} "
                        f"(added {duplicate['created_at'][:10]}). Open that lead instead, or confirm to create a duplicate.",
                        409,
                    )
            user = current_user()
            if user["role"] == "admin":
                assigned = values["agent_id"] or existing["agent_id"]
                active_agent(conn, assigned)
            else:
                if "agentId" in data and data.get("agentId") not in (None, "", user["id"]):
                    raise ApiError("Agents cannot reassign lead ownership.", 403)
                assigned = user["id"]
            now = iso_datetime()
            owner_changed = assigned != existing["agent_id"]
            existing_deal = conn.execute("SELECT * FROM deals WHERE lead_id=?", (lead_id,)).fetchone()
            status_changed = values["status"] != existing["status"]
            conn.execute(
                """UPDATE leads SET name=?,email=?,phone=?,source=?,property_type=?,property_title=?,location=?,budget_min=?,budget_max=?,
                   purpose=?,timeline=?,status=?,agent_id=?,notes=?,updated_at=?,
                   required_size=?,required_bedrooms=?,financing_readiness=?,preferred_contact_time=?,outcome=?,lost_reason=?,
                   preferred_channel=?,preferred_language=?,do_not_contact=?,next_action=?,campaign_id=?,priority=?,
                   stage_entered_at=CASE WHEN status<>? THEN ? ELSE stage_entered_at END WHERE id=?""",
                (values["name"], values["email"], values["phone"], values["source"], values["property_type"], values["property_title"],
                 values["location"], values["budget_min"], values["budget_max"], values["purpose"], values["timeline"], values["status"], assigned, values["notes"], now,
                 values["required_size"], values["required_bedrooms"], values["financing_readiness"], values["preferred_contact_time"],
                 values["outcome"], values["lost_reason"],
                 values["preferred_channel"], values["preferred_language"], values["do_not_contact"], values["next_action"],
                 values["campaign_id"], values["priority"],
                 existing["status"], now, lead_id),
            )
            if existing_deal and status_changed:
                from .property_routes import DEAL_STAGES, apply_deal_stage

                if values["status"] not in DEAL_STAGES:
                    raise ApiError("Leads with a Deal can only move to Negotiation, Booking, Closed Won, or Closed Lost.", 409)
                conn.execute(
                    "UPDATE deals SET stage=?,updated_at=? WHERE id=?",
                    (values["status"], now, existing_deal["id"]),
                )
                apply_deal_stage(conn, existing_deal, values["status"], now=now)
                create_notification(
                    conn, existing_deal["agent_id"], lead_id, "deal", "Deal updated",
                    f"Stage changed to {values['status']}", notification_id=f"deal_updated_{existing_deal['id']}_{values['status']}",
                )
            if owner_changed:
                # Child records inherit the lead owner so a transfer revokes the previous agent's access.
                conn.execute("UPDATE followups SET agent_id=? WHERE lead_id=?", (assigned, lead_id))
                conn.execute("UPDATE tasks SET agent_id=? WHERE lead_id=?", (assigned, lead_id))
                conn.execute("UPDATE installment_plans SET agent_id=? WHERE lead_id=?", (assigned, lead_id))
                conn.execute("UPDATE deals SET agent_id=? WHERE lead_id=?", (assigned, lead_id))
                record_activity(conn, lead_id, user["id"], "lead_reassigned", f"Lead ownership transferred from {existing['agent_id']} to {assigned}", at=now)
            if status_changed:
                if existing_deal:
                    record_activity(conn, lead_id, user["id"], "deal_updated", f"Deal stage updated to {values['status']}", at=now)
                else:
                    record_activity(conn, lead_id, user["id"], "stage_changed", f"{values['name']} moved from {existing['status']} to {values['status']}", at=now)
            elif not owner_changed:
                record_activity(conn, lead_id, user["id"], "lead_updated", f"Lead details updated for {values['name']}", at=now)
            saved = save_prediction(conn, lead_id)
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except ModelUnavailableError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The lead update conflicts with existing data.", 409) from None
        return jsonify(serialize_lead(saved))

    @app.delete("/api/leads/<lead_id>")
    @require_auth
    def delete_lead(lead_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            get_visible_lead(conn, lead_id)
            if conn.execute("SELECT 1 FROM installment_plans WHERE lead_id=?", (lead_id,)).fetchone():
                raise ApiError("A lead with an installment plan or payment history cannot be deleted; its financial records must be preserved.", 409)
            deal = conn.execute("SELECT * FROM deals WHERE lead_id=?", (lead_id,)).fetchone()
            if deal is not None:
                property_row = conn.execute("SELECT status FROM properties WHERE id=?", (deal["property_id"],)).fetchone()
                if deal["stage"] == "Closed Won" or (property_row is not None and property_row["status"] == "Sold"):
                    raise ApiError("A lead with a completed sale cannot be deleted; its sales history must be preserved.", 409)
                # Remove a Deal-only Booking atomically; release reserved inventory when no other deal owns it.
                conn.execute("DELETE FROM deals WHERE id=?", (deal["id"],))
                other_active = conn.execute(
                    """SELECT 1 FROM deals WHERE property_id=? AND id<>?
                       AND stage IN ('Negotiation','Booking','Closed Won')""",
                    (deal["property_id"], deal["id"]),
                ).fetchone()
                if not other_active:
                    conn.execute(
                        """UPDATE properties SET status='Available',updated_at=?
                           WHERE id=? AND status='Reserved'""",
                        (iso_datetime(), deal["property_id"]),
                    )
            conn.execute("DELETE FROM leads WHERE id=?", (lead_id,))
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("A lead with an installment plan or payment history cannot be deleted; its financial records must be preserved.", 409) from None
        return jsonify({"success": True})

    @app.post("/api/leads/<lead_id>/quick-log")
    @require_auth
    def quick_log_lead(lead_id: str):
        """One-tap contact log: records a completed follow-up and touches the lead."""
        data = parse_json_object()
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            lead = get_visible_lead(conn, lead_id)
            channel = enum_value(data.get("channel", "Call"), "Channel", FOLLOWUP_TYPES)
            result = enum_value(
                data.get("result"),
                "Result",
                {"Interested", "Not Interested", "No Answer", "Left Message", "Callback Scheduled", "Message Sent"},
            )
            note = clean_text(data.get("notes"), "Notes", max_length=2000)
            now = iso_datetime()
            followup_id = make_id("fu")
            summary = note or f"{channel} · {result}"
            conn.execute(
                """INSERT INTO followups (id,lead_id,agent_id,type,due_at,status,completed_at,outcome,notes,created_at)
                   VALUES (?,?,?,?,?, 'Completed', ?,?,?,?)""",
                (followup_id, lead_id, lead["agent_id"], channel, now, now, result, summary, now),
            )
            outcome = lead["outcome"]
            if result == "Interested":
                outcome = "Interested"
            elif result == "Not Interested":
                outcome = "Not Interested"
            conn.execute(
                "UPDATE leads SET last_contact_at=?,updated_at=?,followups_done=followups_done+1,outcome=?,last_outbound_at=? WHERE id=?",
                (now, now, outcome, now, lead_id),
            )
            save_prediction(conn, lead_id)
            record_activity(
                conn, lead_id, current_user()["id"], "followup_completed",
                f"{channel} logged · {result} — {lead['name']}", at=now,
            )
            saved = conn.execute("SELECT * FROM followups WHERE id=?", (followup_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except ModelUnavailableError:
            conn.rollback()
            raise
        return jsonify(serialize_followup(saved)), 201

    @app.post("/api/ml/predict")
    @require_auth
    def predict_lead():
        features = parse_json_object()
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

    @app.get("/api/followups")
    @require_auth
    def get_followups():
        conn = get_db()
        clauses: list[str] = []
        args: list[Any] = []
        user = current_user()
        if user["role"] != "admin":
            clauses.append("f.agent_id=?")
            args.append(user["id"])
            clauses.append("EXISTS (SELECT 1 FROM leads owned WHERE owned.id=f.lead_id AND owned.agent_id=?)")
            args.append(user["id"])
        elif request.args.get("agentId"):
            clauses.append("f.agent_id=?")
            args.append(request.args["agentId"])
        lead_id = request.args.get("leadId", "").strip()
        if lead_id:
            clauses.append("f.lead_id=?")
            args.append(lead_id)
        status = request.args.get("status", "").strip()
        today = local_today().isoformat()
        if status == "Completed":
            clauses.append("f.status='Completed'")
        elif status == "Overdue":
            clauses.extend(["f.status='Pending'", "date(f.due_at,'+5 hours')<?"])
            args.append(today)
        elif status == "Pending":
            clauses.append("f.status='Pending'")
        elif status:
            raise ApiError("status must be Pending, Overdue or Completed.")
        bucket = request.args.get("bucket", "").strip().lower()
        if bucket == "overdue":
            clauses.extend(["f.status='Pending'", "date(f.due_at,'+5 hours')<?"])
            args.append(today)
        elif bucket == "today":
            clauses.extend(["f.status='Pending'", "date(f.due_at,'+5 hours')=?"])
            args.append(today)
        elif bucket == "upcoming":
            clauses.extend(["f.status='Pending'", "date(f.due_at,'+5 hours')>?"])
            args.append(today)
        elif bucket == "completed":
            clauses.append("f.status='Completed'")
        elif bucket and bucket not in {"all"}:
            raise ApiError("bucket must be overdue, today, upcoming, completed or all.")
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        select_sql = f"SELECT f.* FROM followups f{where} ORDER BY CASE f.status WHEN 'Completed' THEN 1 ELSE 0 END,f.due_at,f.id"
        return list_response(
            conn,
            select_sql,
            f"SELECT COUNT(*) FROM followups f{where}",
            args,
            serialize_followup,
            parse_pagination(default_page_size=50),
        )

    @app.post("/api/followups")
    @require_auth
    def create_followup():
        data = parse_json_object()
        lead_id = clean_text(data.get("leadId"), "Lead", required=True, max_length=100)
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            # Re-check current ownership under the write lock before creating a child record.
            lead = get_visible_lead(conn, lead_id)
            touch_type = enum_value(data.get("type", "Call"), "Touchpoint type", FOLLOWUP_TYPES)
            due_at = parse_timestamp(data.get("dueAt"), "Due date")
            note = clean_text(data.get("notes"), "Notes", max_length=2000)
            if current_user()["role"] == "admin":
                agent_id = clean_text(data.get("agentId") or lead["agent_id"], "Assigned agent", max_length=100)
                active_agent(conn, agent_id)
                if agent_id != lead["agent_id"]:
                    raise ApiError("Follow-ups must be assigned to the lead's current owner.", 409)
            else:
                agent_id = current_user()["id"]
            followup_id = make_id("fu")
            now = iso_datetime()
            conn.execute(
                """INSERT INTO followups (id,lead_id,agent_id,type,due_at,status,completed_at,outcome,notes,created_at)
                   VALUES (?,?,?,?,?,'Pending',NULL,'',?,?)""",
                (followup_id, lead_id, agent_id, touch_type, due_at, note, now),
            )
            record_activity(conn, lead_id, agent_id, "followup_scheduled", f"Scheduled a {touch_type} follow-up with {lead['name']}", at=now)
            row = conn.execute("SELECT * FROM followups WHERE id=?", (followup_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The follow-up could not be saved because it conflicts with existing data.", 409) from None
        return jsonify(serialize_followup(row)), 201

    @app.patch("/api/followups/<followup_id>")
    @require_auth
    def update_followup(followup_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM followups WHERE id=?", (followup_id,)).fetchone()
            if row is None or (current_user()["role"] != "admin" and row["agent_id"] != current_user()["id"]):
                raise ApiError("Follow-up not found.", 404)
            get_visible_lead(conn, row["lead_id"])
            if row["status"] == "Completed":
                raise ApiError("A completed follow-up cannot be rescheduled.", 409)
            data = parse_json_object()
            requested_lead_id = clean_text(
                data.get("leadId", row["lead_id"]), "Lead", required=True, max_length=100
            )
            destination_lead = get_visible_lead(conn, requested_lead_id)
            touch_type = enum_value(data.get("type", row["type"]), "Touchpoint type", FOLLOWUP_TYPES)
            due_at = parse_timestamp(data["dueAt"], "Due date") if "dueAt" in data else row["due_at"]
            notes = clean_text(data.get("notes", row["notes"]), "Notes", max_length=2000)
            now = iso_datetime()
            conn.execute(
                "UPDATE followups SET lead_id=?,agent_id=?,type=?,due_at=?,notes=? WHERE id=?",
                (requested_lead_id, destination_lead["agent_id"], touch_type, due_at, notes, followup_id),
            )
            lead = conn.execute("SELECT name FROM leads WHERE id=?", (requested_lead_id,)).fetchone()
            record_activity(
                conn,
                requested_lead_id,
                current_user()["id"],
                "followup_scheduled",
                f"Updated the {touch_type} follow-up reminder for {lead['name'] if lead else 'lead'}",
                at=now,
            )
            saved = conn.execute("SELECT * FROM followups WHERE id=?", (followup_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The follow-up update conflicts with existing data.", 409) from None
        return jsonify(serialize_followup(saved))

    @app.patch("/api/followups/<followup_id>/complete")
    @require_auth
    def complete_followup(followup_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM followups WHERE id=?", (followup_id,)).fetchone()
            if row is None or (current_user()["role"] != "admin" and row["agent_id"] != current_user()["id"]):
                raise ApiError("Follow-up not found.", 404)
            get_visible_lead(conn, row["lead_id"])
            if row["status"] == "Completed":
                conn.commit()
                return jsonify(serialize_followup(row))
            data = parse_json_object()
            outcome = clean_text(data.get("outcome") or "Completed", "Outcome", required=True, max_length=500)
            notes = clean_text(data.get("notes", row["notes"]), "Notes", max_length=2000)
            customer_response = enum_value(data.get("customerResponse", ""), "Customer response", FOLLOWUP_RESPONSES, default="")
            now = iso_datetime()
            conn.execute(
                "UPDATE followups SET status='Completed',completed_at=?,outcome=?,notes=?,customer_response=? WHERE id=?",
                (now, outcome, notes, customer_response, followup_id),
            )
            if customer_response:
                lead_outcome = FOLLOWUP_RESPONSE_TO_LEAD_OUTCOME[customer_response]
                conn.execute(
                    "UPDATE leads SET last_contact_at=?,updated_at=?,followups_done=followups_done+1,outcome=? WHERE id=?",
                    (now, now, lead_outcome, row["lead_id"]),
                )
            else:
                conn.execute("UPDATE leads SET last_contact_at=?,updated_at=?,followups_done=followups_done+1 WHERE id=?", (now, now, row["lead_id"]))
            saved_lead = save_prediction(conn, row["lead_id"])
            record_activity(conn, row["lead_id"], current_user()["id"], "followup_completed", f"Completed a {row['type']} follow-up with {saved_lead['name']}: {outcome}", at=now)
            saved = conn.execute("SELECT * FROM followups WHERE id=?", (followup_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except ModelUnavailableError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The follow-up could not be completed because it conflicts with existing data.", 409) from None
        return jsonify(serialize_followup(saved))

    @app.get("/api/activities")
    @require_auth
    def get_activities():
        conn = get_db()
        clauses: list[str] = []
        args: list[Any] = []
        user = current_user()
        if user["role"] != "admin":
            clauses.append("(lead_id IN (SELECT id FROM leads WHERE agent_id=?) OR (lead_id IS NULL AND agent_id=?))")
            args.extend([user["id"], user["id"]])
        elif request.args.get("agentId"):
            clauses.append("agent_id=?")
            args.append(request.args["agentId"])
        lead_id = request.args.get("leadId", "").strip()
        if lead_id:
            clauses.append("lead_id=?")
            args.append(lead_id)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        select_sql = f"SELECT * FROM activities{where} ORDER BY at DESC,id"
        if "page" in request.args or "pageSize" in request.args:
            default_page_size = 100
            if "pageSize" not in request.args:
                default_page_size = parse_integer(request.args.get("limit", 100), "limit", minimum=1, maximum=1000, default=100)
            pagination = parse_pagination(default_page_size=default_page_size)
            return list_response(
                conn,
                select_sql,
                f"SELECT COUNT(*) FROM activities{where}",
                args,
                serialize_activity,
                pagination,
            )
        limit = parse_integer(request.args.get("limit", 100), "limit", minimum=1, maximum=1000, default=100)
        rows = conn.execute(f"{select_sql} LIMIT ?", [*args, limit]).fetchall()
        return jsonify([serialize_activity(row) for row in rows])

    # ------------------------------------------------------------------
    # Phase 1 — pipeline settings (admin-configurable stages)
    # ------------------------------------------------------------------

    @app.get("/api/pipeline/stages")
    @require_auth
    def get_pipeline_stages():
        conn = get_db()
        include_inactive = request.args.get("includeInactive", "").lower() in {"1", "true", "yes"}
        sql = "SELECT * FROM pipeline_stages"
        if not include_inactive:
            sql += " WHERE is_active=1"
        sql += " ORDER BY position,name"
        return jsonify([serialize_pipeline_stage(row) for row in conn.execute(sql).fetchall()])

    def _stage_payload(data: dict[str, Any], *, existing: sqlite3.Row | None = None) -> dict[str, Any]:
        name = clean_text(data.get("name") if "name" in data else (existing["name"] if existing else None), "Stage name", required=True, max_length=60)
        position_raw = data.get("position") if "position" in data else (existing["position"] if existing else None)
        position = parse_integer(position_raw, "Position", minimum=1, maximum=200, default=1)
        color = clean_text(data.get("color") if "color" in data else (existing["color"] if existing else ""), "Color", max_length=20)
        if color and not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ApiError("Color must be a hex value like #4d8de8.")
        is_won = 1 if bool(data.get("isWon", existing["is_won"] if existing else 0)) else 0
        is_lost = 1 if bool(data.get("isLost", existing["is_lost"] if existing else 0)) else 0
        if is_won and is_lost:
            raise ApiError("A stage cannot be both Won and Lost.")
        is_active = 1 if bool(data.get("isActive", existing["is_active"] if existing else 1)) else 0
        return {"name": name, "position": position, "color": color, "is_won": is_won, "is_lost": is_lost, "is_active": is_active}

    @app.post("/api/pipeline/stages")
    @require_auth
    def create_pipeline_stage():
        require_admin()
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            values = _stage_payload(parse_json_object())
            now = iso_datetime()
            stage_id = make_id("stage")
            # Insert-into-list semantics keep positions unique: clamp to the end,
            # then shift every stage at/after the target position one slot up.
            total = conn.execute("SELECT COUNT(*) FROM pipeline_stages").fetchone()[0]
            position = min(values["position"], total + 1)
            conn.execute(
                "UPDATE pipeline_stages SET position=position+1, updated_at=? WHERE position>=?",
                (now, position),
            )
            conn.execute(
                """INSERT INTO pipeline_stages (id,name,position,color,is_won,is_lost,is_active,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (stage_id, values["name"], position, values["color"], values["is_won"], values["is_lost"], values["is_active"], now, now),
            )
            row = conn.execute("SELECT * FROM pipeline_stages WHERE id=?", (stage_id,)).fetchone()
            record_activity(conn, None, current_user()["id"], "pipeline_updated", f"Pipeline stage created: {values['name']}", at=now)
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("A stage with that name already exists.", 409) from None
        return jsonify(serialize_pipeline_stage(row)), 201

    @app.patch("/api/pipeline/stages/<stage_id>")
    @require_auth
    def update_pipeline_stage(stage_id: str):
        require_admin()
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute("SELECT * FROM pipeline_stages WHERE id=?", (stage_id,)).fetchone()
            if existing is None:
                raise ApiError("Stage not found.", 404)
            values = _stage_payload(parse_json_object(), existing=existing)
            if not values["is_active"] and existing["is_active"]:
                active_count = conn.execute(
                    "SELECT COUNT(*) FROM pipeline_stages WHERE is_active=1"
                ).fetchone()[0]
                if active_count <= 1:
                    raise ApiError("The pipeline must keep at least one active stage.", 409)
            if not values["is_active"]:
                in_use = conn.execute("SELECT COUNT(*) FROM leads WHERE status=?", (existing["name"],)).fetchone()[0]
                if in_use:
                    raise ApiError(f"Cannot deactivate '{existing['name']}': {in_use} lead(s) are in this stage.", 409)
            now = iso_datetime()
            old_name = existing["name"]
            # Moving a stage repositions its neighbours so positions stay unique:
            # everything strictly between the old and new slot shifts one step.
            total = conn.execute("SELECT COUNT(*) FROM pipeline_stages").fetchone()[0]
            new_position = min(values["position"], total)
            old_position = existing["position"]
            if new_position != old_position:
                if new_position < old_position:
                    conn.execute(
                        "UPDATE pipeline_stages SET position=position+1, updated_at=? WHERE id<>? AND position>=? AND position<?",
                        (now, stage_id, new_position, old_position),
                    )
                else:
                    conn.execute(
                        "UPDATE pipeline_stages SET position=position-1, updated_at=? WHERE id<>? AND position>? AND position<=?",
                        (now, stage_id, old_position, new_position),
                    )
            conn.execute(
                """UPDATE pipeline_stages SET name=?,position=?,color=?,is_won=?,is_lost=?,is_active=?,updated_at=? WHERE id=?""",
                (values["name"], new_position, values["color"], values["is_won"], values["is_lost"], values["is_active"], now, stage_id),
            )
            if values["name"] != old_name:
                # Keep existing leads on the renamed stage.
                conn.execute("UPDATE leads SET status=?,updated_at=? WHERE status=?", (values["name"], now, old_name))
            record_activity(conn, None, current_user()["id"], "pipeline_updated", f"Pipeline stage updated: {values['name']}", at=now)
            row = conn.execute("SELECT * FROM pipeline_stages WHERE id=?", (stage_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("A stage with that name already exists.", 409) from None
        return jsonify(serialize_pipeline_stage(row))

    @app.delete("/api/pipeline/stages/<stage_id>")
    @require_auth
    def delete_pipeline_stage(stage_id: str):
        require_admin()
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute("SELECT * FROM pipeline_stages WHERE id=?", (stage_id,)).fetchone()
            if existing is None:
                raise ApiError("Stage not found.", 404)
            if conn.execute("SELECT COUNT(*) FROM pipeline_stages").fetchone()[0] <= 1:
                raise ApiError("The pipeline must keep at least one stage.", 409)
            if existing["is_active"] and conn.execute(
                "SELECT COUNT(*) FROM pipeline_stages WHERE is_active=1"
            ).fetchone()[0] <= 1:
                raise ApiError("The pipeline must keep at least one active stage.", 409)
            in_use = conn.execute("SELECT COUNT(*) FROM leads WHERE status=?", (existing["name"],)).fetchone()[0]
            if in_use:
                raise ApiError(f"Cannot delete '{existing['name']}': {in_use} lead(s) are in this stage. Deactivate it instead.", 409)
            conn.execute("DELETE FROM pipeline_stages WHERE id=?", (stage_id,))
            record_activity(conn, None, current_user()["id"], "pipeline_updated", f"Pipeline stage deleted: {existing['name']}")
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        return jsonify({"deleted": True})

    @app.post("/api/pipeline/stages/reorder")
    @require_auth
    def reorder_pipeline_stages():
        require_admin()
        data = parse_json_object()
        order = data.get("order")
        if not isinstance(order, list) or not order:
            raise ApiError("Provide an order array of stage ids.")
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            now = iso_datetime()
            known = {row["id"] for row in conn.execute("SELECT id FROM pipeline_stages").fetchall()}
            given = [str(item) for item in order]
            if set(given) != known or len(given) != len(known):
                raise ApiError("order must contain every stage id exactly once.")
            for position, stage_id in enumerate(given, start=1):
                conn.execute("UPDATE pipeline_stages SET position=?,updated_at=? WHERE id=?", (position, now, stage_id))
            record_activity(conn, None, current_user()["id"], "pipeline_updated", "Pipeline stages reordered")
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        rows = conn.execute("SELECT * FROM pipeline_stages ORDER BY position,name").fetchall()
        return jsonify([serialize_pipeline_stage(row) for row in rows])

    # ------------------------------------------------------------------
    # Phase 1 — general tasks (separate from legacy follow-ups)
    # ------------------------------------------------------------------

    @app.get("/api/tasks")
    @require_auth
    def get_tasks():
        conn = get_db()
        clauses: list[str] = []
        args: list[Any] = []
        user = current_user()
        if user["role"] != "admin":
            clauses.append("t.agent_id=?")
            args.append(user["id"])
            clauses.append("EXISTS (SELECT 1 FROM leads owned WHERE owned.id=t.lead_id AND owned.agent_id=?)")
            args.append(user["id"])
        elif request.args.get("agentId"):
            clauses.append("t.agent_id=?")
            args.append(request.args["agentId"])
        lead_id = request.args.get("leadId", "").strip()
        if lead_id:
            clauses.append("t.lead_id=?")
            args.append(lead_id)
        status = request.args.get("status", "").strip()
        today = local_today().isoformat()
        if status in TASK_STATUSES:
            clauses.append("t.status=?")
            args.append(status)
        elif status == "Overdue":
            clauses.extend(["t.status IN ('Pending','InProgress')", "date(t.due_at,'+5 hours')<?"])
            args.append(today)
        elif status:
            raise ApiError("status must be Pending, InProgress, Completed, Cancelled or Overdue.")
        priority = request.args.get("priority", "").strip()
        if priority:
            clauses.append("t.priority=?")
            args.append(enum_value(priority, "Priority", TASK_PRIORITIES))
        task_type = request.args.get("type", "").strip()
        if task_type:
            clauses.append("t.type=?")
            args.append(enum_value(task_type, "Type", TASK_TYPES))
        search = request.args.get("q", "").strip()
        if search:
            clauses.append("(t.title LIKE ? OR t.notes LIKE ?)")
            args.extend([f"%{search}%", f"%{search}%"])
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        select_sql = f"SELECT t.* FROM tasks t{where} ORDER BY CASE t.status WHEN 'Completed' THEN 1 WHEN 'Cancelled' THEN 2 ELSE 0 END,t.due_at,t.id"
        return list_response(
            conn,
            select_sql,
            f"SELECT COUNT(*) FROM tasks t{where}",
            args,
            serialize_task,
            parse_pagination(default_page_size=50),
        )

    def _task_values(data: dict[str, Any], *, existing: sqlite3.Row | None = None) -> dict[str, Any]:
        merged: dict[str, Any] = dict(existing) if existing else {}
        merged.update(data)
        title = clean_text(merged.get("title"), "Title", required=True, max_length=200)
        task_type = enum_value(merged.get("type", "General"), "Task type", TASK_TYPES, default="General")
        priority = enum_value(merged.get("priority", "Normal"), "Priority", TASK_PRIORITIES, default="Normal")
        status = enum_value(merged.get("status", "Pending"), "Status", TASK_STATUSES, default="Pending")
        # Existing rows carry snake_case due_at; payloads use camelCase dueAt.
        # tasks.due_at is NOT NULL, so a due date is required on create; a partial
        # PATCH (no dueAt key) falls back to the stored row value. Explicit null or
        # an unparseable value is rejected by parse_timestamp.
        raw_due = merged.get("dueAt") if "dueAt" in merged else merged.get("due_at")
        due_at = parse_timestamp(raw_due, "Due date")
        notes = clean_text(merged.get("notes"), "Notes", max_length=2000)
        return {"title": title, "type": task_type, "priority": priority, "status": status, "due_at": due_at, "notes": notes}

    @app.post("/api/tasks")
    @require_auth
    def create_task():
        data = parse_json_object()
        lead_id = clean_text(data.get("leadId"), "Lead", required=True, max_length=100)
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            lead = get_visible_lead(conn, lead_id)
            values = _task_values(data)
            now = iso_datetime()
            task_id = make_id("task")
            completed_at = now if values["status"] == "Completed" else None
            conn.execute(
                """INSERT INTO tasks (id,lead_id,agent_id,title,type,priority,status,due_at,completed_at,notes,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (task_id, lead_id, lead["agent_id"], values["title"], values["type"], values["priority"], values["status"], values["due_at"], completed_at, values["notes"], now, now),
            )
            record_activity(conn, lead_id, current_user()["id"], "task_created", f"Task created: {values['title']}", at=now)
            if completed_at is not None:
                record_activity(conn, lead_id, current_user()["id"], "task_completed", f"Task completed: {values['title']}", at=now)
            row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The task could not be saved because it conflicts with existing data.", 409) from None
        return jsonify(serialize_task(row)), 201

    @app.patch("/api/tasks/<task_id>")
    @require_auth
    def update_task(task_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT t.*,l.agent_id AS lead_agent_id FROM tasks t JOIN leads l ON l.id=t.lead_id WHERE t.id=?",
                (task_id,),
            ).fetchone()
            user = current_user()
            if row is None or (user["role"] != "admin" and (row["agent_id"] != user["id"] or row["lead_agent_id"] != user["id"])):
                raise ApiError("Task not found.", 404)
            data = parse_json_object()
            values = _task_values(data, existing=row)
            now = iso_datetime()
            completed_at = row["completed_at"]
            if values["status"] == "Completed" and not completed_at:
                completed_at = now
            elif values["status"] != "Completed":
                completed_at = None
            conn.execute(
                """UPDATE tasks SET title=?,type=?,priority=?,status=?,due_at=?,completed_at=?,notes=?,updated_at=? WHERE id=?""",
                (values["title"], values["type"], values["priority"], values["status"], values["due_at"], completed_at, values["notes"], now, task_id),
            )
            if values["status"] == "Completed" and row["status"] != "Completed":
                record_activity(conn, row["lead_id"], user["id"], "task_completed", f"Task completed: {values['title']}", at=now)
            elif values["status"] != row["status"]:
                record_activity(conn, row["lead_id"], user["id"], "task_updated", f"Task {values['status']}: {values['title']}", at=now)
            saved = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        return jsonify(serialize_task(saved))

    @app.patch("/api/tasks/<task_id>/complete")
    @require_auth
    def complete_task(task_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT t.*,l.agent_id AS lead_agent_id FROM tasks t JOIN leads l ON l.id=t.lead_id WHERE t.id=?",
                (task_id,),
            ).fetchone()
            user = current_user()
            if row is None or (user["role"] != "admin" and (row["agent_id"] != user["id"] or row["lead_agent_id"] != user["id"])):
                raise ApiError("Task not found.", 404)
            now = iso_datetime()
            conn.execute("UPDATE tasks SET status='Completed',completed_at=?,updated_at=? WHERE id=?", (now, now, task_id))
            record_activity(conn, row["lead_id"], user["id"], "task_completed", f"Task completed: {row['title']}", at=now)
            saved = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        return jsonify(serialize_task(saved))

    @app.delete("/api/tasks/<task_id>")
    @require_auth
    def delete_task(task_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT t.*,l.agent_id AS lead_agent_id FROM tasks t JOIN leads l ON l.id=t.lead_id WHERE t.id=?",
                (task_id,),
            ).fetchone()
            user = current_user()
            if row is None or (user["role"] != "admin" and (row["agent_id"] != user["id"] or row["lead_agent_id"] != user["id"])):
                raise ApiError("Task not found.", 404)
            conn.execute("DELETE FROM tasks WHERE id=?", (task_id,))
            record_activity(conn, row["lead_id"], user["id"], "task_deleted", f"Task deleted: {row['title']}")
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        return jsonify({"deleted": True})

    # ------------------------------------------------------------------
    # Phase 1 — communications (manual logging + drafts, no sending)
    # ------------------------------------------------------------------

    @app.get("/api/leads/<lead_id>/communications")
    @require_auth
    def get_lead_communications(lead_id: str):
        conn = get_db()
        get_visible_lead(conn, lead_id)
        rows = conn.execute(
            "SELECT * FROM communications WHERE lead_id=? ORDER BY occurred_at DESC,id",
            (lead_id,),
        ).fetchall()
        return jsonify([serialize_communication(row) for row in rows])

    def _communication_values(data: dict[str, Any]) -> dict[str, Any]:
        channel = enum_value(data.get("channel"), "Channel", COMMUNICATION_CHANNELS)
        direction = enum_value(data.get("direction", "Outbound"), "Direction", COMMUNICATION_DIRECTIONS, default="Outbound")
        status = enum_value(data.get("status", "Logged"), "Status", COMMUNICATION_STATUSES, default="Logged")
        subject = clean_text(data.get("subject"), "Subject", max_length=200)
        body = clean_text(data.get("body"), "Message", max_length=4000)
        outcome = clean_text(data.get("outcome"), "Outcome", max_length=200)
        occurred_at = parse_timestamp(data.get("occurredAt"), "Occurred at") if data.get("occurredAt") else iso_datetime()
        if status == "Draft" and direction != "Outbound":
            raise ApiError("Only outbound communications can be drafts.")
        if status in {"Sent", "Delivered", "Read"} and direction != "Outbound":
            raise ApiError("Only outbound communications can be marked Sent, Delivered or Read.")
        if status == "Received" and direction != "Inbound":
            raise ApiError("Only inbound communications can be marked Received.")
        return {
            "channel": channel, "direction": direction, "status": status, "subject": subject,
            "body": body, "outcome": outcome, "occurred_at": occurred_at,
        }

    @app.post("/api/leads/<lead_id>/communications")
    @require_auth
    def create_communication(lead_id: str):
        data = parse_json_object()
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            lead = get_visible_lead(conn, lead_id)
            values = _communication_values(data)
            now = iso_datetime()
            # WP4 business rule: DNC blocks outbound contact records and drafts entirely.
            if lead["do_not_contact"] and values["direction"] == "Outbound" and values["channel"] in {"Call", "WhatsApp", "SMS", "Email"}:
                raise ApiError("This lead is set to Do Not Contact. Outbound messages and drafts are blocked.", 403)
            # WP4 business rule: consent must not be revoked for this channel before recording an outbound send.
            if values["direction"] == "Outbound" and values["channel"] in CONSENT_CHANNELS and values["status"] in {"Sent", "Delivered", "Read"}:
                consent = conn.execute(
                    """SELECT status FROM contact_consents WHERE lead_id=? AND channel=? ORDER BY recorded_at DESC,rowid DESC LIMIT 1""",
                    (lead_id, values["channel"]),
                ).fetchone()
                if consent is None or consent["status"] not in {"Granted"}:
                    raise ApiError(
                        f"Recorded consent for {values['channel']} is required before marking messages as sent.", 403
                    )
            comm_id = make_id("comm")
            conn.execute(
                """INSERT INTO communications (id,lead_id,agent_id,channel,direction,status,subject,body,outcome,occurred_at,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (comm_id, lead_id, current_user()["id"], values["channel"], values["direction"], values["status"],
                 values["subject"], values["body"], values["outcome"], values["occurred_at"], now, now),
            )
            # Rebuild the lead's contact clocks from history: drafts and
            # Failed records never qualify, and a recompute (not a blind max)
            # keeps the SLA first-response clock honest.
            sync_lead_contact_clocks(conn, lead_id)
            label = values["subject"] or f"{values['channel']} {values['direction'].lower()}"
            record_activity(
                conn, lead_id, current_user()["id"], "communication_logged",
                f"{values['direction']} {values['channel']} ({values['status']}): {label}", at=values["occurred_at"],
            )
            row = conn.execute("SELECT * FROM communications WHERE id=?", (comm_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The communication could not be saved because it conflicts with existing data.", 409) from None
        return jsonify(serialize_communication(row)), 201

    @app.patch("/api/communications/<comm_id>")
    @require_auth
    def update_communication(comm_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT c.*,l.agent_id AS lead_agent_id,l.do_not_contact AS lead_dnc FROM communications c JOIN leads l ON l.id=c.lead_id WHERE c.id=?",
                (comm_id,),
            ).fetchone()
            user = current_user()
            if row is None or (user["role"] != "admin" and row["lead_agent_id"] != user["id"]):
                raise ApiError("Communication not found.", 404)
            data = parse_json_object()
            values = _communication_values({**serialize_communication(row), **{k: v for k, v in data.items() if k != "id"}})
            if row["lead_dnc"] and values["direction"] == "Outbound" and values["channel"] in {"Call", "WhatsApp", "SMS", "Email"}:
                raise ApiError("This lead is set to Do Not Contact. Outbound messages and drafts are blocked.", 403)
            if values["direction"] == "Outbound" and values["channel"] in CONSENT_CHANNELS and values["status"] in {"Sent", "Delivered", "Read"}:
                consent = conn.execute(
                    """SELECT status FROM contact_consents WHERE lead_id=? AND channel=? ORDER BY recorded_at DESC,rowid DESC LIMIT 1""",
                    (row["lead_id"], values["channel"]),
                ).fetchone()
                if consent is None or consent["status"] not in {"Granted"}:
                    raise ApiError(
                        f"Recorded consent for {values['channel']} is required before marking messages as sent.", 403
                    )
            now = iso_datetime()
            conn.execute(
                """UPDATE communications SET channel=?,direction=?,status=?,subject=?,body=?,outcome=?,occurred_at=?,updated_at=? WHERE id=?""",
                (values["channel"], values["direction"], values["status"], values["subject"], values["body"],
                 values["outcome"], values["occurred_at"], now, comm_id),
            )
            saved = conn.execute("SELECT * FROM communications WHERE id=?", (comm_id,)).fetchone()
            sync_lead_contact_clocks(conn, row["lead_id"])
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        return jsonify(serialize_communication(saved))

    @app.delete("/api/communications/<comm_id>")
    @require_auth
    def delete_communication(comm_id: str):
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT c.*,l.agent_id AS lead_agent_id FROM communications c JOIN leads l ON l.id=c.lead_id WHERE c.id=?",
                (comm_id,),
            ).fetchone()
            user = current_user()
            if row is None or (user["role"] != "admin" and row["lead_agent_id"] != user["id"]):
                raise ApiError("Communication not found.", 404)
            conn.execute("DELETE FROM communications WHERE id=?", (comm_id,))
            record_activity(conn, row["lead_id"], user["id"], "communication_deleted", f"{row['channel']} record deleted")
            sync_lead_contact_clocks(conn, row["lead_id"])
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        return jsonify({"deleted": True})

    # ------------------------------------------------------------------
    # Phase 1 — consent / do-not-contact
    # ------------------------------------------------------------------

    @app.get("/api/leads/<lead_id>/consents")
    @require_auth
    def get_lead_consents(lead_id: str):
        conn = get_db()
        get_visible_lead(conn, lead_id)
        rows = conn.execute(
            "SELECT * FROM contact_consents WHERE lead_id=? ORDER BY recorded_at DESC,rowid DESC",
            (lead_id,),
        ).fetchall()
        return jsonify([serialize_consent(row) for row in rows])

    @app.post("/api/leads/<lead_id>/consents")
    @require_auth
    def record_consent(lead_id: str):
        data = parse_json_object()
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            lead = get_visible_lead(conn, lead_id)
            channel = enum_value(data.get("channel"), "Channel", CONSENT_CHANNELS)
            status = enum_value(data.get("status"), "Consent status", CONSENT_STATUSES)
            source = clean_text(data.get("source", "Manual"), "Source", max_length=100, default="Manual")
            notes = clean_text(data.get("notes"), "Notes", max_length=1000)
            now = iso_datetime()
            consent_id = make_id("consent")
            conn.execute(
                """INSERT INTO contact_consents (id,lead_id,channel,status,source,recorded_by,recorded_at,notes)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (consent_id, lead_id, channel, status, source, current_user()["id"], now, notes),
            )
            # Opt-out or refusal flips the lead-level DNC flag; a fresh grant clears it.
            if status in {"OptedOut", "Denied"} and not lead["do_not_contact"]:
                conn.execute("UPDATE leads SET do_not_contact=1,updated_at=? WHERE id=?", (now, lead_id))
                record_activity(conn, lead_id, current_user()["id"], "consent_changed", f"{channel} consent: {status} — do-not-contact enabled", at=now)
            elif status == "Granted" and lead["do_not_contact"]:
                conn.execute("UPDATE leads SET do_not_contact=0,updated_at=? WHERE id=?", (now, lead_id))
                record_activity(conn, lead_id, current_user()["id"], "consent_changed", f"{channel} consent: {status} — do-not-contact cleared", at=now)
            else:
                record_activity(conn, lead_id, current_user()["id"], "consent_changed", f"{channel} consent recorded: {status}", at=now)
            row = conn.execute("SELECT * FROM contact_consents WHERE id=?", (consent_id,)).fetchone()
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The consent record could not be saved.", 409) from None
        return jsonify(serialize_consent(row)), 201

    # ------------------------------------------------------------------
    # Phase 1 — tags
    # ------------------------------------------------------------------

    @app.get("/api/tags")
    @require_auth
    def get_tags():
        rows = get_db().execute("SELECT * FROM tags ORDER BY name COLLATE NOCASE").fetchall()
        return jsonify([serialize_tag(row) for row in rows])

    @app.post("/api/tags")
    @require_auth
    def create_tag():
        data = parse_json_object()
        name = clean_text(data.get("name"), "Tag name", required=True, max_length=40)
        color = clean_text(data.get("color"), "Color", max_length=20)
        if color and not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ApiError("Color must be a hex value like #4d8de8.")
        conn = get_db()
        try:
            tag_id = make_id("tag")
            conn.execute(
                "INSERT INTO tags (id,name,color,created_by,created_at) VALUES (?,?,?,?,?)",
                (tag_id, name, color, current_user()["id"], iso_datetime()),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError(f"Tag '{name}' already exists.", 409) from None
        row = conn.execute("SELECT * FROM tags WHERE id=?", (tag_id,)).fetchone()
        return jsonify(serialize_tag(row)), 201

    @app.delete("/api/tags/<tag_id>")
    @require_auth
    def delete_tag(tag_id: str):
        require_admin()
        conn = get_db()
        row = conn.execute("SELECT * FROM tags WHERE id=?", (tag_id,)).fetchone()
        if row is None:
            raise ApiError("Tag not found.", 404)
        conn.execute("DELETE FROM tags WHERE id=?", (tag_id,))
        conn.commit()
        return jsonify({"deleted": True})

    @app.post("/api/leads/<lead_id>/tags")
    @require_auth
    def attach_lead_tag(lead_id: str):
        data = parse_json_object()
        tag_id = clean_text(data.get("tagId"), "Tag", required=True, max_length=100)
        conn = get_db()
        get_visible_lead(conn, lead_id)
        if conn.execute("SELECT 1 FROM tags WHERE id=?", (tag_id,)).fetchone() is None:
            raise ApiError("Tag not found.", 404)
        try:
            conn.execute(
                "INSERT OR IGNORE INTO lead_tags (lead_id,tag_id,created_at) VALUES (?,?,?)",
                (lead_id, tag_id, iso_datetime()),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("Tag could not be attached.", 409) from None
        rows = conn.execute(
            """SELECT t.* FROM tags t JOIN lead_tags lt ON lt.tag_id=t.id WHERE lt.lead_id=? ORDER BY t.name COLLATE NOCASE""",
            (lead_id,),
        ).fetchall()
        return jsonify([serialize_tag(row) for row in rows])

    @app.get("/api/leads/<lead_id>/tags")
    @require_auth
    def get_lead_tags(lead_id: str):
        conn = get_db()
        get_visible_lead(conn, lead_id)
        rows = conn.execute(
            """SELECT t.* FROM tags t JOIN lead_tags lt ON lt.tag_id=t.id WHERE lt.lead_id=? ORDER BY t.name COLLATE NOCASE""",
            (lead_id,),
        ).fetchall()
        return jsonify([serialize_tag(row) for row in rows])

    @app.delete("/api/leads/<lead_id>/tags/<tag_id>")
    @require_auth
    def detach_lead_tag(lead_id: str, tag_id: str):
        conn = get_db()
        get_visible_lead(conn, lead_id)
        conn.execute("DELETE FROM lead_tags WHERE lead_id=? AND tag_id=?", (lead_id, tag_id))
        conn.commit()
        rows = conn.execute(
            """SELECT t.* FROM tags t JOIN lead_tags lt ON lt.tag_id=t.id WHERE lt.lead_id=? ORDER BY t.name COLLATE NOCASE""",
            (lead_id,),
        ).fetchall()
        return jsonify([serialize_tag(row) for row in rows])

    # ------------------------------------------------------------------
    # Phase 1 — campaigns
    # ------------------------------------------------------------------

    @app.get("/api/campaigns")
    @require_auth
    def get_campaigns():
        conn = get_db()
        status = request.args.get("status", "").strip()
        sql = "SELECT * FROM campaigns"
        args: list[Any] = []
        if status:
            sql += " WHERE status=?"
            args.append(enum_value(status, "Status", CAMPAIGN_STATUSES))
        sql += " ORDER BY created_at DESC"
        rows = conn.execute(sql, args).fetchall()
        result = []
        for row in rows:
            item = serialize_campaign(row)
            item["leadCount"] = conn.execute("SELECT COUNT(*) FROM leads WHERE campaign_id=?", (row["id"],)).fetchone()[0]
            result.append(item)
        return jsonify(result)

    @app.post("/api/campaigns")
    @require_auth
    def create_campaign():
        require_admin()
        data = parse_json_object()
        name = clean_text(data.get("name"), "Campaign name", required=True, max_length=120)
        source = enum_value(data.get("source", ""), "Source", SOURCES, default="") if data.get("source") else ""
        status = enum_value(data.get("status", "Active"), "Status", CAMPAIGN_STATUSES, default="Active")
        notes = clean_text(data.get("notes"), "Notes", max_length=2000)
        conn = get_db()
        now = iso_datetime()
        campaign_id = make_id("camp")
        conn.execute(
            """INSERT INTO campaigns (id,name,source,status,notes,created_by,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)""",
            (campaign_id, name, source, status, notes, current_user()["id"], now, now),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
        return jsonify(serialize_campaign(row)), 201

    @app.patch("/api/campaigns/<campaign_id>")
    @require_auth
    def update_campaign(campaign_id: str):
        require_admin()
        data = parse_json_object()
        conn = get_db()
        existing = conn.execute("SELECT * FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
        if existing is None:
            raise ApiError("Campaign not found.", 404)
        merged = {**serialize_campaign(existing), **data}
        name = clean_text(merged.get("name"), "Campaign name", required=True, max_length=120)
        status = enum_value(merged.get("status"), "Status", CAMPAIGN_STATUSES)
        notes = clean_text(merged.get("notes"), "Notes", max_length=2000)
        conn.execute(
            "UPDATE campaigns SET name=?,status=?,notes=?,updated_at=? WHERE id=?",
            (name, status, notes, iso_datetime(), campaign_id),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
        return jsonify(serialize_campaign(row))

    # ------------------------------------------------------------------
    # Phase 1 — automation rules & runs (stored, never executed yet)
    # ------------------------------------------------------------------

    @app.get("/api/automation/rules")
    @require_auth
    def get_automation_rules():
        require_admin()
        rows = get_db().execute("SELECT * FROM automation_rules ORDER BY created_at DESC").fetchall()
        payload = [serialize_automation_rule(row) for row in rows]
        for item in payload:
            item["executionEnabled"] = False  # Phase 1 stores rules but never executes them
        return jsonify(payload)

    @app.post("/api/automation/rules")
    @require_auth
    def create_automation_rule():
        require_admin()
        data = parse_json_object()
        name = clean_text(data.get("name"), "Rule name", required=True, max_length=160)
        trigger_type = clean_text(data.get("triggerType"), "Trigger", required=True, max_length=60)
        condition = data.get("condition") if isinstance(data.get("condition"), dict) else {}
        action = data.get("action") if isinstance(data.get("action"), dict) else {}
        if not action:
            raise ApiError("An action object is required.")
        # Phase 1 stores rules but never executes them.
        is_active = 1 if data.get("isActive") else 0
        conn = get_db()
        now = iso_datetime()
        rule_id = make_id("rule")
        conn.execute(
            """INSERT INTO automation_rules (id,name,trigger_type,condition_json,action_json,is_active,created_by,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (rule_id, name, trigger_type, json.dumps(condition, ensure_ascii=False), json.dumps(action, ensure_ascii=False),
             is_active, current_user()["id"], now, now),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM automation_rules WHERE id=?", (rule_id,)).fetchone()
        payload = serialize_automation_rule(row)
        payload["executionEnabled"] = False
        return jsonify(payload), 201

    @app.patch("/api/automation/rules/<rule_id>")
    @require_auth
    def update_automation_rule(rule_id: str):
        require_admin()
        data = parse_json_object()
        conn = get_db()
        existing = conn.execute("SELECT * FROM automation_rules WHERE id=?", (rule_id,)).fetchone()
        if existing is None:
            raise ApiError("Rule not found.", 404)
        merged = {**serialize_automation_rule(existing), **data}
        name = clean_text(merged.get("name"), "Rule name", required=True, max_length=160)
        trigger_type = clean_text(merged.get("triggerType"), "Trigger", required=True, max_length=60)
        condition = merged.get("condition") if isinstance(merged.get("condition"), dict) else {}
        action = merged.get("action") if isinstance(merged.get("action"), dict) else {}
        if not action:
            raise ApiError("An action object is required.")
        is_active = 1 if merged.get("isActive") else 0
        conn.execute(
            """UPDATE automation_rules SET name=?,trigger_type=?,condition_json=?,action_json=?,is_active=?,updated_at=? WHERE id=?""",
            (name, trigger_type, json.dumps(condition, ensure_ascii=False), json.dumps(action, ensure_ascii=False),
             is_active, iso_datetime(), rule_id),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM automation_rules WHERE id=?", (rule_id,)).fetchone()
        payload = serialize_automation_rule(row)
        payload["executionEnabled"] = False
        return jsonify(payload)

    @app.get("/api/automation/runs")
    @require_auth
    def get_automation_runs():
        require_admin()
        conn = get_db()
        clauses: list[str] = []
        args: list[Any] = []
        lead_id = request.args.get("leadId", "").strip()
        if lead_id:
            clauses.append("lead_id=?")
            args.append(lead_id)
        rule_id = request.args.get("ruleId", "").strip()
        if rule_id:
            clauses.append("rule_id=?")
            args.append(rule_id)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = conn.execute(f"SELECT * FROM automation_runs{where} ORDER BY created_at DESC,id LIMIT 200", args).fetchall()
        return jsonify([serialize_automation_run(row) for row in rows])

    # ------------------------------------------------------------------
    # Phase 1 — SLA policies
    # ------------------------------------------------------------------

    @app.get("/api/sla/policies")
    @require_auth
    def get_sla_policies():
        rows = get_db().execute("SELECT * FROM sla_policies ORDER BY created_at").fetchall()
        return jsonify([serialize_sla_policy(row) for row in rows])

    @app.post("/api/sla/policies")
    @require_auth
    def create_sla_policy():
        require_admin()
        data = parse_json_object()
        name = clean_text(data.get("name"), "Policy name", required=True, max_length=80)
        first_response_hours = parse_integer(data.get("firstResponseHours", 24), "First response hours", minimum=1, maximum=720, default=24)
        followup_overdue_hours = parse_integer(data.get("followupOverdueHours", 24), "Follow-up overdue hours", minimum=1, maximum=720, default=24)
        escalate_to_admin = 1 if data.get("escalateToAdmin", True) else 0
        is_active = 1 if data.get("isActive", True) else 0
        conn = get_db()
        now = iso_datetime()
        policy_id = make_id("sla")
        try:
            conn.execute(
                """INSERT INTO sla_policies (id,name,first_response_hours,followup_overdue_hours,escalate_to_admin,is_active,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (policy_id, name, first_response_hours, followup_overdue_hours, escalate_to_admin, is_active, now, now),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError(f"An SLA policy named '{name}' already exists.", 409) from None
        row = conn.execute("SELECT * FROM sla_policies WHERE id=?", (policy_id,)).fetchone()
        return jsonify(serialize_sla_policy(row)), 201

    @app.patch("/api/sla/policies/<policy_id>")
    @require_auth
    def update_sla_policy(policy_id: str):
        require_admin()
        data = parse_json_object()
        conn = get_db()
        existing = conn.execute("SELECT * FROM sla_policies WHERE id=?", (policy_id,)).fetchone()
        if existing is None:
            raise ApiError("SLA policy not found.", 404)
        merged = {**serialize_sla_policy(existing), **data}
        name = clean_text(merged.get("name"), "Policy name", required=True, max_length=80)
        first_response_hours = parse_integer(merged.get("firstResponseHours"), "First response hours", minimum=1, maximum=720, default=24)
        followup_overdue_hours = parse_integer(merged.get("followupOverdueHours"), "Follow-up overdue hours", minimum=1, maximum=720, default=24)
        escalate_to_admin = 1 if merged.get("escalateToAdmin") else 0
        is_active = 1 if merged.get("isActive") else 0
        try:
            conn.execute(
                """UPDATE sla_policies SET name=?,first_response_hours=?,followup_overdue_hours=?,escalate_to_admin=?,is_active=?,updated_at=? WHERE id=?""",
                (name, first_response_hours, followup_overdue_hours, escalate_to_admin, is_active, iso_datetime(), policy_id),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError(f"An SLA policy named '{name}' already exists.", 409) from None
        row = conn.execute("SELECT * FROM sla_policies WHERE id=?", (policy_id,)).fetchone()
        return jsonify(serialize_sla_policy(row))

    @app.get("/api/installments/plans")
    @require_auth
    def get_plans():
        conn = get_db()
        if current_user()["role"] == "admin":
            select_sql = "SELECT p.* FROM installment_plans p ORDER BY p.created_at DESC,p.id"
            count_sql = "SELECT COUNT(*) FROM installment_plans p"
            args: list[Any] = []
        else:
            select_sql = """SELECT p.* FROM installment_plans p JOIN leads l ON l.id=p.lead_id
                            WHERE p.agent_id=? AND l.agent_id=? ORDER BY p.created_at DESC,p.id"""
            count_sql = """SELECT COUNT(*) FROM installment_plans p JOIN leads l ON l.id=p.lead_id
                           WHERE p.agent_id=? AND l.agent_id=?"""
            args = [current_user()["id"], current_user()["id"]]
        return list_response(conn, select_sql, count_sql, args, serialize_plan, parse_pagination(default_page_size=50))

    @app.post("/api/installments/plans")
    @require_auth
    def create_plan():
        data = parse_json_object()
        conn = get_db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            lead_id = clean_text(data.get("leadId"), "Lead", required=True, max_length=100)
            lead = get_visible_lead(conn, lead_id)
            if lead["status"] not in PLAN_ELIGIBLE_STATUSES:
                allowed = ", ".join(sorted(PLAN_ELIGIBLE_STATUSES))
                raise ApiError(f"Installment plans are only available for leads in these stages: {allowed}.", 409)
            total = parse_integer(data.get("totalAmount"), "Plan value", minimum=1, maximum=10**15)
            down_payment = parse_integer(data.get("downPayment", 0), "Down payment", minimum=0, maximum=10**15, default=0)
            count = parse_integer(data.get("installmentsCount"), "Installments", minimum=1, maximum=60)
            frequency = enum_value(data.get("frequency", "Monthly"), "Frequency", FREQUENCIES)
            start_date = parse_date(data.get("startDate"), "Start date")
            if down_payment >= total:
                raise ApiError("Down payment must be less than plan value.")
            if conn.execute("SELECT 1 FROM installment_plans WHERE lead_id=?", (lead_id,)).fetchone():
                raise ApiError("This lead already has an installment plan.", 409)
            plan_id = make_id("plan")
            now = iso_datetime()
            deal = conn.execute("SELECT * FROM deals WHERE lead_id=?", (lead_id,)).fetchone()
            property_id = deal["property_id"] if deal is not None else None
            property_title = lead["property_title"]
            if property_id:
                linked_property = conn.execute("SELECT title FROM properties WHERE id=?", (property_id,)).fetchone()
                if linked_property is not None:
                    property_title = linked_property["title"]
            conn.execute(
                """INSERT INTO installment_plans
                   (id,lead_id,agent_id,property_title,property_id,deal_id,total_amount,down_payment,installments_count,frequency,start_date,status,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,'Active',?)""",
                (
                    plan_id, lead_id, lead["agent_id"], property_title, property_id,
                    deal["id"] if deal is not None else None, total, down_payment, count, frequency, start_date, now,
                ),
            )
            first_due = date.fromisoformat(start_date)
            if down_payment > 0:
                conn.execute(
                    "INSERT INTO installments (id,plan_id,number,due_date,amount,paid_amount,status,paid_date) VALUES (?,?,?,?,?,0,'Pending',NULL)",
                    (f"{plan_id}_i0", plan_id, 0, first_due.isoformat(), down_payment),
                )
            financed = total - down_payment
            regular = financed // count
            month_interval = 3 if frequency == "Quarterly" else 1
            for number in range(1, count + 1):
                due_date = add_months(first_due, number * month_interval)
                amount = financed - regular * (count - 1) if number == count else regular
                if amount <= 0:
                    raise ApiError("Plan value is too small for the selected number of installments.")
                conn.execute(
                    "INSERT INTO installments (id,plan_id,number,due_date,amount,paid_amount,status,paid_date) VALUES (?,?,?,?,?,0,'Pending',NULL)",
                    (f"{plan_id}_i{number}", plan_id, number, due_date.isoformat(), amount),
                )
            record_activity(conn, lead_id, lead["agent_id"], "plan_created", f"Created a {count} {frequency.lower()} installment plan for {lead['name']}", at=now)
            conn.commit()
            saved = conn.execute("SELECT * FROM installment_plans WHERE id=?", (plan_id,)).fetchone()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The installment plan could not be created because it conflicts with existing data.", 409) from None
        return jsonify(serialize_plan(saved)), 201

    @app.get("/api/installments")
    @require_auth
    def get_installments():
        conn = get_db()
        plan_id = request.args.get("planId", "").strip()
        clauses: list[str] = []
        args: list[Any] = []
        if current_user()["role"] == "admin":
            if plan_id:
                get_visible_plan(conn, plan_id)
                clauses.append("i.plan_id=?")
                args.append(plan_id)
        else:
            clauses.extend(["p.agent_id=?", "l.agent_id=?"])
            args.extend([current_user()["id"], current_user()["id"]])
            if plan_id:
                get_visible_plan(conn, plan_id)
                clauses.append("i.plan_id=?")
                args.append(plan_id)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        from_sql = " FROM installments i JOIN installment_plans p ON p.id=i.plan_id JOIN leads l ON l.id=p.lead_id"
        select_sql = f"SELECT i.*{from_sql}{where} ORDER BY i.due_date,i.number,i.id"
        count_sql = f"SELECT COUNT(*){from_sql}{where}"
        return list_response(
            conn,
            select_sql,
            count_sql,
            args,
            serialize_installment,
            parse_pagination(default_page_size=50),
        )

    @app.get("/api/payments")
    @require_auth
    def get_payments():
        conn = get_db()
        if current_user()["role"] == "admin":
            select_sql = "SELECT * FROM payments ORDER BY date DESC,created_at DESC,id"
            count_sql = "SELECT COUNT(*) FROM payments"
            args: list[Any] = []
        else:
            from_sql = """ FROM payments
                         JOIN installment_plans p ON p.id=payments.plan_id
                         JOIN leads l ON l.id=p.lead_id"""
            scope = " WHERE p.agent_id=? AND l.agent_id=?"
            select_sql = f"SELECT payments.*{from_sql}{scope} ORDER BY payments.date DESC,payments.created_at DESC,payments.id"
            count_sql = f"SELECT COUNT(*){from_sql}{scope}"
            args = [current_user()["id"], current_user()["id"]]
        return list_response(
            conn,
            select_sql,
            count_sql,
            args,
            serialize_payment,
            parse_pagination(default_page_size=50),
        )

    @app.post("/api/payments")
    @require_auth
    def record_payment():
        data = parse_json_object()
        idempotency_key = request.headers.get("Idempotency-Key", "").strip()
        if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", idempotency_key):
            raise ApiError("A valid Idempotency-Key header (1–128 letters, numbers, dots, underscores, colons or hyphens) is required.")
        installment_id = clean_text(data.get("installmentId"), "Installment", required=True, max_length=100)
        amount = parse_integer(data.get("amount"), "Payment amount", minimum=1, maximum=10**15)
        method = enum_value(data.get("method", "Bank Transfer"), "Payment method", PAYMENT_METHODS)
        reference = clean_text(data.get("reference"), "Payment reference", max_length=120)
        request_fingerprint = json.dumps(
            {"installmentId": installment_id, "amount": amount, "method": method, "reference": reference},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        request_hash = hashlib.sha256(request_fingerprint.encode("utf-8")).hexdigest()
        conn = get_db()
        user_id = current_user()["id"]
        try:
            conn.execute("BEGIN IMMEDIATE")
            prior = conn.execute(
                "SELECT request_hash,response_json FROM payment_idempotency WHERE user_id=? AND idempotency_key=?",
                (user_id, idempotency_key),
            ).fetchone()
            if prior is not None:
                if prior["request_hash"] != request_hash:
                    raise ApiError("This Idempotency-Key was already used for a different payment request.", 409)
                saved_response = json.loads(prior["response_json"])
                # Authorization can change after a transfer; never replay a response to a former owner.
                get_visible_plan(conn, saved_response["plan"]["id"])
                conn.commit()
                response = jsonify(saved_response)
                response.headers["Idempotent-Replay"] = "true"
                return response, 200

            installment = conn.execute("SELECT * FROM installments WHERE id=?", (installment_id,)).fetchone()
            if installment is None:
                raise ApiError("Installment not found.", 404)
            plan = get_visible_plan(conn, installment["plan_id"])
            outstanding = int(installment["amount"]) - int(installment["paid_amount"])
            if outstanding <= 0:
                raise ApiError("This installment is already fully paid.", 409)
            if amount > outstanding:
                raise ApiError(f"Payment amount cannot exceed the remaining balance of PKR {outstanding:,}.")
            now = utc_now()
            now_text = iso_datetime(now)
            payment_date = datetime.now(PAKISTAN_TZ).date().isoformat()
            paid_amount = int(installment["paid_amount"]) + amount
            status = "Paid" if paid_amount == int(installment["amount"]) else "Partial"
            receipt_no = f"RCP-{now.year}-{uuid.uuid4().hex[:8].upper()}"
            payment_id = make_id("pay")
            conn.execute(
                "UPDATE installments SET paid_amount=?,status=?,paid_date=? WHERE id=?",
                (paid_amount, status, payment_date, installment_id),
            )
            conn.execute(
                """INSERT INTO payments
                   (id,installment_id,plan_id,lead_id,property_id,deal_id,amount,date,method,reference,receipt_no,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    payment_id, installment_id, plan["id"], plan["lead_id"], plan["property_id"], plan["deal_id"],
                    amount, payment_date, method, reference, receipt_no, now_text,
                ),
            )
            siblings = conn.execute("SELECT status FROM installments WHERE plan_id=?", (plan["id"],)).fetchall()
            if siblings and all(item["status"] == "Paid" for item in siblings):
                conn.execute("UPDATE installment_plans SET status='Completed' WHERE id=?", (plan["id"],))
            lead = conn.execute("SELECT name FROM leads WHERE id=?", (plan["lead_id"],)).fetchone()
            record_activity(conn, plan["lead_id"], plan["agent_id"], "payment_received", f"Payment of PKR {amount:,} received from {lead['name'] if lead else 'client'} · {receipt_no}", at=now_text)
            create_notification(
                conn, plan["agent_id"], plan["lead_id"], "payment", "Payment received",
                f"Payment of PKR {amount:,} · {receipt_no}", notification_id=f"payment_received_{payment_id}",
            )
            payment = conn.execute("SELECT * FROM payments WHERE id=?", (payment_id,)).fetchone()
            saved_installment = conn.execute("SELECT * FROM installments WHERE id=?", (installment_id,)).fetchone()
            saved_plan = conn.execute("SELECT * FROM installment_plans WHERE id=?", (plan["id"],)).fetchone()
            saved_response = {
                "payment": serialize_payment(payment),
                "installment": serialize_installment(saved_installment),
                "plan": serialize_plan(saved_plan),
            }
            conn.execute(
                """INSERT INTO payment_idempotency (user_id,idempotency_key,request_hash,response_json,created_at)
                   VALUES (?,?,?,?,?)""",
                (user_id, idempotency_key, request_hash, json.dumps(saved_response, ensure_ascii=False, separators=(",", ":")), now_text),
            )
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ApiError("The payment request conflicts with an existing record.", 409) from None
        return jsonify(saved_response), 201

    @app.post("/api/demo/reset")
    @require_auth
    def reset_demo():
        if not current_app.config["DEMO_RESET_ENABLED"]:
            raise ApiError("Demo reset is disabled. Set ESTATEIQ_DEMO_RESET=1 in a local development environment to enable it.", 404)
        require_admin()
        conn = get_db()
        conn.execute("BEGIN IMMEDIATE")
        try:
            for table in (
                "notifications", "activities", "payment_idempotency", "payments", "installments",
                "installment_plans", "followups", "deals", "leads", "property_matches",
                # campaigns is seeded with fixed ids and is not cascaded from leads
                # (leads.campaign_id is SET NULL), so it must be cleared explicitly.
                "campaigns",
            ):
                conn.execute(f"DELETE FROM {table}")
            seed_demo_data(
                conn,
                csv_path=Path(current_app.config["SYNTHETIC_CSV"]),
                password_hasher=hash_password,
                iterations=current_app.config["PASSWORD_ITERATIONS"],
                seed_users=False,
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        return jsonify({"success": True, "message": "Synthetic demo CRM data has been restored."})

    with app.app_context():
        initialize_database(app)
    from .property_routes import register_property_routes
    from .public_routes import register_public_inquiry_routes
    from .team_routes import register_notification_routes, register_team_routes

    register_property_routes(app)
    register_team_routes(app)
    register_notification_routes(app)
    register_public_inquiry_routes(app)

    return app


def add_months(value: date, months: int) -> date:
    """Calendar month arithmetic used for installment dates."""
    year = value.year + (value.month - 1 + months) // 12
    month = (value.month - 1 + months) % 12 + 1
    import calendar
    day = min(value.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


_SENSITIVE_QUERY_RE = re.compile(
    r"(?i)((?<![A-Za-z0-9_])(?:eq_token|token|access_token|reset|code|password|newPassword)=)[^&\s]+"
)


def scrub_log_path(value: str) -> str:
    return _SENSITIVE_QUERY_RE.sub(r"\1[REDACTED]", value or "")


class RedactingWSGIRequestHandler(WSGIRequestHandler):
    """Keep credentials in query strings out of local request logs."""

    def log_request(self, code: str = "-", size: str = "-") -> None:
        original_path = getattr(self, "path", "")
        original_requestline = getattr(self, "requestline", "")
        try:
            self.path = scrub_log_path(original_path)
            self.requestline = scrub_log_path(original_requestline)
            super().log_request(code, size)
        finally:
            self.path = original_path
            self.requestline = original_requestline


def main() -> None:
    app = create_app()
    host = os.environ.get("ESTATEIQ_API_HOST", "127.0.0.1")
    port = int(os.environ.get("ESTATEIQ_API_PORT", "5000"))
    debug = os.environ.get("ESTATEIQ_FLASK_DEBUG", "0").lower() in {"1", "true", "yes"}
    local_proxy_default = host in {"127.0.0.1", "localhost", "::1"}
    trust_proxy_setting = os.environ.get("ESTATEIQ_TRUST_PROXY", "1" if local_proxy_default else "0")
    app.config["TRUST_PROXY"] = trust_proxy_setting.lower() in {"1", "true", "yes"}
    app.run(
        host=host,
        port=port,
        debug=debug,
        use_reloader=False,
        request_handler=RedactingWSGIRequestHandler,
    )


if __name__ == "__main__":
    main()
