# EstateIQ Database Design & Documentation

**Assignment:** Relational Database Design and Implementation  
**System:** EstateIQ — Real-Estate CRM and Installment-Collection Prototype  
**Prepared by:** ______________________________  
**Course / section:** __________________________  
**Instructor:** ________________________________  
**Submission date:** 2 December 2026  
**Database engine:** SQLite  
**Implementation reference:** `backend/db.py` (`SCHEMA`), `backend/seed.py`

> **Purpose of this report.** This document describes the database that is actually implemented in the EstateIQ project. It is intended to be readable as a university assignment and to serve as a technical reference. The diagrams, data dictionary, constraints, and DDL below are based on the current source code; they are not a proposed replacement design.

## Abstract

EstateIQ is a small real-estate customer-relationship-management application. Its database stores user accounts and sessions, property prospects (leads), follow-up reminders, an activity audit trail, installment plans, scheduled installments, payment transactions, payment-retry records, and authentication rate-limit counters. Schema version 3 adds provider delivery tracking. Schema version 2 adds the Phase 1 CRM foundation: configurable pipeline stages, contact-preference and consent records with a do-not-contact flag, a unified manual communications timeline (including message drafts), general tasks, tags with many-to-many lead assignments, marketing campaigns, stored-but-not-executed automation rules with an empty runs audit table, and SLA policies that drive notification/escalation rules. The database is implemented in SQLite and contains all implemented CRM tables. Primary keys, foreign keys, `UNIQUE` constraints, `CHECK` constraints, indexes, and one deletion-protection trigger are defined in the application schema. Additional domain validation and transaction rules are enforced by the Flask API.

This report presents the system context, entity-relationship diagrams, relationship/cardinality explanations, a complete column-level data dictionary, integrity and deletion rules, indexes, example transaction workflows, design observations, and the complete current SQL schema. The included seed records are synthetic demonstration data; they are not real customer records and must not be used to support real-world model-performance claims.

## 1. Introduction and scope

### 1.1 Database objectives

The EstateIQ database is designed to:

1. Maintain user identities, roles, and authenticated sessions.
2. Assign every lead to a sales agent and record the prospect's property interest and sales stage.
3. Track follow-ups and retain a time-ordered history of actions.
4. Represent one optional installment plan per eligible lead, its schedule, and payments against that schedule.
5. Prevent duplicate payment transactions when a client retries a request.
6. Preserve financial history by blocking normal deletion of leads with installment plans.
7. Support role-scoped access and common list queries with indexes and optional API pagination.
8. Record contact preferences, consent and hard opt-out (do-not-contact) per lead, with a per-channel consent history that gates outbound records.
9. Store a unified communications timeline, general tasks, tags, campaigns, and an admin-configurable pipeline whose stage names are the valid lead statuses.
10. Keep SLA policies and automation-rule configuration as data so notification/escalation rules and (in later phases) automation execution can be tuned without code changes — automation execution itself is intentionally out of Phase 1.

### 1.2 Scope and exclusions

This report covers all tables defined by `SCHEMA` in `backend/db.py`, plus `schema_migrations` added by `initialize_database`. It also documents implementation rules in the Python API where the SQL schema alone is not sufficient to explain integrity. No ORM is used; SQLite DDL and SQL statements are issued directly from Flask route handlers and helper functions. The application does not use stored procedures or triggers for business workflows; the only application trigger is the lead-deletion guard documented below.

The deterministic scoring code is documented only where its result is stored on a lead. The database does not contain a trained-model registry or evaluation-results table. Current metrics come from code and explicitly identify the scorer as a baseline rather than a trained model.

### 1.3 Implementation files and database lifecycle

- **Canonical schema:** `backend/db.py`; **canonical API:** `backend/app.py` with route modules `backend/auth_routes.py`, `backend/payment_routes.py`, `backend/crm_routes.py`, `backend/property_routes.py`, `backend/team_routes.py`, and `backend/public_routes.py`.
- **Seed generation:** `backend/seed.py` reads the synthetic CSV under `ml/data/` and creates fictional demo CRM records.
- **Default database path:** `backend/instance/estateiq.sqlite3`.
- **Override:** set `ESTATEIQ_DATABASE` to another database file path.
- **Initialization:** `create_app()` invokes `initialize_database()`, which executes the schema, seeds an empty database, and repairs stale child-owner fields in databases created before the ownership-transfer fix.
- **Connections:** each request enables SQLite foreign-key enforcement and a 10-second busy timeout. File-backed databases use WAL mode. Flask closes the request-local connection at teardown.
- **Data set:** the seed contains five fictional demo accounts and 60 synthetic leads, plus associated synthetic CRM and collection records.

### 1.4 Data conventions

| Concern | Convention used |
|---|---|
| Identifiers | `TEXT` UUID-derived IDs, with prefixes such as `lead_`, `fu_`, `plan_`, and `pay_`; session tokens are not stored in raw form. |
| Monetary amounts | Integer Pakistani rupees (PKR), avoiding floating-point arithmetic for money. |
| Timestamps | Most timestamp values are UTC ISO 8601 strings ending in `Z`; examples include `created_at`, `due_at`, and `at`. |
| Date-only values | `start_date`, `due_date`, `paid_date`, and payment `date` use `YYYY-MM-DD`; payment dates use Pakistan local time. |
| Naming | SQL columns use `snake_case`; API serializers return `camelCase`. |
| JSON text | `factors_json` and `payment_idempotency.response_json` store JSON text in SQLite `TEXT` columns. |
| Nullability | `NULL` is used for genuinely optional fields such as `last_contact_at`, `completed_at`, and nullable activity references. Required text fields generally use `NOT NULL` and an empty-string default when “not provided” is valid. |

## 2. Entity-relationship diagrams

The following figures show the implemented relationships. The same `users` and `leads` entities are repeated across figures to keep each diagram readable; they are not duplicate tables. `auth_rate_limits` is intentionally independent and has no foreign key.

### Figure 1. Identity, lead ownership, follow-ups, activities, and authentication support

![EstateIQ CRM entity-relationship diagram](diagrams/estateiq_erd_crm.png)

- A user can own many leads and can be assigned many follow-ups.
- A lead can have many follow-ups and many activity events.
- `activities.lead_id` and `activities.agent_id` are nullable: an activity may be unlinked from a lead or retain no user actor after user deletion.
- Session rows belong to one user. The authentication-rate-limit table is standalone because it stores hashed request-bucket keys, not a user foreign key.

Editable Mermaid source:

```mermaid
erDiagram
    USERS ||--o{ SESSIONS : authenticates
    USERS ||--o{ LEADS : owns
    USERS ||--o{ FOLLOWUPS : assigned_to
    LEADS ||--o{ FOLLOWUPS : schedules
    USERS o|--o{ ACTIVITIES : actor
    LEADS o|--o{ ACTIVITIES : records
    AUTH_RATE_LIMITS {
        TEXT key_hash PK
        INTEGER window_started
        INTEGER request_count
    }
```

