# Backend database schema and function reference

**Applies to:** the Flask/SQLite backend in `backend/`  
**Canonical implementation:** `backend/app.py` (app factory and core routes), `backend/db.py` (`SCHEMA`, database helpers), and route modules `backend/auth_routes.py`, `backend/payment_routes.py`, `backend/crm_routes.py`, `backend/property_routes.py`, `backend/team_routes.py`, `backend/public_routes.py`  
**Related references:** [`API_CONTRACT.md`](API_CONTRACT.md), [`CODE_REVIEW.md`](CODE_REVIEW.md)

This guide describes the current database tables, constraints, relationships, supporting Python functions, and the Flask endpoint handlers. SQLite does not use stored procedures in this project; backend business logic lives in Python functions and the API route handlers.

## 1. Database configuration and lifecycle

- Default database file: `backend/instance/estateiq.sqlite3`.
- Override with `ESTATEIQ_DATABASE=/absolute/path/to/estateiq.sqlite3`.
- `create_app()` calls `initialize_database()` when the app is created. It executes the `SCHEMA` DDL, creates the default synthetic data if the `users` table is empty, repairs stale follow-up/plan ownership left by older transfers, and closes the initialization connection.
- File-backed databases use SQLite WAL mode. Each request connection enables foreign keys and a 10-second busy timeout. Flask stores that connection in request-local `g`; `close_db()` closes it at request teardown.
- The seed creates five fictional accounts, 60 synthetic leads, and associated follow-up/activity and sample payment-plan records. See [`../ml/README.md`](../ml/README.md) for the data notice.
- Schema creation uses `CREATE TABLE IF NOT EXISTS`. `SCHEMA_VERSION = 3` and `schema_migrations` record an applied version. Startup uses `BEGIN IMMEDIATE`, applies additive `ensure_column` upgrades, indexes, schema version, optional synthetic seeding, and idempotent ownership repair in one atomic transaction; failures roll back, concurrent migrators are serialized, and retries are safe. Requests use WAL plus a 10-second busy timeout; migration uses a 30-second busy timeout. Schema, version, seed, and repairs are atomic for a given `initialize_database` call. This is a lightweight versioned forward-only migrator, not a general versioned migration-file framework; changing/removing existing columns or backfilling production data requires an explicit reviewed migration and backup.

### Data formats

- Monetary columns are integer Pakistani rupees (PKR), not decimal floats.
- Most timestamps are ISO 8601 UTC strings ending in `Z`; `due_date`, `start_date`, and payment `date` are date-only `YYYY-MM-DD` strings. Payment dates use Pakistan local time.
- `factors_json` and `payment_idempotency.response_json` contain JSON text.
- Database column names use `snake_case`; serializers expose `camelCase` fields to the browser/API clients.

## 2. Entity relationships

```text
users 1 ─── * sessions
users 1 ─── * leads                    (assigned owner)
users 1 ─── * followups                (current assigned owner)
users 1 ─── * installment_plans        (current assigned owner)
users 1 ─── * payment_idempotency       (per-user request keys)

leads 1 ─── * followups
leads 1 ─── * activities               (activity lead is nullable)
leads 1 ─── 0..1 installment_plans    (one plan maximum per lead)
installment_plans 1 ─── * installments
installments 1 ─── * payments
installment_plans 1 ─── * payments
leads 1 ─── * payments
```

`payments` stores `installment_id`, `plan_id`, and `lead_id` as foreign keys. The API derives these three IDs from the selected installment/plan when it records a payment; SQLite does not have a composite constraint that independently verifies all three references belong to the same hierarchy.

## 3. Table schemas

The schema below documents the DDL in `backend/db.py::SCHEMA`. `NOT NULL` is omitted only where a field is explicitly nullable or has no `NOT NULL` constraint.

### `users`

| Column | SQLite type | Rules / meaning |
|---|---|---|
| `id` | `TEXT` | Primary key. |
| `name` | `TEXT` | Required display name. |
| `email` | `TEXT` | Required; case-insensitive unique constraint (`COLLATE NOCASE`). |
| `password_hash` | `TEXT` | Required PBKDF2-HMAC-SHA256 encoded hash; never the raw password. |
| `role` | `TEXT` | Required; `admin` or `agent`. |
| `phone` | `TEXT` | Required; defaults to empty string. |
| `title` | `TEXT` | Required; defaults to empty string. |
| `active` | `INTEGER` | Required boolean-like value; defaults to `1`, check allows only `0` or `1`. |
| `created_at` | `TEXT` | Required timestamp. |

### `sessions`

