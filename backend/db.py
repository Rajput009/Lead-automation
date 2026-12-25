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
-- Audit log for rule executions (Phase 5).
CREATE TABLE IF NOT EXISTS automation_runs (
    id TEXT PRIMARY KEY,
    rule_id TEXT REFERENCES automation_rules(id) ON DELETE SET NULL,
    lead_id TEXT REFERENCES leads(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK(status IN ('Queued','Executed','Skipped','Failed')),
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
-- Phase 5.3: approved outbound message templates for controlled automated messaging.
CREATE TABLE IF NOT EXISTS message_templates (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL COLLATE NOCASE UNIQUE,
    channel TEXT NOT NULL CHECK(channel IN ('WhatsApp','SMS','Email')),
    subject TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL,
    is_approved INTEGER NOT NULL DEFAULT 0 CHECK(is_approved IN (0,1)),
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
-- Phase 5.3: singleton operational guardrails (kill switch ON, approval mode by default).
CREATE TABLE IF NOT EXISTS auto_message_settings (
    id TEXT PRIMARY KEY CHECK(id='default'),
    kill_switch INTEGER NOT NULL DEFAULT 1 CHECK(kill_switch IN (0,1)),
    mode TEXT NOT NULL DEFAULT 'approval' CHECK(mode IN ('approval','automatic')),
    quiet_start_hour INTEGER NOT NULL DEFAULT 21 CHECK(quiet_start_hour BETWEEN 0 AND 23),
    quiet_end_hour INTEGER NOT NULL DEFAULT 8 CHECK(quiet_end_hour BETWEEN 0 AND 23),
    timezone TEXT NOT NULL DEFAULT 'Asia/Karachi',
    daily_limit INTEGER NOT NULL DEFAULT 50 CHECK(daily_limit BETWEEN 0 AND 10000),
    per_lead_daily_limit INTEGER NOT NULL DEFAULT 2 CHECK(per_lead_daily_limit BETWEEN 0 AND 100),
    updated_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    updated_at TEXT NOT NULL
);
-- Phase 5.3: durable, idempotent outbound automation queue with reconciliation state.
CREATE TABLE IF NOT EXISTS auto_message_queue (
    id TEXT PRIMARY KEY,
    dedupe_key TEXT NOT NULL UNIQUE,
    rule_id TEXT REFERENCES automation_rules(id) ON DELETE SET NULL,
    workflow_id TEXT REFERENCES workflows(id) ON DELETE SET NULL,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    agent_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    template_id TEXT REFERENCES message_templates(id) ON DELETE SET NULL,
    channel TEXT NOT NULL CHECK(channel IN ('WhatsApp','SMS','Email')),
    recipient TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL CHECK(mode IN ('approval','automatic')),
    subject TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL,
    communication_id TEXT REFERENCES communications(id) ON DELETE SET NULL,
    status TEXT NOT NULL CHECK(status IN ('PendingApproval','Queued','Deferred','Processing','Sent','Cancelled','NeedsReconciliation','Failed')),
    reason TEXT NOT NULL DEFAULT '',
    scheduled_at TEXT NOT NULL,
    claimed_by TEXT,
    claimed_at TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_action_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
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
CREATE INDEX IF NOT EXISTS idx_auto_queue_status_sched ON auto_message_queue(status, scheduled_at);
CREATE INDEX IF NOT EXISTS idx_auto_queue_lead ON auto_message_queue(lead_id, created_at DESC);

-- Phase 5.4: multi-step lead nurturing sequences, steps, durable enrollments & step runs.
CREATE TABLE IF NOT EXISTS nurture_sequences (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL COLLATE NOCASE UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    campaign_id TEXT REFERENCES campaigns(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'Paused' CHECK(status IN ('Active','Paused','Archived')),
    stop_on_reply INTEGER NOT NULL DEFAULT 1 CHECK(stop_on_reply IN (0,1)),
    max_retries INTEGER NOT NULL DEFAULT 2 CHECK(max_retries BETWEEN 0 AND 10),
    retry_delay_minutes INTEGER NOT NULL DEFAULT 30 CHECK(retry_delay_minutes BETWEEN 1 AND 1440),
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS nurture_steps (
    id TEXT PRIMARY KEY,
    sequence_id TEXT NOT NULL REFERENCES nurture_sequences(id) ON DELETE CASCADE,
    step_order INTEGER NOT NULL,
    delay_hours INTEGER NOT NULL DEFAULT 0 CHECK(delay_hours BETWEEN 0 AND 8760),
    action_type TEXT NOT NULL CHECK(action_type IN (
        'send_message','check_response','create_followup',
        'recommend_properties','create_task','escalate','notify','move_to_nurture'
    )),
    channel TEXT NOT NULL DEFAULT '' CHECK(channel IN ('','WhatsApp','SMS','Email','Call')),
    template_id TEXT REFERENCES message_templates(id) ON DELETE SET NULL,
    title TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT '',
    config_json TEXT NOT NULL DEFAULT '{}',
    branch_condition TEXT NOT NULL DEFAULT '' CHECK(branch_condition IN ('','interested','not_interested','pending')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(sequence_id, step_order)
);
CREATE TABLE IF NOT EXISTS nurture_enrollments (
    id TEXT PRIMARY KEY,
    sequence_id TEXT NOT NULL REFERENCES nurture_sequences(id) ON DELETE CASCADE,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    agent_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    status TEXT NOT NULL CHECK(status IN ('Active','Paused','Completed','Exited','Cancelled')),
    exit_reason TEXT NOT NULL DEFAULT '',
    current_step_order INTEGER NOT NULL DEFAULT 0,
    next_step_order INTEGER,
    next_due_at TEXT,
    last_step_at TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    enrolled_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_nurture_active_lead
    ON nurture_enrollments(lead_id) WHERE status IN ('Active','Paused');
CREATE INDEX IF NOT EXISTS idx_nurture_due
    ON nurture_enrollments(status, next_due_at);
CREATE TABLE IF NOT EXISTS nurture_step_runs (
    id TEXT PRIMARY KEY,
    enrollment_id TEXT NOT NULL REFERENCES nurture_enrollments(id) ON DELETE CASCADE,
    sequence_id TEXT REFERENCES nurture_sequences(id) ON DELETE SET NULL,
    step_id TEXT REFERENCES nurture_steps(id) ON DELETE SET NULL,
    step_order INTEGER NOT NULL,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK(status IN ('Executed','Skipped','Failed','Retrying')),
    attempt INTEGER NOT NULL DEFAULT 1,
    detail TEXT NOT NULL DEFAULT '',
    executed_at TEXT NOT NULL,
    UNIQUE(enrollment_id, step_order, attempt)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_nurture_step_done
    ON nurture_step_runs(enrollment_id, step_order) WHERE status IN ('Executed','Skipped');

-- Phase 5.5: visual AI-assisted workflow builder, version history & execution audit.
CREATE TABLE IF NOT EXISTS workflows (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL COLLATE NOCASE UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    trigger_type TEXT NOT NULL,
    condition_json TEXT NOT NULL DEFAULT '{}',
    actions_json TEXT NOT NULL DEFAULT '[]',
    branches_json TEXT NOT NULL DEFAULT '[]',
    delay_hours INTEGER NOT NULL DEFAULT 0 CHECK(delay_hours BETWEEN 0 AND 8760),
    max_executions INTEGER NOT NULL DEFAULT 5 CHECK(max_executions BETWEEN 1 AND 100),
    version INTEGER NOT NULL DEFAULT 1,
    is_active INTEGER NOT NULL DEFAULT 0 CHECK(is_active IN (0,1)),
    ai_generated INTEGER NOT NULL DEFAULT 0 CHECK(ai_generated IN (0,1)),
    ai_confirmed INTEGER NOT NULL DEFAULT 0 CHECK(ai_confirmed IN (0,1)),
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS workflow_versions (
    id TEXT PRIMARY KEY,
    workflow_id TEXT NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    snapshot_json TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    UNIQUE(workflow_id, version)
);
CREATE TABLE IF NOT EXISTS workflow_runs (
    id TEXT PRIMARY KEY,
    workflow_id TEXT NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
    workflow_version INTEGER NOT NULL,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    trigger_event TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('Executed','Skipped','Failed','Blocked')),
    detail TEXT NOT NULL DEFAULT '',
    actions_json TEXT NOT NULL DEFAULT '[]',
    depth INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_workflow_runs_wf ON workflow_runs(workflow_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_workflow_runs_lead ON workflow_runs(lead_id, created_at DESC);

-- Phase 5.6: autonomous appointment scheduling, reminders & calendar provider sync.
CREATE TABLE IF NOT EXISTS scheduling_requests (
    id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    agent_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    property_id TEXT REFERENCES properties(id) ON DELETE SET NULL,
    status TEXT NOT NULL CHECK(status IN ('PendingClarification','SlotsOffered','Confirmed','Cancelled','Expired','NoShow')),
    source_message_id TEXT NOT NULL DEFAULT '',
    requested_text TEXT NOT NULL DEFAULT '',
    timezone TEXT NOT NULL DEFAULT 'Asia/Karachi',
    duration_minutes INTEGER NOT NULL DEFAULT 60 CHECK(duration_minutes BETWEEN 15 AND 480),
    clarification_prompt TEXT NOT NULL DEFAULT '',
    offered_slots_json TEXT NOT NULL DEFAULT '[]',
    selected_slot_id TEXT NOT NULL DEFAULT '',
    appointment_id TEXT REFERENCES appointments(id) ON DELETE SET NULL,
    idempotency_key TEXT UNIQUE,
    confirmation_received_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sched_req_lead ON scheduling_requests(lead_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_sched_req_status ON scheduling_requests(status, created_at DESC);

CREATE TABLE IF NOT EXISTS appointment_reminders (
    id TEXT PRIMARY KEY,
    appointment_id TEXT NOT NULL REFERENCES appointments(id) ON DELETE CASCADE,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    offset_minutes INTEGER NOT NULL CHECK(offset_minutes > 0),
    remind_at TEXT NOT NULL,
    channel TEXT NOT NULL DEFAULT 'WhatsApp' CHECK(channel IN ('WhatsApp','SMS','Email','Note')),
    status TEXT NOT NULL DEFAULT 'Pending' CHECK(status IN ('Pending','Queued','Sent','Cancelled','Failed')),
    communication_id TEXT REFERENCES communications(id) ON DELETE SET NULL,
    sent_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(appointment_id, offset_minutes)
);
CREATE INDEX IF NOT EXISTS idx_appt_reminders_due ON appointment_reminders(status, remind_at);

CREATE TABLE IF NOT EXISTS calendar_sync_events (
    id TEXT PRIMARY KEY,
    appointment_id TEXT NOT NULL REFERENCES appointments(id) ON DELETE CASCADE,
    provider TEXT NOT NULL DEFAULT 'none',
    action TEXT NOT NULL CHECK(action IN ('create','update','cancel')),
    external_event_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK(status IN ('Synced','Skipped','Failed')),
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_calendar_sync_appt ON calendar_sync_events(appointment_id, created_at DESC);

-- Phase 5.7: automatic lead qualification, explainable routing & review queue.
CREATE TABLE IF NOT EXISTS routing_policies (
    id TEXT PRIMARY KEY,
    auto_assign_enabled INTEGER NOT NULL DEFAULT 1 CHECK(auto_assign_enabled IN (0,1)),
    high_value_threshold INTEGER NOT NULL DEFAULT 20000000 CHECK(high_value_threshold >= 0),
    active_conversation_window_hours INTEGER NOT NULL DEFAULT 24 CHECK(active_conversation_window_hours BETWEEN 1 AND 720),
    require_language_match INTEGER NOT NULL DEFAULT 0 CHECK(require_language_match IN (0,1)),
    require_location_match INTEGER NOT NULL DEFAULT 0 CHECK(require_location_match IN (0,1)),
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_routing_profiles (
    agent_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    is_available INTEGER NOT NULL DEFAULT 1 CHECK(is_available IN (0,1)),
    is_senior INTEGER NOT NULL DEFAULT 0 CHECK(is_senior IN (0,1)),
    max_active_leads INTEGER NOT NULL DEFAULT 25 CHECK(max_active_leads BETWEEN 0 AND 1000),
    languages_json TEXT NOT NULL DEFAULT '["English","Urdu"]',
    locations_json TEXT NOT NULL DEFAULT '[]',
    min_budget INTEGER NOT NULL DEFAULT 0 CHECK(min_budget >= 0),
    max_budget INTEGER,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS routing_decisions (
    id TEXT PRIMARY KEY,
    lead_id TEXT REFERENCES leads(id) ON DELETE CASCADE,
    assigned_agent_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    previous_agent_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    qualification_tier TEXT NOT NULL CHECK(qualification_tier IN ('Premium','Qualified','Warm','Low')),
    qualification_score INTEGER NOT NULL DEFAULT 0,
    qualification_reasons_json TEXT NOT NULL DEFAULT '[]',
    decision TEXT NOT NULL CHECK(decision IN ('Assigned','Reassigned','ReviewQueue','DuplicateBlocked','ConversationProtected')),
    explanation TEXT NOT NULL DEFAULT '',
    candidates_json TEXT NOT NULL DEFAULT '[]',
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_routing_decisions_lead ON routing_decisions(lead_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_routing_decisions_status ON routing_decisions(decision, created_at DESC);

CREATE TABLE IF NOT EXISTS routing_review_queue (
    id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL UNIQUE REFERENCES leads(id) ON DELETE CASCADE,
    reason TEXT NOT NULL DEFAULT '',
    qualification_tier TEXT NOT NULL DEFAULT 'Warm',
    status TEXT NOT NULL DEFAULT 'Open' CHECK(status IN ('Open','Resolved','Dismissed')),
    resolved_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    resolved_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_routing_review_status ON routing_review_queue(status, created_at DESC);

-- Phase 5.8: central automation monitoring, traces, provider health, AI spend & recovery.
CREATE TABLE IF NOT EXISTS automation_controls (
    id TEXT PRIMARY KEY,
    global_pause INTEGER NOT NULL DEFAULT 0 CHECK(global_pause IN (0,1)),
    auto_messaging_paused INTEGER NOT NULL DEFAULT 0 CHECK(auto_messaging_paused IN (0,1)),
    nurturing_paused INTEGER NOT NULL DEFAULT 0 CHECK(nurturing_paused IN (0,1)),
    workflows_paused INTEGER NOT NULL DEFAULT 0 CHECK(workflows_paused IN (0,1)),
    scheduling_reminders_paused INTEGER NOT NULL DEFAULT 0 CHECK(scheduling_reminders_paused IN (0,1)),
    routing_paused INTEGER NOT NULL DEFAULT 0 CHECK(routing_paused IN (0,1)),
    daily_ai_budget_usd REAL NOT NULL DEFAULT 25.0 CHECK(daily_ai_budget_usd >= 0),
    stuck_threshold_minutes INTEGER NOT NULL DEFAULT 15 CHECK(stuck_threshold_minutes BETWEEN 1 AND 1440),
    updated_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS automation_traces (
    id TEXT PRIMARY KEY,
    trace_id TEXT NOT NULL,
    subsystem TEXT NOT NULL,
    entity_id TEXT NOT NULL DEFAULT '',
    lead_id TEXT REFERENCES leads(id) ON DELETE SET NULL,
    stage TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK(status IN ('Pending','Running','Completed','Failed','Blocked','NeedsReconciliation','Skipped')),
    error_code TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_auto_traces_trace ON automation_traces(trace_id, created_at);
CREATE INDEX IF NOT EXISTS idx_auto_traces_sub ON automation_traces(subsystem, created_at DESC);

CREATE TABLE IF NOT EXISTS provider_health (
    provider TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK(status IN ('Healthy','Degraded','RateLimited','AuthError','Down')),
    error_count INTEGER NOT NULL DEFAULT 0,
    last_error_code TEXT NOT NULL DEFAULT '',
    last_error TEXT NOT NULL DEFAULT '',
    last_success_at TEXT,
    last_failure_at TEXT,
    cooldown_until TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ai_usage_ledger (
    id TEXT PRIMARY KEY,
    subsystem TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    input_tokens INTEGER NOT NULL DEFAULT 0 CHECK(input_tokens >= 0),
    output_tokens INTEGER NOT NULL DEFAULT 0 CHECK(output_tokens >= 0),
    cost_usd REAL NOT NULL DEFAULT 0 CHECK(cost_usd >= 0),
    lead_id TEXT REFERENCES leads(id) ON DELETE SET NULL,
    trace_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_usage_created ON ai_usage_ledger(created_at DESC);

CREATE TABLE IF NOT EXISTS retry_queue (
    id TEXT PRIMARY KEY,
    subsystem TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    lead_id TEXT REFERENCES leads(id) ON DELETE SET NULL,
    status TEXT NOT NULL CHECK(status IN ('Pending','Running','Completed','NeedsReview','Halted','Cancelled')),
    attempt INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    next_retry_at TEXT NOT NULL,
    ambiguous INTEGER NOT NULL DEFAULT 0 CHECK(ambiguous IN (0,1)),
    error_code TEXT NOT NULL DEFAULT '',
    last_error TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_retry_queue_due ON retry_queue(status, next_retry_at);

CREATE TABLE IF NOT EXISTS automation_alerts (
    id TEXT PRIMARY KEY,
    severity TEXT NOT NULL CHECK(severity IN ('Info','Warning','Critical')),
    kind TEXT NOT NULL,
    subsystem TEXT NOT NULL,
    entity_id TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL,
    acknowledged_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    acknowledged_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_auto_alerts_open ON automation_alerts(acknowledged_at, created_at DESC);

-- Phase 5 review fixes (v18): durable delayed workflow action queue.
CREATE TABLE IF NOT EXISTS scheduled_workflow_actions (
    id TEXT PRIMARY KEY,
    workflow_id TEXT NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
    workflow_version INTEGER NOT NULL DEFAULT 1,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    action_json TEXT NOT NULL,
    depth INTEGER NOT NULL DEFAULT 0,
    due_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'Pending' CHECK(status IN ('Pending','Executed','Cancelled','Failed')),
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sched_wf_actions_due ON scheduled_workflow_actions(status, due_at);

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
SCHEMA_VERSION = 19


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
        # Phase 5.6 additive columns on appointments (preserve existing rows/status CHECK).
        ensure_column(conn, "appointments", "timezone", "TEXT NOT NULL DEFAULT 'Asia/Karachi'")
        ensure_column(conn, "appointments", "source", "TEXT NOT NULL DEFAULT 'manual'")
        ensure_column(conn, "appointments", "external_event_id", "TEXT NOT NULL DEFAULT ''")
        ensure_column(conn, "appointments", "calendar_status", "TEXT NOT NULL DEFAULT 'Skipped'")
        # Phase 5 review fixes (v18): bind queued messages to recipient & optional workflow_id.
        ensure_column(conn, "auto_message_queue", "workflow_id", "TEXT REFERENCES workflows(id) ON DELETE SET NULL")
        ensure_column(conn, "auto_message_queue", "recipient", "TEXT NOT NULL DEFAULT ''")
        # v19: v17 never recorded the destination. Some v18 installs copied the
        # current contact into older rows, which cannot prove who was approved.
        if not conn.execute("SELECT 1 FROM schema_migrations WHERE version >= 19").fetchone():
            conn.execute(
                """UPDATE auto_message_queue
                   SET recipient = '',
                       status = CASE WHEN status IN ('Processing','NeedsReconciliation') THEN 'NeedsReconciliation' ELSE 'Cancelled' END,
                       reason = CASE WHEN status IN ('Processing','NeedsReconciliation')
                           THEN 'Legacy recipient unknown; check provider delivery before creating a new message'
                           ELSE 'Original recipient unknown; verify contact and queue a new message' END,
                       updated_at = ?
                   WHERE status IN ('PendingApproval','Queued','Deferred','Processing','NeedsReconciliation')
                     AND (trim(recipient)='' OR created_at <=
                          (SELECT applied_at FROM schema_migrations WHERE version=18))""",
                (iso_datetime(),),
            )
        # Rebuild appointment_reminders if created before 'Queued' was added to status CHECK.
        rem_ddl = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='appointment_reminders'"
        ).fetchone()
        if rem_ddl and "'Queued'" not in (rem_ddl[0] or ""):
            conn.execute("ALTER TABLE appointment_reminders RENAME TO _appointment_reminders_old")
            conn.execute(
                """CREATE TABLE appointment_reminders (
                    id TEXT PRIMARY KEY,
                    appointment_id TEXT NOT NULL REFERENCES appointments(id) ON DELETE CASCADE,
                    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
                    offset_minutes INTEGER NOT NULL CHECK(offset_minutes > 0),
                    remind_at TEXT NOT NULL,
                    channel TEXT NOT NULL DEFAULT 'WhatsApp' CHECK(channel IN ('WhatsApp','SMS','Email','Note')),
                    status TEXT NOT NULL DEFAULT 'Pending' CHECK(status IN ('Pending','Queued','Sent','Cancelled','Failed')),
                    communication_id TEXT REFERENCES communications(id) ON DELETE SET NULL,
                    sent_at TEXT,
                    created_at TEXT NOT NULL,
                    UNIQUE(appointment_id, offset_minutes)
                )"""
            )
            conn.execute(
                """INSERT INTO appointment_reminders
                   (id,appointment_id,lead_id,offset_minutes,remind_at,channel,status,communication_id,sent_at,created_at)
                   SELECT id,appointment_id,lead_id,offset_minutes,remind_at,channel,status,communication_id,sent_at,created_at
                   FROM _appointment_reminders_old"""
            )
            conn.execute("DROP TABLE _appointment_reminders_old")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_appt_reminders_due ON appointment_reminders(status, remind_at)")
        ensure_column(conn, "appointments", "no_show_at", "TEXT")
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
        v12_first_apply = (
            conn.execute("SELECT 1 FROM schema_migrations WHERE version >= 12").fetchone() is None
        )
        v13_first_apply = (
            conn.execute("SELECT 1 FROM schema_migrations WHERE version >= 13").fetchone() is None
        )
        conn.execute("INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES (?,?)", (SCHEMA_VERSION, iso_datetime()))
        # Phase 1 seed data: configurable pipeline, default SLA, starter (disabled) automation rules, starter tags.
        _now = iso_datetime()
        if v13_first_apply and conn.execute("SELECT COUNT(*) FROM nurture_sequences").fetchone()[0] == 0:
            _seq_id = make_id("seq")
            conn.execute(
                """INSERT INTO nurture_sequences
                   (id,name,description,campaign_id,status,stop_on_reply,max_retries,retry_delay_minutes,created_by,created_at,updated_at)
                   VALUES (?,?,?,NULL,'Paused',1,2,30,NULL,?,?)""",
                (_seq_id, "14-day lead nurture",
                 "Standard 14-day sequence: welcome, response check, follow-up, property recommendations, callback proposal, escalation and long-term nurturing.",
                 _now, _now),
            )
            _default_steps = [
                (1, 0, "send_message", "", "Welcome message", "Initial welcome using the lead's preferred channel and an approved template.", "", {"mode": "approval"}),
                (2, 24, "check_response", "", "Check for response", "Pause outreach if the customer has replied since enrollment.", "", {}),
                (3, 48, "create_followup", "", "Follow-up reminder", "Schedule an internal follow-up reminder with the assigned agent.", "", {"dueHours": 24}),
                (4, 72, "recommend_properties", "", "Recommend relevant properties", "Match available inventory and save a shortlist for agent review.", "", {"limit": 3}),
                (5, 120, "create_followup", "Call", "Propose a callback", "Schedule a callback proposal reminder for the assigned agent.", "pending", {"dueHours": 24}),
                (6, 168, "escalate", "", "Escalate to an agent", "Create a high-priority escalation task and notify the assigned agent.", "pending", {"dueHours": 12}),
                (7, 336, "move_to_nurture", "", "Move to long-term nurturing", "Record long-term nurturing transition and complete the 14-day sequence.", "", {}),
            ]
            for _order, _delay, _atype, _chan, _title, _body, _branch, _cfg in _default_steps:
                conn.execute(
                    """INSERT INTO nurture_steps
                       (id,sequence_id,step_order,delay_hours,action_type,channel,template_id,title,body,config_json,branch_condition,created_at,updated_at)
                       VALUES (?,?,?,?,?,?,NULL,?,?,?,?,?,?)""",
                    (make_id("step"), _seq_id, _order, _delay, _atype, _chan, _title, _body, json.dumps(_cfg), _branch, _now, _now),
                )
        if v12_first_apply:
            conn.execute(
                """INSERT OR IGNORE INTO auto_message_settings
                   (id,kill_switch,mode,quiet_start_hour,quiet_end_hour,timezone,daily_limit,per_lead_daily_limit,updated_by,updated_at)
                   VALUES ('default',1,'approval',21,8,'Asia/Karachi',50,2,NULL,?)""",
                (_now,),
            )
        conn.execute(
            """INSERT OR IGNORE INTO routing_policies
               (id,auto_assign_enabled,high_value_threshold,active_conversation_window_hours,
                require_language_match,require_location_match,updated_at)
               VALUES ('default',1,20000000,24,0,0,?)""",
            (_now,),
        )
        conn.execute(
            """INSERT OR IGNORE INTO automation_controls
               (id,global_pause,auto_messaging_paused,nurturing_paused,workflows_paused,
                scheduling_reminders_paused,routing_paused,daily_ai_budget_usd,stuck_threshold_minutes,
                updated_by,updated_at)
               VALUES ('default',0,0,0,0,0,0,25.0,15,NULL,?)""",
            (_now,),
        )
        if v12_first_apply:
            if conn.execute("SELECT COUNT(*) FROM message_templates").fetchone()[0] == 0:
                _starter_templates = [
                    ("Welcome WhatsApp", "WhatsApp", "",
                     "Assalam-o-Alaikum {{name}}, thank you for your inquiry regarding {{property_type}} in {{location}}. I am {{agent_name}} from EstateIQ and will be happy to help you."),
                    ("Welcome SMS", "SMS", "",
                     "Hi {{name}}, thanks for your inquiry about {{location}}. {{agent_name}} from EstateIQ will follow up shortly."),
                    ("Welcome Email", "Email", "Thank you for your inquiry — {{location}}",
                     "Hello {{name}},\n\nThank you for contacting EstateIQ about {{property_type}} options in {{location}}. Your advisor {{agent_name}} will reach out soon with matching listings.\n\nBest regards,\nEstateIQ"),
                ]
                for _tname, _tchan, _tsubj, _tbody in _starter_templates:
                    conn.execute(
                        """INSERT OR IGNORE INTO message_templates
                           (id,name,channel,subject,body,is_approved,created_by,created_at,updated_at)
                           VALUES (?,?,?,?,?,0,NULL,?,?)""",
                        (make_id("tpl"), _tname, _tchan, _tsubj, _tbody, _now, _now),
                    )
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