### Figure 2. Installment-plan and payment relationships

![EstateIQ installment and payment entity-relationship diagram](diagrams/estateiq_erd_finance.png)

- A lead may have zero or one plan; `installment_plans.lead_id` is `UNIQUE`.
- A plan has one or more scheduled installment rows. The API creates `installments_count` regular installments and may add installment number `0` for a positive down payment.
- An installment may receive zero or many payment transactions, allowing partial payments.
- Each payment row stores foreign keys to the installment, plan, and lead. The API derives these IDs from the selected installment and plan. The schema does **not** define a composite foreign key that independently guarantees all three IDs form the same hierarchy.
- Payment idempotency records belong to a user and are separate from the payment ledger; they preserve the response for a retried request.

Editable Mermaid source:

```mermaid
erDiagram
    USERS ||--o{ LEADS : owns
    USERS ||--o{ INSTALLMENT_PLANS : assigned_owner
    USERS ||--o{ PAYMENT_IDEMPOTENCY : creates_keys
    LEADS ||--o| INSTALLMENT_PLANS : may_have_one
    LEADS ||--o{ PAYMENTS : payment_lead_fk
    INSTALLMENT_PLANS ||--o{ INSTALLMENTS : schedules
    INSTALLMENT_PLANS ||--o{ PAYMENTS : payment_plan_fk
    INSTALLMENTS ||--o{ PAYMENTS : receives
```

### Figure 3. Payment-collection workflow

![EstateIQ payment collection workflow](diagrams/estateiq_payment_workflow.png)

1. The API confirms the lead is visible to the current user and eligible for a plan.
2. One write transaction creates the plan and schedule; number `0` is the optional down-payment row, and regular rows are numbered `1` through `installments_count`.
3. A payment request supplies an installment ID and an `Idempotency-Key`. Under `BEGIN IMMEDIATE`, the API checks for a previous key, validates the outstanding balance, updates installment/plan state, inserts the payment and activity, stores the original response, then commits.
4. An identical retry returns the stored response without adding another payment. Reusing the key with a different normalized payload is rejected.

## 3. Relationship and cardinality reference

“Parent” means the referenced table; “child” means the table containing the foreign key.

| Parent → child | Cardinality | Foreign-key column | SQL delete behavior | Interpretation / additional rule |
|---|---|---|---|---|
| `users` → `sessions` | 1 to 0..N | `sessions.user_id` | `ON DELETE CASCADE` | A user may have multiple sessions; deleting the user removes those sessions. |
| `users` → `leads` | 1 to 0..N | `leads.agent_id` | `ON DELETE RESTRICT` | Every lead has one assigned owner; the API restricts assignment to an active agent for admin-created assignments. |
| `users` → `followups` | 1 to 0..N | `followups.agent_id` | `ON DELETE RESTRICT` | Follow-ups retain an assigned owner; reassignment updates this owner to match the lead. |
| `users` → `activities` | 1 to 0..N | `activities.agent_id` | `ON DELETE SET NULL` | Actor is optional history; deleting a user preserves the event but clears the actor reference. |
| `users` → `installment_plans` | 1 to 0..N | `installment_plans.agent_id` | `ON DELETE RESTRICT` | Plans carry a current owner; reassignment updates the plan owner. |
| `users` → `payment_idempotency` | 1 to 0..N | `payment_idempotency.user_id` | `ON DELETE CASCADE` | Idempotency keys are unique per user; composite PK is `(user_id, idempotency_key)`. |
| `leads` → `followups` | 1 to 0..N | `followups.lead_id` | `ON DELETE CASCADE` | Deleting a deletable lead removes its follow-ups. |
| `leads` → `activities` | 1 to 0..N; activity FK nullable | `activities.lead_id` | `ON DELETE CASCADE` | Lead activity history is removed if a lead without financial history is deleted. |
| `leads` → `installment_plans` | 1 to 0..1 | `installment_plans.lead_id` | `ON DELETE CASCADE` at FK level | `UNIQUE(lead_id)` enforces at most one plan. The trigger blocks lead deletion while any plan exists. |
| `installment_plans` → `installments` | 1 to 1..61 in normal API creation | `installments.plan_id` | `ON DELETE CASCADE` | One row per regular installment; an optional additional number-0 down-payment row is included. `(plan_id, number)` is unique. |
| `installment_plans` → `payments` | 1 to 0..N | `payments.plan_id` | `ON DELETE CASCADE` | Payment row carries a direct plan FK as well as its installment FK. |
| `installments` → `payments` | 1 to 0..N | `payments.installment_id` | `ON DELETE CASCADE` | Multiple payments support partial collection of one installment. |
| `leads` → `payments` | 1 to 0..N | `payments.lead_id` | `ON DELETE CASCADE` at FK level | Direct lead FK supports lead-scoped payment queries; ordinary lead deletion is guarded by the plan trigger. |
| `auth_rate_limits` | None | None | None | Fixed-window buckets are keyed by an HMAC-derived hash; no user row or raw IP is stored. |

### 3.1 Delete and ownership behavior

The SQL schema includes cascading foreign keys for child records, but it does not mean every parent is freely deletable. A `BEFORE DELETE ON leads` trigger named `prevent_lead_delete_with_installment_plan` raises an abort if a lead has a plan. The API also returns `409` before deletion, with a user-facing explanation. This protects the normal application path and the database path from erasing financial history.

Admin lead reassignment occurs in a write transaction. It changes `leads.agent_id`, the linked follow-up owner IDs, and the linked installment-plan owner ID together. Historical `activities.agent_id` is intentionally not rewritten: it records the actor at the time of the event. Startup repairs stale child-owner IDs from databases written by the older implementation.

## 4. Complete data dictionary

### 4.1 `users` — accounts and roles

| Column | SQLite type | Null / default | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | `TEXT` | NOT NULL | PK | Internal account identifier. |
| `name` | `TEXT` | NOT NULL | — | Display name. |
| `email` | `TEXT` | NOT NULL | UNIQUE, `COLLATE NOCASE` | Login email; uniqueness is case-insensitive. |
| `password_hash` | `TEXT` | NOT NULL | — | Salted PBKDF2-HMAC-SHA256 hash; raw password is not stored. |
| `role` | `TEXT` | NOT NULL | CHECK `admin` or `agent` | Authorization role. |
| `phone` | `TEXT` | NOT NULL, `''` | — | Contact phone. |
| `title` | `TEXT` | NOT NULL, `''` | — | Job title. |
| `active` | `INTEGER` | NOT NULL, `1` | CHECK `0` or `1` | Whether the account may be used. |
| `created_at` | `TEXT` | NOT NULL | — | Account creation timestamp. |