| Column | SQLite type | Rules / meaning |
|---|---|---|
| `token_hash` | `TEXT` | Primary key; SHA-256 hash of the bearer token. |
| `user_id` | `TEXT` | Required FK to `users.id`; deleting the user cascades its sessions. |
| `created_at` | `TEXT` | Required timestamp. |
| `expires_at` | `TEXT` | Required expiration timestamp checked on authenticated requests. |

### `properties`

| Column | SQLite type | Rules / meaning |
|---|---|---|
| `id` | `TEXT` | Primary key. |
| `title` | `TEXT` | Required property title. |
| `location` | `TEXT` | Required location. |
| `property_type` | `TEXT` | `Apartment`, `Flat`, `House`, `Villa`, `Plot`, `Commercial`. |
| `purpose` | `TEXT` | `Buy`, `Invest`, `Rent`; default `Buy`. |
| `price` | `INTEGER` | Required PKR; check `>= 0`. |
| `size` | `REAL` | Nullable size. |
| `size_unit` | `TEXT` | `sqft`, `sqm`, `marla`, `kanal`, `acre`; default `sqft`. |
| `bedrooms` | `INTEGER` | Nullable nonnegative count. |
| `features_json` | `TEXT` | JSON array; default `[]`. |
| `status` | `TEXT` | `Available`, `Reserved`, `Sold`; default `Available`. |
| `image_url` | `TEXT` | Required; defaults empty; image link/path, no binary upload. |
| `created_at` / `updated_at` | `TEXT` | Required timestamps. |

### `leads`

| Column | SQLite type | Rules / meaning |
|---|---|---|
| `id` | `TEXT` | Primary key. |
| `name` | `TEXT` | Required. |
| `email` | `TEXT` | Required; defaults to empty string. |
| `phone` | `TEXT` | Required; defaults to empty string. |
| `source` | `TEXT` | Required; allowed values are checked by the API. |
| `property_type` | `TEXT` | Required; allowed values are checked by the API. |
| `property_title` | `TEXT` | Required. |
| `location` | `TEXT` | Required. |
| `budget_min` | `INTEGER` | Required; defaults to `0`; check `>= 0`. |
| `budget_max` | `INTEGER` | Required; check `> 0`. |
| `purpose` | `TEXT` | Required; allowed values are checked by the API. |
| `timeline` | `TEXT` | Required; allowed values are checked by the API. |
| `status` | `TEXT` | Required; allowed values are checked by the API. |
| `temperature` | `TEXT` | Required; check `Hot`, `Warm`, or `Cold`. |
| `score` | `INTEGER` | Required; check from `0` to `100`. |
| `probability` | `REAL` | Required; check from `0.0` to `1.0`. |
| `factors_json` | `TEXT` | Required; defaults to JSON `[]`. |
| `model_version` | `TEXT` | Required scorer/model identifier. |
| `agent_id` | `TEXT` | Required FK to `users.id`; deletion of the user is restricted. |
| `notes` | `TEXT` | Required; defaults to empty string. |
| `created_at` | `TEXT` | Required timestamp. |
| `updated_at` | `TEXT` | Required timestamp. |
| `last_contact_at` | `TEXT` | Nullable timestamp. |
| `followups_done` | `INTEGER` | Required; defaults to `0`; check `>= 0`. |
| `required_size` | `REAL` | Nullable required property size from customer. |
| `required_bedrooms` | `INTEGER` | Nullable required bedroom count. |
| `financing_readiness` | `TEXT` | Required; `Unknown`, `Ready / Self-funded`, `Financing Required`, `Bank Approval Pending`, `Bank Approved`, or blank. |
| `preferred_contact_time` | `TEXT` | Required; defaults empty; customer contact-time preference. |
| `outcome` | `TEXT` | Required; defaults empty; `Information Only`, `Pending Response`, `Interested`, `Not Interested`, `No Match`, `Property Unavailable`, or blank. |

The accepted values are validated in Python. Except for `temperature`, the following lead fields do not have SQL `CHECK` constraints in the current DDL, so writes should go through the API:

| Constant | Accepted values |
|---|---|
| `SOURCES` | `Property Portal`, `Website`, `Referral`, `Walk-in`, `Social Media`, `Billboard`, `Cold Call` |
| `PROPERTY_TYPES` | `Apartment`, `Flat`, `House`, `Villa`, `Plot`, `Commercial` |
| `PURPOSES` | `Buy`, `Invest`, `Rent` |
| `TIMELINES` | `Immediate`, `1-3 Months`, `3-6 Months`, `6+ Months` |
| `LEAD_STATUSES` | `New`, `Contacted`, `Qualified`, `Site Visit`, `Negotiation`, `Booking`, `Closed Won`, `Closed Lost` |
| `PLAN_ELIGIBLE_STATUSES` | `Qualified`, `Site Visit`, `Negotiation`, `Booking`, `Closed Won` |
| `FOLLOWUP_TYPES` | `Call`, `WhatsApp`, `Email`, `Meeting`, `Site Visit` |
| `PAYMENT_METHODS` | `Bank Transfer`, `Cash`, `Card`, `Cheque` |
| `FREQUENCIES` | `Monthly`, `Quarterly` |