### 4.2 `sessions` — authenticated bearer sessions

| Column | SQLite type | Null / default | Key / constraint | Meaning |
|---|---|---|---|---|
| `token_hash` | `TEXT` | NOT NULL | PK | SHA-256 hash of the opaque bearer token. |
| `user_id` | `TEXT` | NOT NULL | FK → `users.id`, CASCADE | Session owner. |
| `created_at` | `TEXT` | NOT NULL | — | Creation timestamp. |
| `expires_at` | `TEXT` | NOT NULL | — | Expiry checked by the authentication decorator. Remembered sessions are capped at seven days; non-remembered sessions at 12 hours. |

### 4.3 `leads` — prospect and pipeline records

| Column | SQLite type | Null / default | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | `TEXT` | NOT NULL | PK | Lead identifier. |
| `name` | `TEXT` | NOT NULL | — | Prospect name. |
| `email` | `TEXT` | NOT NULL, `''` | — | Optional contact email; API requires email or phone. |
| `phone` | `TEXT` | NOT NULL, `''` | — | Optional contact phone; API requires phone or email. |
| `source` | `TEXT` | NOT NULL | API enum validation | Acquisition source. |
| `property_type` | `TEXT` | NOT NULL | API enum validation | `Apartment`, `House`, `Villa`, `Plot`, or `Commercial`. |
| `property_title` | `TEXT` | NOT NULL | — | Human-readable property/interest title. |
| `location` | `TEXT` | NOT NULL | — | Prospect's target location. |
| `budget_min` | `INTEGER` | NOT NULL, `0` | CHECK `>= 0` | Lower budget bound in PKR. |
| `budget_max` | `INTEGER` | NOT NULL | CHECK `> 0` | Upper budget bound in PKR. |
| `purpose` | `TEXT` | NOT NULL | API enum validation | `Buy`, `Invest`, or `Rent`. |
| `timeline` | `TEXT` | NOT NULL | API enum validation | `Immediate`, `1-3 Months`, `3-6 Months`, or `6+ Months`. |
| `status` | `TEXT` | NOT NULL | API enum validation | Pipeline stage. |
| `temperature` | `TEXT` | NOT NULL | CHECK `Hot`, `Warm`, or `Cold` | AI-score band. |
| `score` | `INTEGER` | NOT NULL | CHECK 0–100 | Integer lead score. |
| `probability` | `REAL` | NOT NULL | CHECK 0.0–1.0 | Baseline probability value. |
| `factors_json` | `TEXT` | NOT NULL, `'[]'` | — | JSON-encoded explanation factors. |
| `model_version` | `TEXT` | NOT NULL | — | Scorer/model identifier associated with the stored score. |
| `agent_id` | `TEXT` | NOT NULL | FK → `users.id`, RESTRICT | Current assigned sales-agent owner. |
| `notes` | `TEXT` | NOT NULL, `''` | — | Free-text prospect notes. |
| `created_at` | `TEXT` | NOT NULL | — | Lead creation timestamp. |
| `updated_at` | `TEXT` | NOT NULL | — | Last profile/feature update timestamp. |
| `last_contact_at` | `TEXT` | NULL | — | Timestamp of the last completed contact. |
| `followups_done` | `INTEGER` | NOT NULL, `0` | CHECK `>= 0` | Count used in lead follow-up history/scoring. |
| `preferred_channel` | `TEXT` | NOT NULL, `''` | — | Preferred contact channel (Phase 1; validated against `Call`/`Email`/`SMS`/`WhatsApp`). |
| `preferred_language` | `TEXT` | NOT NULL, `''` | — | Preferred language (`English`, `English/Urdu`, `Urdu`). |
| `do_not_contact` | `INTEGER` | NOT NULL, `0` | CHECK `0` or `1` | Hard opt-out flag; blocks new outbound communication records. Set by `OptedOut`/`Denied` consents, cleared by `Granted`. |
| `next_action` | `TEXT` | NOT NULL, `''` | — | Operator's next planned action for this lead. |
| `campaign_id` | `TEXT` | NULL | FK → `campaigns.id`, SET NULL | Optional marketing/campaign attribution. |
| `priority` | `TEXT` | NOT NULL, `Normal` | API enum validation | `Low`, `Normal`, `High`, `Urgent`. |
| `stage_entered_at` | `TEXT` | NULL | — | Timestamp of the last pipeline-stage entry; drives the SLA first-response check. |
| `last_outbound_at` | `TEXT` | NULL | — | Timestamp of the most recent QUALIFYING outbound contact: `Logged`/`Sent`/`Delivered`/`Read` communications or a completed follow-up (quick-log). Drafts/Failed never stamp it; recomputed from history on communication edit/delete. NULL = no qualifying outbound contact. |
| `last_inbound_at` | `TEXT` | NULL | — | Timestamp of the most recent inbound communication record. |

The API validates the remaining lead enums (including `status` against active `pipeline_stages`, `priority`, and `campaign_id`) and checks `budget_min <= budget_max`; most of those rules are not `CHECK` constraints in SQLite. A direct SQL writer must apply equivalent validation itself.

### 4.4 `followups` — reminders and completed contact tasks

| Column | SQLite type | Null / default | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | `TEXT` | NOT NULL | PK | Follow-up identifier. |
| `lead_id` | `TEXT` | NOT NULL | FK → `leads.id`, CASCADE | Lead being followed up. |
| `agent_id` | `TEXT` | NOT NULL | FK → `users.id`, RESTRICT | Current assigned owner; API requires it to match the current lead owner. |
| `type` | `TEXT` | NOT NULL | API enum validation | `Call`, `WhatsApp`, `Email`, `Meeting`, or `Site Visit`. |
| `due_at` | `TEXT` | NOT NULL | — | Due timestamp. |
| `status` | `TEXT` | NOT NULL | CHECK `Pending` or `Completed` | Follow-up state. |
| `completed_at` | `TEXT` | NULL | — | Completion timestamp. |
| `outcome` | `TEXT` | NOT NULL, `''` | — | Result of the completed contact. |
| `notes` | `TEXT` | NOT NULL, `''` | — | Reminder/contact notes. |
| `created_at` | `TEXT` | NOT NULL | — | Creation timestamp. |

### 4.5 `activities` — event and audit history

| Column | SQLite type | Null / default | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | `TEXT` | NOT NULL | PK | Activity identifier. |
| `lead_id` | `TEXT` | NULL | FK → `leads.id`, CASCADE | Optional associated lead. |
| `agent_id` | `TEXT` | NULL | FK → `users.id`, SET NULL | Optional historical actor; remains null if the user is deleted. |
| `type` | `TEXT` | NOT NULL | — | Event category, e.g. `lead_created`, `stage_changed`, `followup_completed`, `payment_received`. |
| `text` | `TEXT` | NOT NULL | — | Human-readable event description. |
| `at` | `TEXT` | NOT NULL | — | Event timestamp. |