### `followups`

| Column | SQLite type | Rules / meaning |
|---|---|---|
| `id` | `TEXT` | Primary key. |
| `lead_id` | `TEXT` | Required FK to `leads.id`; cascades if a deletable lead is removed. |
| `agent_id` | `TEXT` | Required FK to `users.id`; assigned owner, user deletion restricted. Must match the current lead owner for API-created follow-ups. |
| `type` | `TEXT` | Required; allowed values checked against `FOLLOWUP_TYPES` by the API. |
| `due_at` | `TEXT` | Required ISO timestamp. |
| `status` | `TEXT` | Required; check `Pending` or `Completed`. |
| `completed_at` | `TEXT` | Nullable completion timestamp. |
| `outcome` | `TEXT` | Required; defaults to empty string. |
| `notes` | `TEXT` | Required; defaults to empty string. |
| `created_at` | `TEXT` | Required timestamp. |
| `customer_response` | `TEXT` | Required; defaults empty; `Interested`, `Not Interested`, `Pending Response`, `Requested Alternatives`, `Requested Callback`, `Site Visit Scheduled`, `No Match`, `Property Unavailable`, `Information Only`, or blank. |

### `property_matches`

| Column | SQLite type | Rules / meaning |
|---|---|---|
| `id` | `TEXT` | Primary key. |
| `lead_id` | `TEXT` | FK to `leads.id`; cascades; unique with `property_id`. |
| `property_id` | `TEXT` | FK to `properties.id`; cascades; unique with `lead_id`. |
| `match_score` | `INTEGER` | `0..100`, separate from AI conversion score. |
| `matching_reasons_json` / `unmet_requirements_json` | `TEXT` | JSON arrays. |
| `match_type` | `TEXT` | `exact` or `alternative`. |
| `generated_at` | `TEXT` | Required timestamp. |

### `deals`

| Column | SQLite type | Rules / meaning |
|---|---|---|
| `id` | `TEXT` | Primary key. |
| `lead_id` | `TEXT` | Unique FK to `leads.id`; one Deal per lead; cascades. |
| `property_id` | `TEXT` | FK to `properties.id`; restrict delete. |
| `agent_id` | `TEXT` | FK to `users.id`; current lead owner. |
| `stage` | `TEXT` | `Negotiation`, `Booking`, `Closed Won`, `Closed Lost`. |
| `agreed_price` / `booking_amount` | `INTEGER` | PKR; nonnegative; booking amount cannot exceed agreed price where set through checked APIs. |
| `notes` | `TEXT` | Required; defaults empty. |
| `created_at` / `updated_at` | `TEXT` | Required timestamps. |

### `notifications`

| Column | SQLite type | Rules / meaning |
|---|---|---|
| `id` | `TEXT` | Primary key; stable IDs are used for due reminders. |
| `user_id` | `TEXT` | FK to `users.id`; cascades. |
| `lead_id` | `TEXT` | Nullable FK to `leads.id`; cascades. |
| `type` / `title` / `body` | `TEXT` | Notification type, title, body; `inquiry`, `deal`, `payment`, `followup`, `custom`. |
| `created_at` | `TEXT` | Required timestamp. |
| `read_at` | `TEXT` | Nullable read timestamp. |

### `activities`

| Column | SQLite type | Rules / meaning |
|---|---|---|
| `id` | `TEXT` | Primary key. |
| `lead_id` | `TEXT` | Nullable FK to `leads.id`; linked activity cascades with a lead deletion. |
| `agent_id` | `TEXT` | Nullable FK to `users.id`; becomes `NULL` if its user is deleted. This is historical actor identity and is not rewritten during lead transfers. |
| `type` | `TEXT` | Required event type, such as `lead_created`, `followup_completed`, or `payment_received`. |
| `text` | `TEXT` | Required human-readable event description. |
| `at` | `TEXT` | Required timestamp. |

### `installment_plans`

| Column | SQLite type | Rules / meaning |
|---|---|---|
| `id` | `TEXT` | Primary key. |
| `lead_id` | `TEXT` | Required unique FK to `leads.id`; at most one plan per lead; cascades on lead deletion at the FK layer. The delete trigger below blocks normal deletion when a plan exists. |
| `agent_id` | `TEXT` | Required FK to `users.id`; current lead owner; user deletion restricted. |
| `property_title` | `TEXT` | Required title copied from selected property or lead at plan creation. |
| `property_id` | `TEXT` | Nullable FK to `properties.id`; selected property. |
| `deal_id` | `TEXT` | Nullable FK to `deals.id`; linked Booking/Deal. |
| `total_amount` | `INTEGER` | Required; check `> 0`. |
| `down_payment` | `INTEGER` | Required; defaults to `0`; check `>= 0` and `< total_amount`. |
| `installments_count` | `INTEGER` | Required; check from `1` to `60`. |
| `frequency` | `TEXT` | Required; check `Monthly` or `Quarterly`. |
| `start_date` | `TEXT` | Required `YYYY-MM-DD` first due date. |
| `status` | `TEXT` | Required; check `Active` or `Completed`. |
| `created_at` | `TEXT` | Required timestamp. |

The API additionally allows plan creation only while the lead status is `Qualified`, `Site Visit`, `Negotiation`, `Booking`, or `Closed Won`.

### `installments`

| Column | SQLite type | Rules / meaning |
|---|---|---|
| `id` | `TEXT` | Primary key. |
| `plan_id` | `TEXT` | Required FK to `installment_plans.id`; cascades with its plan. |
| `number` | `INTEGER` | Required; check `>= 0`; `0` represents the down-payment row when one exists. |
| `due_date` | `TEXT` | Required `YYYY-MM-DD` date. |
| `amount` | `INTEGER` | Required; check `> 0`. |
| `paid_amount` | `INTEGER` | Required; defaults to `0`; check `>= 0` and `<= amount`. |
| `status` | `TEXT` | Required; check `Pending`, `Partial`, or `Paid`. |
| `paid_date` | `TEXT` | Nullable `YYYY-MM-DD` date. |

Unique constraint: `(plan_id, number)`.

### `payments`

| Column | SQLite type | Rules / meaning |
|---|---|---|
| `id` | `TEXT` | Primary key. |
| `installment_id` | `TEXT` | Required FK to `installments.id`; cascades with the installment. |
| `plan_id` | `TEXT` | Required FK to `installment_plans.id`; cascades with the plan. |
| `lead_id` | `TEXT` | Required FK to `leads.id`; cascades with the lead at the FK layer. |
| `property_id` | `TEXT` | Nullable FK to `properties.id`; selected property. |
| `deal_id` | `TEXT` | Nullable FK to `deals.id`; linked Booking/Deal. |
| `amount` | `INTEGER` | Required; check `> 0`; the payment amount in PKR. |
| `date` | `TEXT` | Required Pakistan-local payment date (`YYYY-MM-DD`). |
| `method` | `TEXT` | Required; checked against `PAYMENT_METHODS` by the API. |
| `reference` | `TEXT` | Required; defaults to empty string. Optional bank/transaction reference. |
| `receipt_no` | `TEXT` | Required unique receipt number. |
| `created_at` | `TEXT` | Required timestamp. |

A lead with a plan cannot be deleted through the API. The database also installs a `BEFORE DELETE ON leads` trigger named `prevent_lead_delete_with_installment_plan`; it raises an abort if the lead has any `installment_plans` row. The foreign-key cascade remains in the schema but is guarded for ordinary lead deletion.

### `payment_idempotency`

| Column | SQLite type | Rules / meaning |
|---|---|---|
| `user_id` | `TEXT` | Required FK to `users.id`; deleting the user removes their idempotency records. |
| `idempotency_key` | `TEXT` | Required client key. |
| `request_hash` | `TEXT` | Required SHA-256 fingerprint of normalized installment, amount, method, and reference values. |
| `response_json` | `TEXT` | Required serialized original response for an identical retry. |
| `created_at` | `TEXT` | Required timestamp. |

Composite primary key: `(user_id, idempotency_key)`. Payment creation, balance updates, and this idempotency record are committed in one write transaction. `POST /api/payments` requires an `Idempotency-Key` header; a same-key/same-payload retry replays the response, while a different payload with the same key returns `409`.

### `auth_rate_limits`

| Column | SQLite type | Rules / meaning |
|---|---|---|
| `key_hash` | `TEXT` | Primary key; HMAC-SHA256 pseudonym for an auth-route scope plus client address. Raw IP addresses and credentials are not persisted. |
| `window_started` | `INTEGER` | Required UTC Unix timestamp for the current fixed-window bucket. |
| `request_count` | `INTEGER` | Required positive count for that bucket (`CHECK >= 1`). |