### 4.6 `installment_plans` — contract payment plans

| Column | SQLite type | Null / default | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | `TEXT` | NOT NULL | PK | Plan identifier. |
| `lead_id` | `TEXT` | NOT NULL | UNIQUE FK → `leads.id`, CASCADE | The lead for this plan; uniqueness allows at most one plan per lead. |
| `agent_id` | `TEXT` | NOT NULL | FK → `users.id`, RESTRICT | Current owner; updated on lead reassignment. |
| `property_title` | `TEXT` | NOT NULL | — | Property-title snapshot copied from the lead at creation. |
| `total_amount` | `INTEGER` | NOT NULL | CHECK `> 0` | Total contract amount in PKR. |
| `down_payment` | `INTEGER` | NOT NULL, `0` | CHECK `>= 0` and `< total_amount` | Initial payment amount in PKR. |
| `installments_count` | `INTEGER` | NOT NULL | CHECK 1–60 | Number of regular installment rows. |
| `frequency` | `TEXT` | NOT NULL | CHECK `Monthly` or `Quarterly` | Interval between regular installments. |
| `start_date` | `TEXT` | NOT NULL | — | First due date (`YYYY-MM-DD`). |
| `status` | `TEXT` | NOT NULL | CHECK `Active` or `Completed` | Plan collection state. |
| `created_at` | `TEXT` | NOT NULL | — | Plan creation timestamp. |

The API permits creation only when a lead is in `Qualified`, `Site Visit`, `Negotiation`, or `Closed Won`. This eligibility rule is enforced in Python, not by a SQL `CHECK` constraint.

### 4.7 `installments` — scheduled dues

| Column | SQLite type | Null / default | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | `TEXT` | NOT NULL | PK | Installment identifier. |
| `plan_id` | `TEXT` | NOT NULL | FK → `installment_plans.id`, CASCADE | Parent plan. |
| `number` | `INTEGER` | NOT NULL | CHECK `>= 0`; UNIQUE with `plan_id` | `0` is the optional down-payment row; regular rows start at `1`. |
| `due_date` | `TEXT` | NOT NULL | — | Due date (`YYYY-MM-DD`). |
| `amount` | `INTEGER` | NOT NULL | CHECK `> 0` | Scheduled amount in PKR. |
| `paid_amount` | `INTEGER` | NOT NULL, `0` | CHECK `>= 0` and `<= amount` | Total collected for this installment so far. |
| `status` | `TEXT` | NOT NULL | CHECK `Pending`, `Partial`, or `Paid` | Collection state. |
| `paid_date` | `TEXT` | NULL | — | Last full-payment date, when set. |

Unique constraint: `(plan_id, number)` prevents duplicate schedule numbers within the same plan.

### 4.8 `payments` — payment ledger

| Column | SQLite type | Null / default | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | `TEXT` | NOT NULL | PK | Payment transaction identifier. |
| `installment_id` | `TEXT` | NOT NULL | FK → `installments.id`, CASCADE | Installment receiving the transaction. |
| `plan_id` | `TEXT` | NOT NULL | FK → `installment_plans.id`, CASCADE | Plan associated with the transaction. |
| `lead_id` | `TEXT` | NOT NULL | FK → `leads.id`, CASCADE | Lead associated with the transaction. |
| `amount` | `INTEGER` | NOT NULL | CHECK `> 0` | Amount received in PKR. |
| `date` | `TEXT` | NOT NULL | — | Pakistan-local payment date (`YYYY-MM-DD`). |
| `method` | `TEXT` | NOT NULL | API enum validation | `Bank Transfer`, `Cash`, `Card`, or `Cheque`. |
| `reference` | `TEXT` | NOT NULL, `''` | — | Optional transaction/bank reference. |
| `receipt_no` | `TEXT` | NOT NULL | UNIQUE | Human-readable unique receipt number. |
| `created_at` | `TEXT` | NOT NULL | — | Transaction creation timestamp. |

Each `payments` record is a separate transaction. The corresponding installment's `paid_amount` is increased by the transaction amount. A partial transaction leaves the installment in `Partial`; a fully collected balance changes it to `Paid`.

### 4.9 `payment_idempotency` — safe payment retries

| Column | SQLite type | Null / default | Key / constraint | Meaning |
|---|---|---|---|---|
| `user_id` | `TEXT` | NOT NULL | FK → `users.id`, CASCADE; composite PK | Authenticated user who submitted the request. |
| `idempotency_key` | `TEXT` | NOT NULL | Composite PK with `user_id` | Client retry key; unique per user. |
| `request_hash` | `TEXT` | NOT NULL | — | SHA-256 hash of the normalized payment request. |
| `response_json` | `TEXT` | NOT NULL | — | Original payment/plan/installment response for a matching retry. |
| `created_at` | `TEXT` | NOT NULL | — | Idempotency-record creation timestamp. |

Composite primary key: `(user_id, idempotency_key)`. For an identical retry, the backend returns the stored response. Reusing the same key for a different request returns a conflict. The idempotency record is inserted in the same database transaction as the payment and balance update.

### 4.10 `auth_rate_limits` — public authentication throttling

| Column | SQLite type | Null / default | Key / constraint | Meaning |
|---|---|---|---|---|
| `key_hash` | `TEXT` | NOT NULL | PK | HMAC-SHA256 pseudonym for an authentication-route scope and client address. |
| `window_started` | `INTEGER` | NOT NULL | Indexed | UTC Unix timestamp when the fixed-window bucket began. |
| `request_count` | `INTEGER` | NOT NULL | CHECK `>= 1` | Requests counted in the current bucket. |

The table intentionally has no user foreign key. Raw client addresses and credentials are not stored in it. Expired rows are pruned during authentication requests.

### 4.11 `pipeline_stages` — configurable pipeline (Phase 1, schema version 2)

| Column | SQLite type | Null / default | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | `TEXT` | NOT NULL | PK | Stage identifier (`stage_…`). |
| `name` | `TEXT` | NOT NULL | UNIQUE (case-insensitive) | Stage name; also the allowed value of `leads.status` while active. |
| `position` | `INTEGER` | NOT NULL, `0` | Indexed | Pipeline order (1-based). |
| `color` | `TEXT` | NOT NULL, `''` | — | UI accent color (hex). |
| `is_won` | `INTEGER` | NOT NULL, `0` | CHECK `0` or `1` | Marks the Closed-Won-style stage. |
| `is_lost` | `INTEGER` | NOT NULL, `0` | CHECK `0` or `1` | Marks the Closed-Lost-style stage. |
| `is_active` | `INTEGER` | NOT NULL, `1` | CHECK `0` or `1` | Inactive stages stay listed but are not assignable; the API refuses to deactivate/delete a stage that still holds leads or is the last stage. |
| `created_at`, `updated_at` | `TEXT` | NOT NULL | — | Timestamps. |