This table backs per-client fixed-window throttles on public login and registration. Expired buckets are replaced/cleaned during auth requests; the configured window and thresholds are environment controlled.

## 4. Indexes and trigger

The `SCHEMA` script creates the following indexes:

| Index | Columns | Purpose |
|---|---|---|
| `idx_leads_agent_created` | `leads(agent_id, created_at DESC)` | Agent-scoped, newest-first lead lists. |
| `idx_followups_agent_due` | `followups(agent_id, due_at)` | Agent follow-up queues. |
| `idx_activities_lead_at` | `activities(lead_id, at DESC)` | Lead activity history. |
| `idx_payments_lead_date` | `payments(lead_id, date DESC)` | Lead/payment history. |
| `idx_auth_rate_limits_window` | `auth_rate_limits(window_started)` | Efficient pruning of expired throttle buckets. |

`seed_demo_data()` also issues `CREATE INDEX IF NOT EXISTS` for the lead, follow-up, and activity indexes and creates `idx_payments_agent_date` on `(lead_id, date DESC)`. In a fresh database where seeding runs, this has the same column order as `idx_payments_lead_date` and is redundant.

The `prevent_lead_delete_with_installment_plan` trigger protects the payment ledger even if a future code path bypasses the route-level deletion check. It is deliberately limited to leads with a plan; leads without a plan can still be deleted through the API.

## 5. Important data and transaction rules

- Every request connection enables `PRAGMA foreign_keys = ON`; file databases use WAL mode.
- Login, registration, and password-reset calls use SQLite-backed fixed-window throttles keyed by an HMAC of route scope and the resolved client address; only failed login credentials consume attempts. The client address hash is pseudonymous, not an authentication secret. Forwarded addresses are ignored unless `ESTATEIQ_TRUSTED_PROXY_COUNT` explicitly configures trusted proxy hops.
- Remembered sessions last at most seven days; unchecked “remember me” sessions last at most 12 hours. Configured TTLs may shorten, not exceed, those caps.
- Paginated list routes take 1-based `page` and `pageSize` query parameters (maximum page size 5,000) and return `{items, pagination}` metadata. Omitting both parameters preserves the legacy array response; `GET /api/activities` retains its legacy `limit` option.
- Lead reassignment uses `BEGIN IMMEDIATE` and updates the lead, linked follow-up owner IDs, linked plan owner IDs, and reassignment activity atomically. Startup repairs stale child-owner IDs from older database versions. Historical `activities.agent_id` values are not changed.
- Agent reads and mutations are scoped to the signed-in agent/current lead owner. Admins can manage assignments and view team records.
- A follow-up created by an admin must be assigned to its lead's current owner. On lead transfer, child ownership follows the new lead owner.
- Plan schedules are created in a write transaction. A positive down payment creates installment `number = 0`; regular installment numbers run from `1` through `installments_count`. Calendar dates use `add_months()`.
- Payment recording uses a write transaction (`BEGIN IMMEDIATE`) to serialize balance checks and writes. It rejects amounts above the outstanding balance, updates the installment and plan state, inserts the payment, adds an activity, and stores the idempotency response before commit.
- When all installments become `Paid`, the plan status changes to `Completed`.
- Normal lead deletion is rejected with `409` whenever a plan exists; the DB trigger provides a second guard. Demo reset is a separate admin-only operation and is disabled unless `ESTATEIQ_DEMO_RESET=1` is configured.

## 6. Python functions (backend modules)

> **Split note:** database helpers (`get_db`, `close_db`, `ensure_column`, `initialize_database`) live in `backend/db.py`; session, rate-limit, and role-guard helpers plus auth endpoints in `backend/auth_routes.py`; plan/payment endpoints in `backend/payment_routes.py`; Phase 1 CRM endpoints in `backend/crm_routes.py`; everything else remains in `backend/app.py`. The responsibilities below are unchanged.

### Database, time, and identifiers

| Function | Responsibility |
|---|---|
| `utc_now()` | Current timezone-aware UTC datetime. |
| `iso_datetime(value=None)` | Normalize a datetime to millisecond ISO 8601 UTC text ending in `Z`. |
| `local_today()` | Current calendar date in `Asia/Karachi`. |
| `make_id(prefix)` | Create a prefixed ID from a UUID fragment. |
| `get_db()` | Get/create the request-local SQLite connection; sets row factory, foreign keys, and busy timeout. |
| `close_db(error=None)` | Close and remove the request-local connection. |
| `initialize_database(app)` | Create schema/indexes/trigger, seed an empty DB, repair stale child owners, and commit initialization. |
| `add_months(value, months)` | Add calendar months while clamping to the last valid day of the target month. |
| `main()` | Read host/port/debug environment settings and run Flask's local development server. |

### Authentication and authorization

| Function | Responsibility |
|---|---|
| `hash_password(password, iterations=None)` | Salt and hash passwords with PBKDF2-HMAC-SHA256. |
| `verify_password(password, encoded)` | Verify the encoded hash using a constant-time digest comparison and bounded iteration count. |
| `session_ttl_seconds(remember_me)` | Apply configured session TTLs while enforcing the seven-day remembered and 12-hour tab-session ceilings. |
| `enforce_auth_rate_limit(scope)` | Atomically increment/check a per-client fixed-window login or registration bucket and raise `429`/`Retry-After` when exceeded. |
| `require_auth` | Decorator that validates a bearer token against the hashed, unexpired session row and sets `g.current_user`. |
| `current_user()` | Return the authenticated user's SQLite row. |
| `require_admin()` | Reject non-admin users with `403`. |
| `active_agent(conn, agent_id)` | Verify that an assigned account exists, is active, and has the `agent` role. |
| `get_visible_lead(conn, lead_id)` | Fetch a lead or return `404` when a non-admin is not its current owner. |
| `get_visible_plan(conn, plan_id)` | Fetch a plan and verify both plan and parent lead ownership for non-admins. |

The API returns only hashed session tokens in storage; the raw token is returned to the client at login/registration and must be sent as `Authorization: Bearer …`.

### Request validation and domain mapping

| Function | Responsibility |
|---|---|
| `parse_json_object()` | Require a JSON object request body. |
| `clean_text(value, field, …)` | Convert/trim text and enforce required/max-length rules. |
| `parse_integer(value, field, …)` | Reject booleans, non-finite values, fractional values, and out-of-range integers. |
| `parse_pagination(default_page_size=50)` | Parse optional 1-based page parameters with a maximum page size of 5,000. |
| `list_response(conn, select_sql, count_sql, args, serializer, pagination, extra=None)` | Preserve legacy arrays or return a bounded page with total/page metadata and optional extra aggregates. |
| `parse_date(value, field)` | Parse a date-only `YYYY-MM-DD` value. |
| `parse_timestamp(value, field)` | Parse ISO timestamps/date-only input and return UTC ISO text. |
| `enum_value(value, field, options, …)` | Normalize and validate a value against an allowed set. |
| `build_lead_values(data, existing=None)` | Merge create/update payloads and validate contact data, enums, budgets, and text fields. |
| `save_prediction(conn, lead_id, now=None)` | Recompute the deterministic score and persist temperature, probability, factors, and model version. |
| `record_activity(conn, lead_id, agent_id, event_type, text, at=None)` | Insert an activity/audit event. |
| `sync_due_notifications(conn, user_id, is_admin)` | Insert or ignore idempotent `followup_due_*`/`payment_due_*` reminders for the user's scope, then mark generated reminders read once no longer active. Shared by `/api/notifications` and `/api/bootstrap`. |
| `ApiError` | Carry a user-safe API error message, HTTP status, and optional response headers (including `Retry-After`) to the error handler. |

### Response serializers

`serialize_user`, `serialize_lead`, `serialize_followup`, `serialize_plan`, `serialize_installment`, `serialize_payment`, and `serialize_activity` map SQLite rows into JSON-friendly dictionaries. They translate `snake_case` database columns to the API's `camelCase` response fields and avoid returning password hashes or raw session tokens.

## 7. Flask route handlers in `create_app()`

All routes below are registered under `/api`. Unless identified as public, handlers use `@require_auth`.