Migration v2 seeds the eight original stages (`New` → `Closed Lost`). Renaming a stage rewrites `leads.status` for leads in it.

### 4.12 `contact_consents` — consent history and opt-out audit

| Column | SQLite type | Null / default | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | `TEXT` | NOT NULL | PK | Consent record (`consent_…`). |
| `lead_id` | `TEXT` | NOT NULL | FK → `leads.id`, CASCADE | Lead the consent belongs to. |
| `channel` | `TEXT` | NOT NULL | Indexed | `WhatsApp`, `SMS`, `Email`, `Call`. |
| `status` | `TEXT` | NOT NULL | Indexed | `Granted`, `Denied`, `OptedOut`, `Unknown`. |
| `source` | `TEXT` | NOT NULL, `''` | — | Where the consent was captured (e.g. `Call`). |
| `recorded_by` | `TEXT` | NOT NULL | FK → `users.id`, RESTRICT | User who recorded it. |
| `recorded_at` | `TEXT` | NOT NULL | — | Record timestamp. |
| `notes` | `TEXT` | NOT NULL, `''` | — | Optional context. |

The API treats the latest record per lead+channel as authoritative: `OptedOut`/`Denied` sets `leads.do_not_contact`; a later `Granted` clears it.

### 4.13 `communications` — unified timeline and provider messages

| Column | SQLite type | Null / default | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | `TEXT` | NOT NULL | PK | Communication record (`comm_…`). |
| `lead_id` | `TEXT` | NOT NULL | FK → `leads.id`, CASCADE, indexed | Associated lead. |
| `agent_id` | `TEXT` | NULL | FK → `users.id`, SET NULL | Actor or assigned agent. |
| `channel` | `TEXT` | NOT NULL | — | `Call`, `WhatsApp`, `SMS`, `Email`, `Meeting`, `Note`. |
| `direction` | `TEXT` | NOT NULL | — | `Outbound`, `Inbound`, `Internal`. |
| `status` | `TEXT` | NOT NULL | — | `Logged`, `Draft`, `Sent`, `Delivered`, `Read`, `Failed`, `Received`. |
| `subject`, `body` | `TEXT` | NOT NULL, `''` | — | Optional subject and content. |
| `outcome` | `TEXT` | NOT NULL, `''` | — | Optional call outcome. |
| `provider`, `provider_message_id` | `TEXT` | NOT NULL, empty string | Unique pair for nonempty IDs | Provider and external message identifier. |
| `queued_at` | `TEXT` | NULL | — | UTC timestamp of the outbound claim. |
| `occurred_at` | `TEXT` | NOT NULL | — | When the interaction happened (defaults to now). |
| `created_at`, `updated_at` | `TEXT` | NOT NULL | — | Record timestamps. |

Schema v8 adds `voice_calls` linked to the lead, agent and communication. The table keeps the reviewed phone numbers, consent reference, request ID, Twilio parent and child identifiers, progress and duration. Partial unique indexes prevent concurrent open calls for a lead or agent. Only connected calls contribute to contact clocks.

Schema v7 adds `call_sessions` linked to a lead, consent and outbound communication. The unique request key prevents retries from creating extra calls. A partial unique index limits active sessions to one per lead. The transcript is JSON text. Simulation records and reviewed summaries persist with CRM history until demo reset or database removal. No audio is stored. A separate retention policy is required for live transcripts.

Schema v6 adds `property_excerpts` with source, text, approving user and timestamp. `appointments` stores UTC intervals, status, revision, outcome and an optional property link. Ownership follows the lead. `agent_blocks` stores personal unavailability. Booking and rescheduling check conflicts inside a write transaction.

Schema v5 adds `customer_facts` with a partial unique index for the current value of each lead field. Source edits and deletions retire linked facts. `lead_events` stores work for new leads, inventory changes, matching properties and overdue follow-ups. `lead_event_runs` records processing attempts. The worker retries failed events up to three attempts. Message reviews and lead events store the selected action and snooze expiry.

Schema v4 adds `message_reviews` keyed by communication ID. New inbound text records enter the queue through a trigger. Source edits increment the revision and reset the current review. The reviewer, decision time and optional task link are saved atomically. Deleting a source removes its review. Existing messages enter the queue only when edited.

Schema v3 adds the three provider fields through the atomic startup migration. A claimed Draft with a non-null queued_at serializes as Queued until acceptance or failure. The partial unique index idx_communications_provider_id deduplicates provider callbacks. Provider history prevents deleting the associated lead.

Phase 3 uses the existing activities table for `ai_reply_suggested` events. Each event records the operator, lead, source, channel and original communication ID. Suggested text stays in the composer until the operator saves a draft.

### 4.14 `tasks` — general tasks (separate from `followups`)

| Column | SQLite type | Null / default | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | `TEXT` | NOT NULL | PK | Task identifier (`task_…`). |
| `lead_id` | `TEXT` | NOT NULL | FK → `leads.id`, CASCADE, indexed | Associated lead. |
| `agent_id` | `TEXT` | NOT NULL | FK → `users.id`, RESTRICT, indexed | Current owner; transfers follow lead reassignment. |
| `title` | `TEXT` | NOT NULL | — | Task title. |
| `type` | `TEXT` | NOT NULL, `General` | — | `Call`, `WhatsApp`, `SMS`, `Email`, `Meeting`, `Site Visit`, `Document`, `Escalation`, `General`. |
| `priority` | `TEXT` | NOT NULL, `Normal` | — | `Low`, `Normal`, `High`, `Urgent`. |
| `status` | `TEXT` | NOT NULL, `Pending` | Indexed | `Pending`, `InProgress`, `Completed`, `Cancelled`, `Overdue` (derived by sync). |
| `due_at` | `TEXT` | NOT NULL | Indexed | Due timestamp (UTC); required on create (`POST /api/tasks` rejects a missing/invalid `dueAt` with 400) and preserved by partial updates. |
| `completed_at` | `TEXT` | NULL | — | Completion timestamp. |
| `notes` | `TEXT` | NOT NULL, `''` | — | Optional notes. |
| `created_at`, `updated_at` | `TEXT` | NOT NULL | — | Record timestamps. |

Follow-ups remain the lead-conversion reminder model with outcomes; tasks are the general CRM to-do list with priorities and escalation.

### 4.15 `tags` and 4.16 `lead_tags`