| Method and path | Handler | Purpose / key behavior |
|---|---|---|
| `GET /api/health` | `health` | Public DB/service health check and model version. |
| `POST /api/auth/login` | `login` | Public sign-in; throttles attempts, verifies password, creates a hashed session record with the selected TTL, and returns user, bearer token, and `expiresAt`. |
| `POST /api/auth/register` | `register` | Public registration; throttles attempts, creates an `agent` account only, and starts a remembered session with `expiresAt`. |
| `POST /api/auth/logout` | `logout` | Delete the current session hash. |
| `GET /api/auth/me` | `current_session_user` | Return the safe serialized current user; permissions are always re-read server-side. |
| `GET /api/bootstrap` | `bootstrap` | One authenticated shell payload: safe current user, unread notification count, and scoped pending `today`/`overdue` follow-up counts. Synchronizes due reminders like `GET /api/notifications`. |
| `GET /api/users` | `users` | List active users; supports optional pagination. |
| `GET /api/leads` | `leads` | List leads; agents see their own. Supports source/status/temperature/property/purpose/search filters, admin assignment filtering, whitelisted sort modes, and optional pagination with temperature counts. |
| `POST /api/leads` | `create_lead` | Validate, assign owner, insert lead, score it, record activity. |
| `GET /api/leads/{lead_id}` | `get_lead` | Fetch a visible lead. |
| `PATCH /api/leads/{lead_id}` | `update_lead` | Validate and update lead; admin reassignment also transfers follow-up/plan ownership atomically. |
| `DELETE /api/leads/{lead_id}` | `delete_lead` | Delete a visible lead only when no installment plan exists; otherwise return `409`. |
| `POST /api/ml/predict` | `predict_lead` | Validate prediction feature values and return the baseline result. |
| `GET /api/ml/metrics` | `get_model_metrics` | Return model/baseline metadata; current metrics are unevaluated/null. |
| `GET /api/followups` | `get_followups` | List follow-ups with owner scope and status/bucket/lead filters; supports optional pagination. |
| `POST /api/followups` | `create_followup` | Create a reminder for a visible lead; an admin assignment must match the current lead owner. |
| `PATCH /api/followups/{followup_id}` | `update_followup` | Reschedule/edit a pending reminder after current-owner checks. |
| `PATCH /api/followups/{followup_id}/complete` | `complete_followup` | Complete a reminder, update the lead's contact/follow-up counters, refresh score, and record activity. Repeating completion is idempotent. |
| `GET /api/activities` | `get_activities` | List visible activity history with optional lead/agent/limit filters and pagination. |
| `GET /api/installments/plans` | `get_plans` | List plans visible to the current user; supports optional pagination. |
| `POST /api/installments/plans` | `create_plan` | Enforce lead stage/ownership, create the plan and schedule transactionally. |
| `GET /api/installments?planId=…` | `get_installments` | List schedule rows for visible plan(s); supports optional pagination. |
| `GET /api/payments` | `get_payments` | List payment history visible through the current plan/lead owner; supports optional pagination. |
| `POST /api/payments` | `record_payment` | Require an idempotency key; validate outstanding balance and atomically update the installment, store the receipt, and save the replay response. |
| `POST /api/demo/reset` | `reset_demo` | Admin-only synthetic data reset; unavailable unless the local reset flag is enabled. |

The route code is inside `create_app()` so each Flask app instance (including the test app) gets the same handlers with its own configuration.

Collection routes accept `page` (1-based) and `pageSize` (1–5,000). When either is supplied, the response contains `items` and `pagination` (`page`, `pageSize`, `totalItems`, `totalPages`, `hasNext`, `hasPrevious`); `/api/leads` also returns `temperatureCounts`. When both are omitted, the routes preserve their legacy array response. `/api/activities` keeps its prior `limit` parameter (1–1,000) for non-paginated calls.

Auth rate limits are configured with `ESTATEIQ_AUTH_RATE_LIMIT_WINDOW_SECONDS` (default 900), `ESTATEIQ_LOGIN_RATE_LIMIT_ATTEMPTS` (default 5), `ESTATEIQ_REGISTER_RATE_LIMIT_ATTEMPTS` (default 5), `ESTATEIQ_FORGOT_RATE_LIMIT_ATTEMPTS` (default 10), `ESTATEIQ_RESET_RATE_LIMIT_ATTEMPTS` (default 10), and `ESTATEIQ_INQUIRY_RATE_LIMIT_ATTEMPTS` (default 10). Login only counts failed credentials; successful login clears the client’s failed-attempt bucket. Other public auth operations count each request. Over-limit requests return `429` + `Retry-After`. `ESTATEIQ_AUTH_RATE_LIMIT_HASH_SECRET` customizes the HMAC salt for stored client-address pseudonyms.

Forwarded client addresses are ignored by default; set `ESTATEIQ_TRUSTED_PROXY_COUNT` only when that exact number of trusted reverse proxies replace `X-Forwarded-For` before forwarding. Never trust arbitrary client forwarding headers. Bundled local Node proxy replaces incoming `X-Forwarded-For` + `X-Real-IP`, then sends actual `req.socket.remoteAddress` in `X-Forwarded-For`.

## 8. Scoring functions in `backend/scoring.py`

**Trained `ml-ensemble-v1.0` only. No hand-written or baseline scoring fallback.** If artifacts are missing/corrupt, inference fails, required output is invalid, or model version is unavailable, prediction raises `ModelUnavailableError`; routes return **503 `model_unavailable`**.