`tags` (`id`, `name` UNIQUE case-insensitive, `color`, `created_by` FK, `created_at`) are shared labels. `lead_tags` (`lead_id` FK CASCADE, `tag_id` FK CASCADE, `created_by` FK RESTRICT, `created_at`, PK `(lead_id, tag_id)`) attaches them many-to-many; deleting a tag cascades its assignments.

### 4.17 `campaigns`

| Column | SQLite type | Null / default | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | `TEXT` | NOT NULL | PK | Campaign identifier (`camp_…`). |
| `name` | `TEXT` | NOT NULL | UNIQUE (case-insensitive) | Campaign name. |
| `source` | `TEXT` | NOT NULL, `''` | — | Acquisition source attribution (optional). |
| `status` | `TEXT` | NOT NULL, `Active` | — | `Active`, `Paused`, `Completed`. |
| `notes` | `TEXT` | NOT NULL, `''` | — | Optional notes. |
| `created_by`, `created_at`, `updated_at` | `TEXT` | NOT NULL | FK / — | Admin owner and timestamps. |

Leads reference campaigns through `leads.campaign_id` (SET NULL).

### 4.18 `automation_rules` and 4.19 `automation_runs` (stored, not executed)

`automation_rules`: `id` (`rule_…`), `name`, `trigger_type`, `condition_json` (JSON text), `action_json` (JSON text, NOT NULL), `is_active`, `created_by` FK, `created_at`, `updated_at`. Effective execution requires the server switch, an active rule and a supported configuration.

`automation_runs`: `id` (`run_…`), `rule_id` FK SET NULL, `lead_id` FK CASCADE, `status`, `detail`, `created_at`. Active evaluations write one audit record in the event transaction. Phase 5.2 timers use deterministic run IDs for due incidents. The audit record and its action commit together. Repeated polls and ineligible leads do not add timer rows.

### 4.20 Phase 5.3 controlled automatic messaging (schema v12)

- `message_templates`: approved outbound templates (`id` `tpl_…`, unique case-insensitive `name`, `channel` in `WhatsApp/SMS/Email`, `subject`, `body`, `is_approved`, `created_by`, timestamps). Starter templates default to unapproved (`is_approved=0`).
- `auto_message_settings`: singleton policy row (`id='default'`, `kill_switch` default `1`, `mode` default `'approval'`, `quiet_start_hour` default `21`, `quiet_end_hour` default `8`, `timezone` default `'Asia/Karachi'`, `daily_limit` default `50`, `per_lead_daily_limit` default `2`, `updated_by`, `updated_at`).
- `auto_message_queue`: durable idempotent outbound queue (`id` `amsg_…`, unique `dedupe_key`, `rule_id`, `lead_id`, `agent_id`, `template_id`, `channel`, `mode`, `subject`, `body`, `communication_id`, `status` in `PendingApproval/Queued/Deferred/Processing/Sent/Cancelled/NeedsReconciliation/Failed`, `reason`, `scheduled_at`, `claimed_by`, `claimed_at`, `attempts`, `next_action_json`, timestamps). Indexes: `idx_auto_queue_status_sched`, `idx_auto_queue_lead`.

### 4.21 Phase 5.4 multi-step lead nurturing (schema v13)

- `nurture_sequences`: sequence definitions (`id` `seq_…`, unique case-insensitive `name`, `description`, optional `campaign_id`, `status` in `Active/Paused/Archived`, `stop_on_reply`, `max_retries`, `retry_delay_minutes`, `created_by`, timestamps). Starter 14-day sequence seeds as `Paused`.
- `nurture_steps`: ordered steps (`id` `step_…`, `sequence_id`, unique `(sequence_id, step_order)`, `delay_hours`, `action_type` in `send_message/check_response/create_followup/recommend_properties/create_task/escalate/notify/move_to_nurture`, `channel`, `template_id`, `title`, `body`, `config_json`, `branch_condition` in `''/interested/not_interested/pending`, timestamps).
- `nurture_enrollments`: durable per-lead state (`id` `enr_…`, `sequence_id`, `lead_id`, `agent_id`, `status` in `Active/Paused/Completed/Exited/Cancelled`, `exit_reason`, `current_step_order`, `next_step_order`, `next_due_at`, `last_step_at`, `retry_count`, `enrolled_at`, `updated_at`). Partial unique index `idx_nurture_active_lead` prevents overlapping active/paused enrollments.
- `nurture_step_runs`: durable audit trail (`id` `srun_…`, `enrollment_id`, `sequence_id`, `step_id`, `step_order`, `lead_id`, `status` in `Executed/Skipped/Failed/Retrying`, `attempt`, `detail`, `executed_at`). Partial unique index `idx_nurture_step_done` prevents duplicate execution of completed/skipped steps across restarts.

### 4.20 `sla_policies`

| Column | SQLite type | Null / default | Key / constraint | Meaning |
|---|---|---|---|---|
| `id` | `TEXT` | NOT NULL | PK | Policy identifier (`sla_…`). |
| `name` | `TEXT` | NOT NULL | UNIQUE (case-insensitive) | Policy name. |
| `first_response_hours` | `INTEGER` | NOT NULL, `24` | CHECK 1–720 | Hours allowed before a stage entry without outbound contact raises an SLA notification. |
| `followup_overdue_hours` | `INTEGER` | NOT NULL, `24` | CHECK 1–720 | Hours past a task's due time before admin escalation. |
| `escalate_to_admin` | `INTEGER` | NOT NULL, `1` | CHECK `0` or `1` | Whether breaches also notify administrators. |
| `is_active` | `INTEGER` | NOT NULL, `1` | CHECK `0` or `1` | Exactly one policy drives the sync rules. |
| `created_at`, `updated_at` | `TEXT` | NOT NULL | — | Timestamps. |

The default policy (`Default SLA`, 24 h / 24 h) is seeded by migration v2.

## 5. Domain rules and validation

SQLite enforces the constraints written in DDL. The API adds rules that are intentionally not duplicated as SQL `CHECK` constraints.

| Domain | API rule / allowed values |
|---|---|
| User role | Only `admin` or `agent`; public registration always creates an `agent`. |
| Lead source | `Property Portal`, `Website`, `Referral`, `Walk-in`, `Social Media`, `Billboard`, `Cold Call`. |
| Property type | `Apartment`, `House`, `Villa`, `Plot`, `Commercial`. |
| Lead purpose | `Buy`, `Invest`, `Rent`. |
| Lead timeline | `Immediate`, `1-3 Months`, `3-6 Months`, `6+ Months`. |
| Lead stage | Must match an active row in `pipeline_stages` (seeded: `New`, `Contacted`, `Qualified`, `Site Visit`, `Negotiation`, `Booking`, `Closed Won`, `Closed Lost`). |
| Lead priority | `Low`, `Normal`, `High`, `Urgent`. |
| Task type / priority / status | `Call`, `WhatsApp`, `SMS`, `Email`, `Meeting`, `Site Visit`, `Document`, `Escalation`, `General` / `Low`, `Normal`, `High`, `Urgent` / `Pending`, `InProgress`, `Completed`, `Cancelled`, `Overdue`. |
| Communication channel / direction / status | `Call`, `WhatsApp`, `SMS`, `Email`, `Meeting`, `Note` / `Outbound`, `Inbound`, `Internal` / `Logged`, `Draft`, `Sent`, `Delivered`, `Read`, `Failed`, `Received`. Outbound-only statuses: `Draft`, `Sent`, `Delivered`, `Read`; inbound-only: `Received`. |
| Consent status | `Granted`, `Denied`, `OptedOut`, `Unknown` for `WhatsApp`, `SMS`, `Email`, `Call`. `OptedOut`/`Denied` set `do_not_contact`; `Granted` clears it. |
| Outbound communication guard | New outbound records are rejected while `do_not_contact = 1`; `Sent`/`Delivered`/`Read` require the latest per-channel consent to be `Granted`. Phase 2 checks both conditions when claiming a draft. |
| Automation execution | Phase 5.1 runs internal actions when enabled. Previews leave the audit table unchanged. |
| Plan eligibility | `Qualified`, `Site Visit`, `Negotiation`, or `Closed Won`. |
| Follow-up type | `Call`, `WhatsApp`, `Email`, `Meeting`, `Site Visit`. |
| Payment method | `Bank Transfer`, `Cash`, `Card`, `Cheque`. |
| Plan frequency | `Monthly` or `Quarterly`. |
| Lead contact | At least one of email or phone must be present. |
| Lead budgets | Whole PKR integers; `budget_min >= 0`, `budget_max > 0`, and minimum cannot exceed maximum. |
| Payment amount | Positive whole PKR amount, cannot exceed the remaining balance of the installment. |
| Follow-up owner | Must match the lead's current assigned owner. |

A database user writing directly with SQL must implement the API-level validation too; foreign keys and SQL checks cannot enforce every business rule in this table.

## 6. Indexes, uniqueness, and trigger

| Object | Definition | Purpose / effect |
|---|---|---|
| `idx_leads_agent_created` | `leads(agent_id, created_at DESC)` | Supports agent-scoped, newest-first lead lists. |
| `idx_followups_agent_due` | `followups(agent_id, due_at)` | Supports assigned-agent reminder queues. |
| `idx_activities_lead_at` | `activities(lead_id, at DESC)` | Supports newest-first lead activity history. |
| `idx_payments_lead_date` | `payments(lead_id, date DESC)` | Supports lead payment history. |
| `idx_auth_rate_limits_window` | `auth_rate_limits(window_started)` | Helps prune expired rate-limit buckets. |
| `UNIQUE users.email` | Case-insensitive unique email | Prevents duplicate account emails with different casing. |
| `UNIQUE installment_plans.lead_id` | One plan per lead | Enforces 1-to-0/1 lead-plan relationship. |
| `UNIQUE installments(plan_id, number)` | One row per schedule number per plan | Prevents duplicate installment numbers. |
| `UNIQUE payments.receipt_no` | Unique receipt number | Prevents duplicate receipt identifiers. |
| `PRIMARY KEY payment_idempotency(user_id, idempotency_key)` | Per-user retry-key uniqueness | Prevents the same user/key from recording a second payment. |
| `prevent_lead_delete_with_installment_plan` | `BEFORE DELETE ON leads` trigger | Raises `ABORT` if the lead has an installment plan. |

**Implementation note:** `seed_demo_data()` also creates `idx_payments_agent_date` on `(lead_id, date DESC)`. It duplicates the column order of `idx_payments_lead_date` in the current implementation; the duplicate index can be removed in a future cleanup/migration if verified safe.

## 7. Transactions and common database workflows

### 7.1 Lead creation

1. The API validates the input and determines the owner (`agent_id`).
2. It inserts the lead, calculates the current deterministic score, updates score/temperature/factors/model version, and records a `lead_created` activity.
3. The write is committed so the lead and its creation event become visible together.

### 7.2 Lead reassignment

1. The admin-only update starts `BEGIN IMMEDIATE` and rechecks the lead under the write lock.
2. The API changes `leads.agent_id` and updates linked `followups.agent_id` and `installment_plans.agent_id`.
3. A `lead_reassigned` activity is recorded with the admin as actor. Older activity actors remain unchanged.
4. Commit applies the owner transfer atomically; the former agent then loses API access to that lead's children.

### 7.3 Plan and schedule creation

1. The API verifies owner visibility, lead-stage eligibility, one-plan-per-lead uniqueness, money/count/frequency/date values, and the down-payment bound.
2. It inserts the plan and schedule in one transaction. If a positive down payment exists, schedule row `0` is created. Regular rows are `1..installments_count`.
3. The remaining financed amount is divided across regular rows using integer arithmetic; the final row absorbs any rounding remainder.
4. A `plan_created` event is written before commit.

### 7.4 Payment recording and retry protection

1. The client submits the installment ID, amount, payment method, optional reference, and a valid `Idempotency-Key` header.
2. The route normalizes request data and starts `BEGIN IMMEDIATE` to serialize balance checks.
3. If a matching user/key record exists, a matching request hash replays its response after a fresh ownership check; a different hash returns `409`.
4. For a new request, the API checks visible ownership and remaining balance, updates the installment's `paid_amount` and state, inserts the payment and activity, and updates plan state if every installment is paid.
5. It stores the request hash and response JSON in `payment_idempotency` before commit. A successful first request returns `201`; a matching retry returns `200` and `Idempotent-Replay: true`.

## 8. Design evaluation

### 8.1 Strengths

- The core CRM entities are separated into accounts, leads, reminders, events, plans, schedule rows, and transactions, rather than storing every concept in one table.
- Foreign keys protect references, `UNIQUE` rules enforce one plan per lead and unique schedule/receipt/idempotency identifiers, and `CHECK` constraints protect key numeric/state domains.
- Money is stored as integer PKR, preventing floating-point representation errors in financial arithmetic.
- Transaction boundaries protect related writes such as payment balance updates and idempotency storage.
- Historical activity actor identity is preserved during reassignment; current ownership and historical authorship are treated as different concepts.

### 8.2 Limitations / future improvements