| Function | Responsibility |
|---|---|
| `_load_model_bundle()` | Load + cache trained scikit-learn pipeline + `model_version`; return `None` when unavailable; don’t fabricate score. |
| `_load_metrics_json()` | Load + cache held-out synthetic evaluation metrics when present. |
| `get_active_model_version()` | Return loaded `ml-ensemble-v1.0`, or `model-unavailable`. |
| `predict(features, hot_threshold=70, warm_threshold=40)` | Run model `predict_proba`, verify positive class + finite probability `[0,1]`, derive 0–100 integer `score`, `probability`, Hot/Warm/Cold `temperature`, `modelVersion`, empty `factors`; raise `ModelUnavailableError`. |
| `features_from_lead(lead, now=None)` | Build serialized lead model inputs, `Flat → Apartment`, budget/source/purpose/timeline, contact + follow-up recency. |
| `metrics()` | Return evaluated synthetic held-out metrics + feature importance when matching active model exists; otherwise explicit unavailable fields; no `baseline-rules-v1`. |

## 9. Seed functions in `backend/seed.py`

| Function | Responsibility |
|---|---|
| `_iso(value)` | Serialize a datetime as UTC ISO text (or return `None`). |
| `_local_now(now)` | Convert a datetime to Pakistan time. |
| `_add_months(value, months)` | Month arithmetic for generated sample schedules. |
| `_slug(name)` | Create a simple synthetic email local-part. |
| `ensure_demo_users(conn, password_hasher, iterations)` | Insert the fixed demo accounts if missing; passwords are hashed through the app's hasher. |
| `seed_demo_data(conn, csv_path, password_hasher, iterations, seed_users=True)` | Load the synthetic CSV, deterministically sample 60 rows, generate fictional leads and linked CRM/collection activity, create supporting indexes, and commit. `seed_users=False` supports reset while retaining users. |

## 10. Running and testing

```bash
# Backend, after installing backend/requirements.txt into .venv
.venv/bin/python -m backend.app

# Backend tests (temporary SQLite DBs)
.venv/bin/python -m unittest backend.test_backend

# Combined tests with the venv's Python selected
PATH="$PWD/.venv/bin:$PATH" npm run test:all
```

For endpoint request/response examples and the payment idempotency header contract, see [`API_CONTRACT.md`](API_CONTRACT.md). The local Flask server defaults to `127.0.0.1:5000`; it is for development, not production deployment.

## 7. Planned backend changes (Phases 2–5)

Phase 1 additions (schema v2: `pipeline_stages`, `contact_consents`, `communications`, `tasks`, `tags`, `lead_tags`, `campaigns`, `automation_rules`, `automation_runs`, `sla_policies`) are documented in `DATABASE_DOCUMENTATION.md`. Phase 2 (schema v3) is **delivered**: `backend/channels/` adapter package (mock fallback), `POST /api/communications/{id}/send` (`Draft → Queued → Sent` behind the consent/DNC gates), `POST /api/webhooks/provider` (HMAC-SHA256 signature-verified, incl. inbound records and STOP/UNSUBSCRIBE opt-out), `GET /api/channels/status`, additive `communications` columns (`provider`, `provider_message_id`, `queued_at`) plus the transactional `communications` rebuild that widens the `status` CHECK to allow `Queued` (`SCHEMA_VERSION 3`). The later phases will extend this backend without reworking it:

| Phase | Backend additions | Expected schema change |
|---|---|---|
| 2 — Sending ✅ | `backend/channels/` adapter package, `POST /api/communications/{id}/send`, `POST /api/webhooks/provider`, opt-out keyword handling | Additive `communications` columns (`provider`, `provider_message_id`, `queued_at`) + `Queued` CHECK widening (table rebuild); `SCHEMA_VERSION 3` |
| 3 — AI replies | `POST /api/leads/{id}/communications/{id}/suggest-reply` (LLM with template fallback; audit only) | Optional `communications.suggested_by_ai` |
| 4 — AI calling | `POST /api/leads/{id}/calls` + voice adapter; transcript storage | Additive `communications.transcript`/`recording_url` or a `call_transcripts` table |
| 5 — Automation | `backend/automation.py` engine hooked at `create_lead`, `update_lead`, `record_consent`, `sync_due_notifications`; `POST /automation/rules/{id}/dry-run` | Expected none — `automation_runs` already exists; `executionEnabled` flips to the real flag |

Standing constraints for all phases: additive-only migrations guarded by `backend/test_migration.py`; consent/DNC gates (`403`) re-checked at every send site; provider/LLM keys via environment variables only; every new endpoint gets dual live/mock parity in `assets/js/api.js`. Full plan: `docs/ROADMAP.md`.