1. **Payment hierarchy constraint:** `payments` has three separate FKs. SQLite does not verify that `installment_id`, `plan_id`, and `lead_id` refer to the same hierarchy. The API derives them consistently, but a composite key/FK or trigger could provide stronger protection for direct SQL writers.
2. **API-only enum rules:** Several values such as lead source, status, payment method, and follow-up type are checked in Python but not by SQL `CHECK` constraints. Adding SQL checks or lookup tables would protect imports and other writers.
3. **Denormalized owner fields:** `agent_id` is duplicated in follow-ups and plans to support authorization and filtering. The API updates them atomically and startup repairs stale values, but a future migration could evaluate deriving current ownership through the lead join or enforcing it with triggers.
4. **JSON-in-TEXT fields:** `factors_json` and `response_json` are useful for flexible snapshots but are not relationally queryable in the same way as normalized columns. Validate JSON at the boundary and retain versioning if the payload shape changes.
5. **Seed index duplication:** `idx_payments_agent_date` duplicates `idx_payments_lead_date` by column order; remove redundant storage after testing and migration planning.
6. **Schema migration:** startup has versioned, atomic, concurrency-safe additive migrations (`schema_migrations`, `SCHEMA_VERSION`, `ensure_column`, `BEGIN IMMEDIATE`). Changed-column conversions, removals, and production backfills are not inferred; production should use reviewed versioned migration files and backups.
7. **Scale and analytics:** API lists support optional pagination, but dashboard/analytics calculations still aggregate data in the browser; dedicated aggregate queries may be preferable as data volume grows.
8. **Production deployment:** the default Flask development server and demo credentials are for the FYP prototype. Production requires deployment review, backups, access/session hardening, trusted proxy configuration, monitoring, and appropriate infrastructure.

## 9. Security, privacy, and data-use notes

- Passwords are stored as salted PBKDF2-HMAC-SHA256 hashes; session tokens are stored as SHA-256 hashes. API responses omit password hashes.
- Login and registration requests are throttled with configurable SQLite-backed fixed windows. The rate-limit table stores HMAC-derived keys, not raw IP addresses.
- Ownership and role checks run on the server. Client-side filtering is not treated as an authorization boundary.
- The included demo accounts and lead records are synthetic. Do not enter real client, contact, or financial data into an unreviewed FYP prototype.
- Do not claim trained-model performance from the current deterministic baseline or synthetic seed data.
- Back up the SQLite database before manual maintenance or schema changes. Do not expose the SQLite file through the static frontend server.

## 10. Conclusion

The current EstateIQ database contains all implemented tables organized around user identity, property inventory and matching, sales leads, Deal/Booking, activities, notifications, financial collection, and schema migration tracking. The design uses relational constraints for essential ownership and ledger references while delegating several business rules to the Flask application. The one-plan-per-lead rule, per-installment schedule uniqueness, unique receipts, transaction-level payment idempotency, and lead deletion guard address important financial and data-integrity risks. For a classroom prototype, the schema provides a clear foundation and supports the main CRM workflows. For production use, the documented limitations—especially schema migrations, API-only domain validation, cross-row payment consistency, session/deployment security, backups, and scalable analytics—should be addressed before real records are used.

## References (project implementation)

1. `backend/db.py` — canonical SQLite DDL (`SCHEMA`), connection setup (`get_db`/`close_db`), and atomic versioned migrations (`initialize_database`/`ensure_column`).  
2. `backend/app.py` — app factory, validators, serializers, and core routes; endpoint groups are registered from `backend/auth_routes.py`, `backend/payment_routes.py`, `backend/crm_routes.py`, `backend/property_routes.py`, `backend/team_routes.py`, and `backend/public_routes.py`.
3. `backend/seed.py` — synthetic account/lead/follow-up/activity/payment seed generator.
4. `backend/scoring.py` — current deterministic baseline scorer and metrics response.
5. `docs/API_CONTRACT.md` — request/response contract and API behavior.
6. `docs/BACKEND_REFERENCE.md` — backend-oriented function and route reference.

## Appendix A — Complete current SQL schema

The following DDL is the schema version 3 snapshot. For the current schema including version 8 voice calls, see `SCHEMA` in `backend/db.py`. The `schema_migrations` bookkeeping table and additive `ensure_column` migration steps are created by `initialize_database()` in code. Python-level enum and workflow validation is described in Sections 5–7 and is not implied to be part of this SQL listing.

```sql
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
    provider TEXT NOT NULL DEFAULT '',
    provider_message_id TEXT NOT NULL DEFAULT '',
    queued_at TEXT,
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
-- Phase 5.5 (schema v14): workflows, workflow_versions, workflow_runs
CREATE INDEX IF NOT EXISTS idx_workflow_runs_wf ON workflow_runs(workflow_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_workflow_runs_lead ON workflow_runs(lead_id, created_at DESC);
-- Phase 5.6 (schema v15): scheduling_requests, appointment_reminders, calendar_sync_events
CREATE INDEX IF NOT EXISTS idx_sched_req_lead ON scheduling_requests(lead_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_sched_req_status ON scheduling_requests(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_appt_reminders_due ON appointment_reminders(status, remind_at);
CREATE INDEX IF NOT EXISTS idx_calendar_sync_appt ON calendar_sync_events(appointment_id, created_at DESC);
-- Phase 5.7 (schema v16): routing_policies, agent_routing_profiles, routing_decisions, routing_review_queue
CREATE INDEX IF NOT EXISTS idx_routing_decisions_lead ON routing_decisions(lead_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_routing_decisions_status ON routing_decisions(decision, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_routing_review_status ON routing_review_queue(status, created_at DESC);
-- Phase 5.8 (schema v17): automation_controls, automation_traces, provider_health, ai_usage_ledger, retry_queue, automation_alerts
CREATE INDEX IF NOT EXISTS idx_auto_traces_trace ON automation_traces(trace_id, created_at);
CREATE INDEX IF NOT EXISTS idx_auto_traces_sub ON automation_traces(subsystem, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_ai_usage_created ON ai_usage_ledger(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_retry_queue_due ON retry_queue(status, next_retry_at);
CREATE INDEX IF NOT EXISTS idx_auto_alerts_open ON automation_alerts(acknowledged_at, created_at DESC);
-- Schema v18 (PR #7 review fixes): auto_message_queue.workflow_id, auto_message_queue.recipient, appointment_reminders status CHECK includes 'Queued', and scheduled_workflow_actions
CREATE INDEX IF NOT EXISTS idx_sched_wf_actions_due ON scheduled_workflow_actions(status, due_at);
CREATE TRIGGER IF NOT EXISTS prevent_lead_delete_with_installment_plan
BEFORE DELETE ON leads
WHEN EXISTS (SELECT 1 FROM installment_plans WHERE lead_id=OLD.id)
BEGIN
    SELECT RAISE(ABORT, 'Lead has an installment plan and cannot be deleted.');
END;
```

## Appendix B — Example relationship summary

```text
users (1) ──── (N) sessions
users (1) ──── (N) leads ───── (N) followups
                    │  └────── (N) activities
                    └───────── (0..1) installment_plans
                                      │
                                      └── (1..61) installments ─── (N) payments
users (1) ──── (N) payment_idempotency

AUTH_RATE_LIMITS: standalone throttle table; no relational FK.
```
