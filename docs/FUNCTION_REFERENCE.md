# EstateIQ Function Reference

Every function in the codebase with a one-line description, organized by layer.

**Totals:** Backend Python **286** functions (193 production + 93 test helpers/cases) across `backend/*.py` — including **82 HTTP route handlers**. Frontend JavaScript **~400** functions across 26 files in `assets/js/`.

> Route handlers are listed in [§1.11](#111-http-route-handlers-82) and [§2](#2-backend-module-route-registrars-and-domain-modules). Test case names are self-describing; they are listed grouped by suite in [§3](#3-backend-tests).

---

## 1. Backend core — `backend/app.py` (80 functions)

### 1.1 Error type and HTTP error handlers (7)

| Function | Purpose |
|---|---|
| `ApiError.__init__(message, status, headers)` | Typed HTTP exception carrying a status code and optional headers; raised by validators and guards, converted to JSON by the handlers below. |
| `handle_model_unavailable(error)` | Returns 503 JSON when the trained ML artifact is missing/unloadable. |
| `handle_api_error(error)` | Converts `ApiError` into the standard JSON error body (`message`) with its status code. |
| `handle_http_error(error)` | Converts Flask `HTTPException` (404/405/…) into JSON errors instead of HTML. |
| `handle_integrity_error(error)` | Maps SQLite constraint violations (FK/UNIQUE/CHECK) to a 409 JSON response. |
| `handle_unexpected_error(error)` | Catch-all 500 handler: logs the traceback, hides internals from clients. |
| `log_request(code, size)` | `after_request` hook logging method, path, status, response size, and latency (with credentials scrubbed). |

### 1.2 Time, IDs, and passwords (6)

| Function | Purpose |
|---|---|
| `utc_now()` | Timezone-aware current UTC datetime. |
| `iso_datetime(value=None)` | Canonical timestamp: UTC ISO-8601 with milliseconds and `Z`; defaults to now. |
| `local_today()` | Pakistan-local date (`YYYY-MM-DD`, UTC+5) used for date-only rules (due-today, payment dates). |
| `make_id(prefix)` | Generates prefixed unique IDs (`lead_a1b2…`, `task_…`) from `uuid4` hex. |
| `hash_password(password)` | PBKDF2-HMAC-SHA256 password hash with per-password salt and iteration count. |
| `verify_password(password, encoded)` | Constant-time verification of a password against a stored `pbkdf2:` string. |

### 1.4 Request validation helpers (9)

| Function | Purpose |
|---|---|
| `parse_json_object()` | Parses the request body as a JSON object (`{}` when empty; 400 on malformed JSON). |
| `clean_text(value, field, *, required, max_length)` | Trimmed-string validation: required check, control-character strip, length cap. |
| `parse_optional_number(value, field)` | Optional float conversion (None allowed, NaN/inf rejected). |
| `parse_integer(value, field, *, minimum, maximum)` | Integer conversion with optional bounds. |
| `parse_pagination()` | Reads `page`/`pageSize` (bounded) and whitelisted `sort` from the query string. |
| `list_response(conn, select_sql, count_sql, args, serializer, pagination)` | Shared list-endpoint builder: plain array when unpaginated, `{items, pagination}` envelope when paginated. |
| `parse_date(value, field)` | Validates `YYYY-MM-DD` and returns a `date`. |
| `parse_timestamp(value, field)` | Parses/normalizes an ISO-8601 timestamp to canonical UTC string; rejects garbage. |
| `enum_value(value, field, options, *, default)` | Case-insensitive enum check returning the canonical casing (or default). |

### 1.5 Row serializers — SQLite → camelCase API (19)

Each converts a `sqlite3.Row` into the JSON shape the frontend consumes.

| Function | Purpose |
|---|---|
| `serialize_user(row)` | Safe user fields (no password hash/token). |
| `serialize_lead(row)` | Full lead incl. Phase 1 fields (`preferredChannel`, `doNotContact`, `priority`, `campaignId`, `stageEnteredAt`, `lastOutboundAt`, `lastInboundAt`, …). |
| `serialize_followup(row)` | Reminder incl. `customerResponse`. |
| `serialize_property(row)` | Property inventory record. |
| `serialize_plan(row)` | Installment plan with computed paid/outstanding totals. |
| `serialize_deal(row)` | Booking/deal record. |
| `serialize_notification(row)` | In-app notification (marks `unread` from `readAt`). |
| `serialize_installment(row)` | Scheduled due with remaining balance. |
| `serialize_payment(row)` | Payment ledger entry. |
| `serialize_activity(row)` | Activity/audit event. |
| `serialize_pipeline_stage(row)` | Pipeline stage (name, position, color, won/lost/active flags). |
| `serialize_consent(row)` | Consent history record (channel, status, source, recorder). |
| `serialize_communication(row)` | Communication timeline record (channel/direction/status/body/… plus Phase 2 `provider`, `providerMessageId`, `queuedAt`). |
| `serialize_task(row)` | General task with owner, due date, status. |
| `serialize_tag(row)` | Tag (name, color). |
| `serialize_campaign(row)` | Campaign (name, source, status, notes). |
| `serialize_automation_rule(row)` | Automation rule + `condition`/`action` JSON parsed; always reports `executionEnabled: false`. |
| `serialize_automation_run(row)` | Automation run audit record (empty table until Phase 2). |
| `serialize_sla_policy(row)` | SLA policy (first-response/overdue hours, escalation flag). |

### 1.6 Audit, notifications, and SLA sync (3)

| Function | Purpose |
|---|---|
| `record_activity(conn, lead_id, agent_id, event_type, text, *, at)` | Appends an activity/audit row (lead_created, stage_changed, followup_completed, payment_received, …). |
| `create_notification(conn, user_id, lead_id, notification_type, title, body)` | Inserts an in-app notification with a deterministic dedupe id (never duplicates). |
| `sync_due_notifications(conn, user_id, is_admin)` | The notification sync pass run by `GET /bootstrap` and `GET /notifications`: overdue follow-ups, due/overdue payments, overdue tasks (+ admin escalations), SLA first-response breaches with admin escalation, and retirement of resolved deterministic notifications. |

### 1.7 Property-matching glue (2)

| Function | Purpose |
|---|---|
| `persist_property_matches(conn, lead_id, result)` | Persists a match run into `property_matches` (snapshot preserved across refreshes). |
| `lead_matching_response(conn, lead_id)` | Loads lead + available properties, runs the matcher, persists, and builds the API response. |

### 1.8 Authentication and authorization (4)

| Function | Purpose |
|---|---|
| `active_agent(conn, agent_id)` | Validates a referenced user is an active agent (admin fallback allowed). |
| `get_visible_lead(conn, lead_id)` | Role-scoped lead loader — agents only see owned leads, else 404. |
| `active_stage_names(conn)` | Active pipeline stage names = the valid values of `leads.status`. |
| `default_stage_name(conn)` | Default lead stage = first ACTIVE stage by position (never a hardcoded name; falls back to the shipped default only without a connection). |

### 1.9 Lead domain logic (6)

| Function | Purpose |
|---|---|
| `property_values(data)` | Validates/normalizes a property payload (price, size, enums, status). |
| `build_lead_values(data)` | Validates a lead payload → DB column dict, including Phase 1 fields; rejects stages not in the active pipeline. |
| `save_prediction(conn, lead_id)` | Runs the scorer and stores score/temperature/probability/factors/model version on the lead. |
| `normalize_phone_digits(value)` | Digits-only phone form used for duplicate detection. |
| `find_duplicate_lead(conn, values)` | Finds an existing lead with the same phone or email (create/import duplicate guard). |
| `insert_lead_record(conn, values, assigned)` | Inserts the lead row, records the `lead_created` activity, and computes the initial score. |

### 1.10 App factory and CLI (4)

| Function | Purpose |
|---|---|
| `create_app(config)` | Builds the Flask app: config, DB init, security headers, blueprint registration, all routes, error handlers, request logging. |
| `add_months(value, months)` | Calendar-safe month addition for installment schedules. |
| `scrub_log_path(value)` | Redacts credentials/query strings from request paths before logging. |
| `main()` | Development entrypoint (`host`/`port` from env, optional auto-reload). |

### 1.11 HTTP route handlers (85)

Handlers registered by `create_app` (app.py, 19), `register_auth_routes` (6), `register_payment_routes` (5), `register_crm_routes` (32), `register_channel_routes` (3, Phase 2), `register_property_routes` (12), `register_team_routes`/`register_notification_routes` (7), and `register_public_inquiry_routes` (1). Every one returns JSON; list endpoints accept optional pagination.

**System, auth, and shell (13)**

| Route | Handler | Purpose |
|---|---|---|
| `GET /api/health` | `health` | Liveness probe (public). |
| `POST /api/auth/login` | `login` | Password login → session cookie + bearer token; rate-limited. |
| `POST /api/auth/register` | `register` | Public self-registration (always creates an `agent`). |
| `GET /api/auth/me` | `current_session_user` | Current safe user profile from cookie/bearer session. |
| `POST /api/auth/logout` | `logout` | Revokes the current session. |
| `POST /api/auth/forgot` | `forgot_password` | Issues a rate-limited reset code (dev-only echo when demo mode). |
| `POST /api/auth/reset` | `reset_password` | Consumes the reset code, sets a new password, revokes sessions. |
| `GET /api/backup` | `backup_database` | Admin-only downloadable DB backup. |
| `GET /api/users` | `users` | Active users (agents for assignment dropdowns). |
| `GET /api/bootstrap` | `bootstrap` | One-call shell payload: user, unreadCount, followupCounts, taskCounts, `crm` config; runs notification sync. |
| `POST /api/ml/predict` | `predict_lead` | Score a lead payload without saving (preview). |
| `GET /api/ml/metrics` | `get_model_metrics` | Model metrics for admins (requires active artifact). |
| `POST /api/demo/reset` | `reset_demo` | Demo-data reset (guarded by explicit demo mode). |

**Leads (7)**

| Route | Handler | Purpose |
|---|---|---|
| `GET /api/leads` | `leads` | Lead list with filters (`q`, `temperature`, `status`, `source`, `propertyType`, `agentId`, `purpose`, `campaignId`, `priority`, `doNotContact`, `tagId`) + sort + pagination. |
| `POST /api/leads` | `create_lead` | Create a lead (validation, duplicate guard, score, activity). |
| `POST /api/leads/import` | `import_leads` | CSV import with per-row validation and duplicate skipping. |
| `GET /api/leads/<lead_id>` | `get_lead` | One lead, role-scoped. |
| `PATCH /api/leads/<lead_id>` | `update_lead` | Update lead incl. Phase 1 fields; stage change stamps `stageEnteredAt`, owner change reassigns tasks/follow-ups/deals. |
| `DELETE /api/leads/<lead_id>` | `delete_lead` | Delete lead (blocked when financial history exists). |
| `POST /api/leads/<lead_id>/quick-log` | `quick_log_lead` | Quick contact log: activity + `lastContactAt` (+ `lastOutboundAt` for outbound). |

**Follow-ups and activities (5)**

| Route | Handler | Purpose |
|---|---|---|
| `GET /api/followups` | `get_followups` | Reminder list; filters `status`, `leadId`, `agentId`, `bucket` (overdue/today/upcoming/completed). |
| `POST /api/followups` | `create_followup` | Schedule a reminder (agent must own the lead). |
| `PATCH /api/followups/<followup_id>` | `update_followup` | Edit an open reminder (type/due/notes). |
| `PATCH /api/followups/<followup_id>/complete` | `complete_followup` | Complete with outcome + customer response; updates lead contact features. |
| `GET /api/activities` | `get_activities` | Activity/audit feed; filters `leadId`, `agentId`, `limit`. |

**Pipeline settings — Phase 1 (5)**

| Route | Handler | Purpose |
|---|---|---|
| `GET /api/pipeline/stages` | `get_pipeline_stages` | Active stages ordered by position (`?includeInactive=1` for admins). |
| `POST /api/pipeline/stages` | `create_pipeline_stage` | Admin: create a stage (unique name → new valid `leads.status`). |
| `PATCH /api/pipeline/stages/<stage_id>` | `update_pipeline_stage` | Admin: rename/move/deactivate; rename migrates leads, deactivate blocked while leads remain. |
| `DELETE /api/pipeline/stages/<stage_id>` | `delete_pipeline_stage` | Admin: delete empty stage (409 if leads remain or last stage). |
| `POST /api/pipeline/stages/reorder` | `reorder_pipeline_stages` | Admin: rewrite positions from a full ordered id list. |

**General tasks — Phase 1 (5)**

| Route | Handler | Purpose |
|---|---|---|
| `GET /api/tasks` | `get_tasks` | Task list, agent-scoped by default; filters `status`, `leadId`, `agentId`, `priority`, `type`, `q`. |
| `POST /api/tasks` | `create_task` | Create a task (inherits the lead's owner). |
| `PATCH /api/tasks/<task_id>` | `update_task` | Edit task fields/status (completion stamps `completedAt`). |
| `PATCH /api/tasks/<task_id>/complete` | `complete_task` | Convenience completion. |
| `DELETE /api/tasks/<task_id>` | `delete_task` | Delete a task (owner or admin). |

**Communications and consent — Phase 1 (6)**

| Route | Handler | Purpose |
|---|---|---|
| `GET /api/leads/<lead_id>/communications` | `get_lead_communications` | Lead timeline, newest first. |
| `POST /api/leads/<lead_id>/communications` | `create_communication` | Log a record/draft; enforces DNC block (403) and consent gate for `Sent`+ outbound. |
| `PATCH /api/communications/<comm_id>` | `update_communication` | Edit a record (same guards). |
| `DELETE /api/communications/<comm_id>` | `delete_communication` | Remove a record (owner or admin). |
| `POST /api/communications/<comm_id>/send` | `send_communication` (Phase 2) | Gated send: re-checks DNC/consent, `Draft → Queued → Sent`/`Failed` through the channel adapter (§2.11). |
| `POST /api/webhooks/provider` | `provider_webhook` (Phase 2) | Signature-verified provider callbacks: `delivered`/`failed` transitions + `inbound` records + STOP/UNSUBSCRIBE opt-out (§2.11). |
| `GET /api/channels/status` | `get_channels_status` (Phase 2) | Read-only provider indicator (live vs mock, webhook secret present). |
| `GET /api/leads/<lead_id>/consents` | `get_lead_consents` | Consent history for the lead. |
| `POST /api/leads/<lead_id>/consents` | `record_consent` | Record consent; `OptedOut`/`Denied` sets DNC, `Granted` clears it; writes activity. |

**Tags — Phase 1 (6)**

| Route | Handler | Purpose |
|---|---|---|
| `GET /api/tags` | `get_tags` | All tags. |
| `POST /api/tags` | `create_tag` | Create a tag (unique, case-insensitive). |
| `DELETE /api/tags/<tag_id>` | `delete_tag` | Admin: delete tag (cascades assignments). |
| `POST /api/leads/<lead_id>/tags` | `attach_lead_tag` | Attach a tag (idempotent); returns the lead's tags. |
| `GET /api/leads/<lead_id>/tags` | `get_lead_tags` | Tags on a lead. |
| `DELETE /api/leads/<lead_id>/tags/<tag_id>` | `detach_lead_tag` | Detach a tag; returns the lead's tags. |

**Campaigns — Phase 1 (3)**

| Route | Handler | Purpose |
|---|---|---|
| `GET /api/campaigns` | `get_campaigns` | Campaign list with `leadCount`; optional `status` filter. |
| `POST /api/campaigns` | `create_campaign` | Admin: create a campaign. |
| `PATCH /api/campaigns/<campaign_id>` | `update_campaign` | Admin: rename/change status/notes. |

**Automation (stored only) — Phase 1 (4)**

| Route | Handler | Purpose |
|---|---|---|
| `GET /api/automation/rules` | `get_automation_rules` | Admin: stored rules, each with `executionEnabled: false`. |
| `POST /api/automation/rules` | `create_automation_rule` | Admin: store a rule (trigger + condition + action JSON). |
| `PATCH /api/automation/rules/<rule_id>` | `update_automation_rule` | Admin: edit name/condition/action/isActive. |
| `GET /api/automation/runs` | `get_automation_runs` | Admin: run audit records (empty until Phases 2–5 execute rules). |

**SLA policies — Phase 1 (3)**

| Route | Handler | Purpose |
|---|---|---|
| `GET /api/sla/policies` | `get_sla_policies` | List policies (one active drives sync rules). |
| `POST /api/sla/policies` | `create_sla_policy` | Admin: create a policy (unique name, hours 1–720). |
| `PATCH /api/sla/policies/<policy_id>` | `update_sla_policy` | Admin: edit hours/escalation/active flag. |

**Installments and payments (5)**

| Route | Handler | Purpose |
|---|---|---|
| `GET /api/installments/plans` | `get_plans` | Plan list (role-scoped) with paid/outstanding totals. |
| `POST /api/installments/plans` | `create_plan` | Create a plan + installment schedule (validated, atomic). |
| `GET /api/installments` | `get_installments` | Installment dues with balances; filters by plan/lead/status. |
| `GET /api/payments` | `get_payments` | Payment ledger (role-scoped, paginated). |
| `POST /api/payments` | `record_payment` | Record a payment against an installment (idempotency-key protected). |

**Properties, matching, and deals (12)**

| Route | Handler | Purpose |
|---|---|---|
| `GET /api/properties` | `list_properties` | Property inventory list + filters. |
| `POST /api/properties` | `create_property` | Admin: add a property. |
| `GET /api/properties/<property_id>` | `get_property` | One property. |
| `PATCH /api/properties/<property_id>` | `update_property` | Admin: edit property (concurrency-safe field merge). |
| `DELETE /api/properties/<property_id>` | `delete_property` | Admin: delete (blocked if linked to deal/payment). |
| `GET /api/matching-summary` | `matching_summary` | Dashboard match buckets (exact/alternatives/no_match) in one scoped query. |
| `GET /api/leads/<lead_id>/matches` | `get_lead_matches` | Ranked property matches for a lead (persisted). |
| `POST /api/leads/<lead_id>/matches/refresh` | `refresh_lead_matches` | Re-run matching and refresh the snapshot. |
| `POST /api/leads/<lead_id>/matches/<property_id>/select` | `select_matching_property` | Book a property (creates deal, sets lead `Booking`, property `Reserved`). |
| `POST /api/deals` | `create_deal` | Create a booking deal with agreed price/booking amount. |
| `GET /api/deals` | `list_deals` | Deal list (admin all, agents own). |
| `PATCH /api/deals/<deal_id>` | `update_deal` | Advance deal stage with lead/property sync and atomic rollback. |

**Public inquiries (1)**

| Route | Handler | Purpose |
|---|---|---|
| `POST /api/inquiries` | `public_inquiry` | Public lead capture: honeypot + consent + rate limit; assigns first agent; creates no account. |

**Team and notifications (7)**

| Route | Handler | Purpose |
|---|---|---|
| `GET /api/team` | `team` | Team roster with lead counts (admin). |
| `POST /api/team` | `team_create` | Admin: create a user (role admin/agent). |
| `PATCH /api/team/<user_id>` | `team_update` | Admin: edit/deactivate (last-admin protection). |
| `GET /api/notifications` | `notifications` | Current user's notifications (runs sync first). |
| `POST /api/notifications` | `create_user_notification` | Create an in-app notification (dedupe by deterministic id). |
| `PATCH /api/notifications/<notification_id>/read` | `mark_notification_read` | Mark one notification read. |
| `POST /api/notifications/read-all` | `mark_all_notifications_read` | Mark all of the user's notifications read. |

---

## 2. Backend modules — route registrars and domain modules (130 functions)

### 2.1 `backend/matching.py` (9) — property matcher

| Function | Purpose |
|---|---|
| `_number(value, default)` | Safe float coercion for scoring inputs. |
| `_integer(value, default)` | Safe integer coercion. |
| `_text(value)` | Trimmed string coercion. |
| `normalize_text(value)` | Lowercase, collapse punctuation/whitespace for comparison. |
| `normalize_property_type(value)` | Canonical property type via alias table (`flat`→`apartment`, …). |
| `location_matches(lead_location, property_location)` | Location equality after normalization (token-level match). |
| `type_matches(lead_type, property_type)` | Type equality with aliases (keeps `Flat`≠`Apartment` as distinct types). |
| `score_property(lead, prop)` | 0–100 match score: location 30 + budget 30 + type 20 + optional size/bedrooms 20 (renormalized when absent). |
| `match_properties(lead, properties, limit)` | Ranks available properties with reasons/unmet requirements; returns exact/alternatives/no_match buckets. |

### 2.2 `backend/scoring.py` (6) — conversion scorer

| Function | Purpose |
|---|---|
| `_load_model_bundle()` | Loads the trained model artifact from disk (cached). |
| `_load_metrics_json()` | Loads the model metrics JSON. |
| `get_active_model_version()` | Active model version string (or baseline fallback). |
| `predict(features)` | Runs the model → `{score, temperature, probability, factors, modelVersion}` (round-half-up). |
| `features_from_lead(lead)` | Extracts model features from a lead dict. |
| `metrics()` | Metrics payload for `GET /api/ml/metrics`. |

### 2.3 `backend/seed.py` (6) — demo data

| Function | Purpose |
|---|---|
| `_iso(value)` | Datetime → canonical UTC ISO string (or None). |
| `_local_now(now)` | UTC → Pakistan-local datetime. |
| `_add_months(value, months)` | Calendar-safe month addition for schedules. |
| `_slug(name)` | Name → URL/email slug. |
| `ensure_demo_users(conn, password_hasher, *, iterations)` | Inserts the 5 fictional demo accounts (idempotent). |
| `seed_demo_data(conn, *, csv_path, password_hasher, iterations, …)` | Seeds 60 synthetic leads + linked records: follow-ups, activities, deals/plans/payments, plus Phase 1 data (campaign `camp_winter` on ~1/3 of leads, priorities/preferences, 93 communications, 20 tasks, consent grant + one DNC opt-out). Reproducible via fixed RNG seed. |

### 2.4 `backend/property_routes.py` (16) — properties, matching, deals

| Function | Purpose |
|---|---|
| `apply_deal_stage(conn, existing_deal, stage)` | Transactional deal-stage transition: syncs lead status + property status, conflict checks, atomic rollback. |
| `resolve_lead_stage(conn, deal_stage)` | Maps a Deal stage onto the configurable lead pipeline: exact active name → won/lost-flag fallback for Closed Won/Closed Lost → None (skip the lead write). |
| `create_deal_record(conn)` | Builds and inserts a booking deal (lead `Booking`, property `Reserved`). |
| `register_property_routes(app)` | Registers the 12 property/matching/deal routes (§1.11) on the app. |
| `list_properties` · `create_property` · `get_property` · `update_property` · `delete_property` | Property CRUD (admin writes; delete blocked when linked to deal/payment; PATCH merges disjoint fields safely). |
| `matching_summary` | Dashboard buckets (exact/alternatives/no_match/error) in one scoped transaction. |
| `get_lead_matches` | Ranked matches for a lead (limit 1–50). |
| `refresh_lead_matches` | Re-runs and re-persists matching. |
| `select_matching_property` | Books the selected property (delegates to deal creation). |
| `create_deal` · `list_deals` · `update_deal` | Deal create/list/stage-update with lead↔deal↔property synchronization. |

### 2.5 `backend/public_routes.py` (2)

| Function | Purpose |
|---|---|
| `register_public_inquiry_routes(app)` | Registers the public inquiry route. |
| `public_inquiry` | `POST /api/inquiries`: honeypot + consent + rate-limit validation, assigns first active agent, creates the lead (no account). |

### 2.6 `backend/team_routes.py` (9) — team and notifications

| Function | Purpose |
|---|---|
| `register_team_routes(app)` | Registers `GET/POST /api/team` and `PATCH /api/team/<id>`. |
| `register_notification_routes(app)` | Registers the 4 notification routes. |
| `team` | Roster with per-user lead counts (admin). |
| `team_create` | Create user with role validation + password rules. |
| `team_update` | Edit/deactivate user; blocks removing the last active admin. |
| `notifications` | Current user's notifications after running sync. |
| `create_user_notification` | Insert a notification (deterministic-id dedupe). |
| `mark_notification_read` · `mark_all_notifications_read` | Mark one/all notifications read (owner-scoped). |

---

### 2.7 `backend/db.py` (4) — schema, connections, migrations

| Function | Purpose |
|---|---|
| `get_db()` | Request-scoped SQLite connection: row factory, foreign keys ON, 10s busy timeout, WAL for file DBs. |
| `close_db(_error)` | Teardown hook committing/rolling back and closing the request connection. |
| `ensure_column(conn, table, column, definition)` | Additive-only `ALTER TABLE … ADD COLUMN` (no-op if present) — the sole schema-mutation primitive. |
| `initialize_database(app)` | Runs `SCHEMA`, executes versioned atomic migrations recorded in `schema_migrations`, seeds an empty DB (demo users/leads + Phase 1 data), repairs stale child-owner fields; concurrency-safe via `BEGIN IMMEDIATE`. |
| *(module-level)* `SCHEMA`, `SCHEMA_VERSION` | Data, not functions: the full DDL string (25 tables + trigger + indexes; `schema_migrations` is created by `initialize_database`) and current schema version (3 — Phase 2 adds `Queued` + provider columns via the transactional `communications` rebuild). |

### 2.8 `backend/auth_routes.py` (16) — sessions, guards, rate limiting

| Function | Purpose |
|---|---|
| `register_auth_routes(app)` | Registers the 6 auth/session routes (§1.11) on the app. |
| `session_ttl_seconds(remember_me)` | Session lifetime: 7 days when remembered, 12 hours otherwise. |
| `client_ip_address()` | Client IP honoring `X-Forwarded-For` only when a trusted proxy is configured. |
| `_auth_rate_limit_key(scope)` | HMAC-scoped rate-limit bucket key (raw IP/credential never stored). |
| `enforce_auth_rate_limit(scope)` | Fixed-window failed-attempt counter → 429 when the limit is exceeded. |
| `clear_auth_rate_limit(scope)` | Resets the failure bucket after a successful auth. |
| `require_auth(fn)` | Decorator: accepts bearer token or session cookie, loads the user, else 401. |
| `wrapped()` | Inner resolver of `require_auth` that validates the session then invokes the endpoint. |
| `current_user()` | Returns the authenticated user row for the current request. |
| `require_admin()` | 403 unless the current user has role `admin`. |
| `login` · `register` · `current_session_user` · `logout` · `forgot_password` · `reset_password` | Auth/session endpoints (§1.11); shared validators, serializers, and password hashing are imported from `backend/app.py`. |

### 2.9 `backend/payment_routes.py` (7) — plans, installments, payments

| Function | Purpose |
|---|---|
| `register_payment_routes(app)` | Registers the 5 plan/payment routes (§1.11) on the app. |
| `get_visible_plan(conn, plan_id)` | Role-scoped installment-plan loader. |
| `get_plans` · `create_plan` · `get_installments` · `get_payments` · `record_payment` | Plan/payment endpoints (§1.11); `record_payment` keeps the `BEGIN IMMEDIATE` + idempotency-replay invariants. |

### 2.10 `backend/crm_routes.py` (38) — Phase 1 CRM endpoints

| Function | Purpose |
|---|---|
| `register_crm_routes(app)` | Registers the 32 Phase 1 CRM routes (§1.11) on the app. |
| `sync_lead_contact_clocks(conn, lead_id)` | Rebuilds `last_outbound_at`/`last_inbound_at`/`last_contact_at` from qualifying communications (Logged/Sent/Delivered/Read) + completed follow-ups; drafts/Failed excluded; called on communication create/edit/delete (with its `_latest` helper). |
| `_stage_payload(data, *, existing=None)` | Validates pipeline-stage create/update payload (name, position, color, won/lost/active flags); merges an existing row on PATCH. |
| `_task_values(data, existing=None)` | Merges+validates a task payload (handles both camelCase `dueAt` and stored `due_at`). |
| `_communication_values(data)` | Validates a communication payload (channel, direction, status, subject, body, outcome, occurredAt); the PATCH route merges the existing row (via its serializer) at the call site before calling this. |
| `get_pipeline_stages` · `create_pipeline_stage` · `update_pipeline_stage` · `delete_pipeline_stage` · `reorder_pipeline_stages` | Pipeline stage CRUD + atomic reorder (§1.11). |
| `get_tasks` · `create_task` · `update_task` · `complete_task` · `delete_task` | Task lifecycle (§1.11); `completedAt` stamped on create-as-completed. |
| `get_lead_communications` · `create_communication` · `update_communication` · `delete_communication` | Communication logging with consent/DNC gates; only these three mutations move contact clocks (§1.11). |
| `get_lead_consents` · `record_consent` | Consent history and Grant/Deny/Opt-out recording (§1.11). |
| `get_tags` · `create_tag` · `delete_tag` · `attach_lead_tag` · `get_lead_tags` · `detach_lead_tag` | Tag management; DELETE is admin-only (§1.11). |
| `get_campaigns` · `create_campaign` · `update_campaign` | Campaign CRUD (admin; FK-safe delete via `SET NULL`) (§1.11). |
| `get_automation_rules` · `create_automation_rule` · `update_automation_rule` · `get_automation_runs` | Stored automation rules and their run ledger (rules never execute server-side) (§1.11). |
| `get_sla_policies` · `create_sla_policy` · `update_sla_policy` | SLA policies computed from the oldest active task per priority (§1.11). |

### 2.11 `backend/channels/` (17) — Phase 2 provider adapters and sending routes

| Function | Purpose |
|---|---|
| `register_channel_routes(app)` | Registers `POST /api/communications/<id>/send`, `POST /api/webhooks/provider`, `GET /api/channels/status` (§1.11). |
| `send_communication` (route) | Re-checks DNC (403) + per-channel `Granted` consent (403), stamps `queued_at` and commits `Draft → Queued`, calls the adapter outside the transaction, then persists `Queued → Sent` (+ `provider`, `providerMessageId`, `communication_sent` activity, clock rebuild) or `Queued → Failed` (activity + 502). |
| `provider_webhook` (route) | HMAC-SHA256 signature check over the raw body (`X-EstateIQ-Signature`, secret `ESTATEIQ_WEBHOOK_SECRET`; fail-closed 503/401), then idempotent `delivered`/`failed` transitions, inbound `Received` records matched by `leadId`/email/phone, and STOP/UNSUBSCRIBE → `OptedOut` consent + DNC flip. |
| `get_channels_status` (route) | Read-only provider indicator for pipeline settings (never exposes secrets). |
| `resolve_adapter(channel)` | Live adapter when its env credentials exist, otherwise the deterministic `MockAdapter` (keyless fallback). |
| `adapter_status(webhook_configured)` | `{channels: {WhatsApp/SMS/Email: {provider, live}}, webhook: {configured}}` payload. |
| `_normalize_phone(value)` | Strips spaces/dashes/`+`/parens/dots so inbound webhook numbers match stored leads (mirrored in SQL for the column expression). |
| `_opt_out_keyword(body)` | Normalizes an inbound body and returns `STOP`/`UNSUBSCRIBE` when it is exactly an opt-out keyword. |
| `ChannelAdapter.is_configured` · `ChannelAdapter.send` | Adapter interface: `send(message) → provider_id`; subclasses set `name`/`channels`. |
| `SmsWhatsAppAdapter` (`twilio`) | Twilio REST sender for WhatsApp/SMS (`ESTATEIQ_TWILIO_*` env); raises `ProviderError`/`NotConfiguredError`. |
| `EmailAdapter` (`smtp`) | `smtplib` sender for Email (`ESTATEIQ_SMTP_*` env); mints an `smtp-<uuid>` provider id. |
| `MockAdapter` (`mock`) | Always configured; returns `mock-<communicationId>` so tests and demos need no credentials. |
| `OutboundMessage` (dataclass) | Frozen send payload: `communication_id`, `lead_id`, `channel`, `to`, `subject`, `body`. |

---

## 3. Backend tests (115 functions)

75 test cases + 40 helpers (`setUp`, `tearDown`, `_auth_headers`, payload builders). Test names are self-describing; each file's purpose:

| Suite | Test cases | What it covers |
|---|---|---|
| `test_backend.py` | 9 | Core API: session-cookie auth, health/auth scope, pagination compatibility, ML predict/filters/owner enforcement, installment plans + idempotent payments + delete protection, ML metrics/trained-model edge cases, follow-up completion activity, plan validation rollback. Helpers: `setUp`, `tearDown`, `_auth_headers`, `lead_payload`, `create_lead`. |
| `test_improvements.py` | 8 | Duplicate-lead guard (`allowDuplicate`), quick-log contact recording, reset-token secrecy, auth rate limiting with trusted proxy chain, forgot/reset flow, admin-only backup, CSV import with duplicate skipping, `lost_reason` on Closed Lost. Helpers: `setUp`, `tearDown`, `_auth`, `payload`. |
| `test_regressions.py` | 14 | Password-reset code secrecy/demo-mode disclosure, reset rate limiting, per-client failed-attempt counting, log-path credential redaction, `/auth/me` safe role, `lost_reason` blank unless Closed Lost, Closed-Won delete protection, reschedule keeps destination owner, matching-summary batching + agent scope, bootstrap shell counts in one request, half-score rounding parity with mock. Helpers: `make_app`, `auth`, `lead_payload`. |
| `test_new_features.py` | 13 | Matching rules (Flat≠Apartment, real zero price valid, invalid prices never earn budget, optional size not penalized, ranking/ties), property↔booking↔payment↔deal lifecycle, deal/lead/property sync + conflicts + delete release, sold-lead delete protection, concurrent property PATCH, invalid deal-stage atomic rollback, public inquiry rules, team last-admin protection, in-app notifications + customer response. Helpers: `setUp`, `tearDown`, `_auth`, `_property_payload`, `_lead_payload`, `patch`. |
| `test_migration.py` | 3 | Migration safety: failed migration on populated DB is atomic + retryable no-op; failed new migration rolls back all created schema on empty DB; concurrent initialization is serialized. Helpers: `make_app`, `snapshot`, `reject_column`, `run_migration`. |
| `test_phase1.py` | 18 | Phase 1: migration seeds (stages/SLA/tags/rules), bootstrap `crm` + `taskCounts`, stage lifecycle (rename moves leads, used-stage 409, agent 403), reorder validation, task lifecycle + agent scoping, communications (draft/consent gate/DNC block/opt-out clears), tags attach-detach + filter, campaign admin + filters, automation stored-not-executed + empty runs, SLA CRUD, new lead fields round-trip; review fixes: draft-safe contact clocks + edit/delete recompute, default stage = first active stage (leads + public inquiries), ≥1 active stage guard, deal-stage → lead-stage resolver, task created Completed stamps `completedAt`. Helpers: `setUp`, `tearDown`, `_auth_headers`, `_first_lead`. |
| `test_phase2.py` | 10 | Phase 2: send-site gate re-checks (consent 403, DNC 403 even with consent, non-draft 409, non-sendable channel/visibility 400/404), `Draft → Queued → Sent` observed mid-adapter via a second connection, provider failure → persisted `Failed` + 502, webhook signature rejection (401) and fail-closed without a secret (503), idempotent `delivered`/`failed` callbacks, inbound record + phone matching (202 on no match), STOP → `OptedOut` + DNC + subsequent send blocked, mock adapter determinism, `/channels/status` mock fallback, and the v2→v3 `communications` rebuild (Queued CHECK + provider columns + data preserved). Helpers: `setUp`, `tearDown`, `_auth_headers`, `_first_lead`, `_create_draft`, `_grant_consent`, `_send`, `_sign`, `_post_webhook`, `_activity_types`, `_communication_from_timeline`. |

---

## 4. Frontend core — `assets/js/` (195 functions)

Script order on every page: `icons → config → storage → utils → matching → api → auth → app → page script`.

### 4.1 `icons.js` (1)

| Function | Purpose |
|---|---|
| `EQ.icon(name, cls)` | Returns inline SVG markup for a Bootstrap-icon name from the generated `ICONS` map (with optional class). |

`config.js` defines data only (endpoints, option lists, storage keys) — no functions.

### 4.2 `utils.js` (57) — `EQ.utils` (U)

**Dates and formatting (24):** `parseDate`, `toISODate`, `localMonthKey`, `toDateTimeLocal`, `startOfDay`, `addDays`, `addMonths`, `daysBetween`, `isToday`, `formatDate`, `formatShortDate`, `formatTime`, `formatDateTime`, `relativeTime`, `dayLabel`, `formatNumber`, `formatCurrency` (PKR, compact), `formatBudget`, `formatPercent`, `pad`, `trimZeros`, `csvCell`, `parseCSV`, `whatsappLink`.

**DOM and UX (14):** `qs`/`qsa` (querySelector helpers), `html` (safe container swap), `on` (delegated events), `debounce`, `setLoading` (button busy state), `param`/`setParams` (URL query read/write), `icon`, `toast` (notifications), `confirm` (promise-based confirm modal — internals `finish`, `onOk`, `onHide`), `emptyState`, `renderPagination`.

**Badges and visuals (15):** `esc` (HTML escape), `uid`, `initials`, `avatarColor`, `avatar`, `tempFromScore`, `tempBadge`, `statusBadge`, `followupIcon`, `followupStatus`, `followupBadge`, `paymentBadge`, `scoreBar`, `scoreRing`, `propertyImage`.

**Reporting (2):** `exportCSV` (client-side download), `chartTheme` (recharts palette).

### 4.3 `storage.js` (13) — `EQ.storage`

| Function | Purpose |
|---|---|
| `get` / `set` / `remove` | JSON-safe `localStorage` access with fallback. |
| `getSession` / `setSession` / `removeSession` | Session read/write/remove with expiry (`remember` picks localStorage vs sessionStorage). |
| `sessionChannel(key)` | Which store currently holds the session (`ls`/`ss`/none). |
| `parse`, `removeFrom` | Internal: safe JSON parse and store-specific delete. |
| `nameForeign`, `namePayload`, `writeNameSession`, `clearNameSession` | Legacy-name session migration: reads pre-rename keys, rewrites/removes them. |

### 4.4 `auth.js` (12) — `EQ.auth`

| Function | Purpose |
|---|---|
| `current()` | Current signed-in user (expiry-checked against the stored token). |
| `refresh(prefetched)` | Revalidates the session against `/auth/me`. |
| `login(email, password, rememberMe)` | Signs in; stores session; returns the user. |
| `register(details)` | Creates an account (agent role) and signs in. |
| `logout()` | Ends the session (server revoke) and clears storage. |
| `requireAuth()` | Redirects to `login.html` unless a valid session exists; returns the user. |
| `isAdmin()` / `canManageTeam()` | Role gates used by pages and the sidebar. |
| `safeUser`, `sessionRemembered`, `sessionExpiry`, `isExpired` | Internal: strips a user to safe fields; computes/remembers session expiry (7d remembered, 12h tab). |

### 4.5 `app.js` (8) — `EQ.app` shell

| Function | Purpose |
|---|---|
| `init()` | Renders the sidebar/topbar shell, binds nav/logout, then calls `EQ.api.getBootstrap()` (sets follow-up/task badges, unread dot, applies `crm` config). |
| `sectionLinks(user, active)` | Builds the nav items (incl. task badge, admin-only Campaigns/Pipeline links) filtered by role. |
| `shellMarkup(...)` | Full sidebar + topbar HTML for the current page title. |
| `setHeading(title, subtitle, eyebrow)` | Updates the page header in place. |
| `setActions(html)` | Renders page-header action buttons. |
| `content()` | The `#pageView` container element pages render into. |
| `user()` | Shortcut to `EQ.auth.current()`. |
| `applyCrmConfig(crm)` | Splices admin-configurable stage names into `EQ.CONFIG.options.statuses` (so every stage dropdown matches the pipeline) and stores `EQ.crm` (tags/campaigns/SLA/options). Called on bootstrap success **and** failure (fallback defaults). |

Also exported: `EQ.app.ready` — a promise resolving after bootstrap settles, which pages await before first render.

### 4.6 `api.js` (87) — `EQ.api` live API layer

Live-only adapter: every method issues `fetch` to `/api/...` with bearer/session auth; the browser mock database was removed. Internals:

**Internals (4):** `mode` (always `'api'`), `request(method, path, payload, requestOptions)` (the single fetch dispatcher; carries `Authorization`, `X-EstateIQ-Token`, and optional custom headers such as `Idempotency-Key`), `queryString` (filter → query string), `predictionFeaturesFromLead` (feature extraction for `POST /ml/predict`).

**Public methods (83)** — grouped by domain (each shows its live endpoint):

| Domain | Methods |
|---|---|
| Session (6) | `login` (`POST /auth/login`), `register`, `logout`, `getCurrentUser` (`GET /auth/me`), `forgotPassword`, `resetPassword` |
| Bootstrap/shell (1) | `getBootstrap` (`GET /bootstrap` → user + counts + `crm`) |
| Leads (9) | `getLeads`, `getLeadsPage`, `getLead`, `saveLead` (create), `updateLead`, `deleteLead`, `importLeads`, `quickLogLead`, `predictLead` |
| ML (1) | `getModelMetrics` |
| Follow-ups (5) | `getFollowups`, `createFollowup`, `updateFollowup`, `completeFollowup`, `getActivities` |
| Pipeline — Phase 1 (5) | `getPipelineStages`, `createPipelineStage`, `updatePipelineStage`, `deletePipelineStage`, `reorderPipelineStages` |
| Tasks — Phase 1 (5) | `getTasks`, `createTask`, `updateTask`, `completeTask`, `deleteTask` |
| Communications — Phase 1 (4) | `getCommunications`, `createCommunication`, `updateCommunication`, `deleteCommunication` |
| Sending — Phase 2 (2) | `sendCommunication` (`POST /communications/{id}/send`), `getChannelStatus` (`GET /channels/status`) |
| Consent — Phase 1 (2) | `getConsents`, `recordConsent` |
| Tags — Phase 1 (6) | `getTags`, `createTag`, `deleteTag`, `attachLeadTag`, `detachLeadTag`, `getLeadTags` |
| Campaigns — Phase 1 (3) | `getCampaigns`, `createCampaign`, `updateCampaign` |
| Automation — Phase 1 (4) | `getAutomationRules`, `createAutomationRule`, `updateAutomationRule`, `getAutomationRuns` (stored-only) |
| SLA — Phase 1 (3) | `getSLAPolicies`, `createSLAPolicy`, `updateSLAPolicy` |
| Properties (5) | `getProperties`, `saveProperty`, `updateProperty`, `deleteProperty`, `getMatchingSummary` |
| Matching/deals (6) | `getMatches`, `refreshMatches`, `selectMatch`, `createDeal`, `getDeals`, `updateDeal` |
| Plans/payments (5) | `getPlans`, `createPlan`, `getInstallments`, `getPayments`, `recordPayment` |
| Team (4) | `getUsers`, `getTeam`, `saveTeamMember`, `updateTeamMember` |
| Notifications (3) | `getNotifications`, `markNotificationRead`, `markAllNotificationsRead` |
| Public/misc (3) | `submitInquiry`, `downloadBackup`, `resetDemo` |

### 4.7 `matching.js` (9) — browser-side matcher (parity with `backend/matching.py`)

`number`, `integer`, `text`, `normalize`, `normalizeType`, `locationMatches`, `typeMatches`, `scoreProperty`, `matchProperties` — same scoring rules (location 30 / budget 30 / type 20 / size+bedrooms 20) used for live preview before the API responds.

### 4.8 `auth-page scripts` (11)

| File | Functions |
|---|---|
| `login.js` (3) | `destination` (post-login redirect), `showError`, `clearError`. |
| `register.js` (2) | `showError`, `clearError`. |
| `forgot.js` (3) | `showStep` (email → code → new password wizard), `showError`, `showNotice`. |
| `public-inquiry.js` (3) | `field`, `message`, `numberOrNull` — public inquiry form validation/submit. |

---

## 5. Page scripts — `assets/js/pages/` (121 functions)

Each page awaits `EQ.app.ready` before first render so admin-configured stages are applied.

### 5.1 `dashboard.js` (10)

| Function | Purpose |
|---|---|
| `render(leads, followups, users, activities, extra)` | Builds the dashboard: metric cards, stage pipeline, follow-up/lead/activity lists, matching counts, team block. |
| `metric(icon, tone, label, value, foot)` | One KPI card. |
| `leadRow` · `followupRow(f, leadMap)` · `activityRow(item)` | Table/row builders for the dashboard lists. |
| `getMonthKeys(count)` | Last-N-months labels for the trend chart. |
| `matchingCountsFor(leads)` | Exact/alternatives/no-match buckets for visible leads. |
| `renderTeam(users, leads)` | Admin team-performance block (lead counts per agent). |
| `optionalResource(name, promise)` | Non-blocking resource loader (dashboard still renders if one call fails). |

### 5.2 `leads.js` (8)

| Function | Purpose |
|---|---|
| `loadLeads()` | Fetches the filtered/sorted/paginated page from the API. |
| `render()` | Lead table + filter bar (stage, status, temperature, source, agent, tag, campaign, priority, DNC) + temperature counts. |
| `row(lead)` | One lead row: stage select, temperature pill, **priority pill**, **DNC badge**, score, budget, actions. |
| `filtersFor()` | Collects current filter state → API args (incl. `tagId`, `campaignId`, `priority`, `doNotContact`). |
| `leadExportColumns()` | Column definition for CSV export of the filtered set. |
| `slaBadge` · `userName` · `value` | Small cell helpers (SLA/first-response badge, agent name, generic cell accessor). |

### 5.3 `lead-detail.js` (18)

| Function | Purpose |
|---|---|
| `render()` | Full detail layout: profile, stage/priority controls, panels, unified timeline. |
| `reload()` | Parallel fetch of lead + follow-ups + activities + matches + deals + plans + tasks + communications + consents + tags + users (11 calls with `.catch` fallbacks), then re-renders. |
| `preferencesPanel` | Contact preferences form + consent history + **DNC switch** (with confirm). |
| `savePreferences` | Persists preferred channel/language/priority/nextAction via `updateLead`. |
| `tagsPanel` | Attached tags with attach/detach/create controls. |
| `communicationsPanel` | Unified timeline section + **log communication** modal (channel/direction/status/body), Phase 2 **Send** button on outbound drafts, delivery-status pill, and delete. |
| `commStatusPill` · `canSendCommunication` | Phase 2 display helpers: colored status pill; Send is limited to `Draft` + `Outbound` + WhatsApp/SMS/Email for the lead owner/admin. |
| `tasksPanel` · `taskItem` | Open tasks list with complete/delete + create-task modal. |
| `timelineRow` | Merged timeline row (activities + communications, sorted newest-first). |
| `quickLogPanel` | Quick contact log form (updates `lastContactAt`/`lastOutboundAt`). |
| `matchingPanel` | Property matches with select/refresh. |
| `openSchedule` | Schedule follow-up modal. |
| `priorityPill` · `activityIcon` · `ownerName` · `scheduledItem` | Display helpers. |

### 5.4 `followups.js` (8)

`render` (reminder list + bucket tabs + filters), `filterRows`, `row(f)` (reminder row with actions), `openModal(f)` (create/edit reminder), `openComplete(f)` (complete modal with customer response), `reload`, `leadMap` (id→lead lookup), `findUser` (id→name).

### 5.5 `tasks.js` (10) — task center

`render` (metric cards + status tabs + table), `filterRows` (status/priority/type/search), `row(t)` (task row with complete/delete), `openCreate` (new-task modal), `reload`, `priorityPill`, `leadMap`, `findUser`, `isOpen` (Pending/InProgress), `isOverdue` (past due & open).

### 5.6 `campaigns.js` (5)

`render` (campaign card grid with lead counts), `card(c)` (one campaign card), `statusPill`, `openModal(c)` (admin create/edit), `reload`.

### 5.7 `pipeline.js` (5) — admin settings

`render` (stages table + SLA form + tags + automation rules), `stageRow(s, index)` (row with move-up/down, edit, delete), `openStageModal(s)` (add/edit stage), `moveStage(id, delta)` (reorder via API), `reload`.

### 5.8 `lead-form.js` (11) — create/edit lead

`render` (form with stage/priority/campaign selects), `defaults`, `field(name)`, `options`, `inputValue`, `save(event)` (validate → create/update; duplicate prompt with `doSave(allowDuplicate)`), `doSave`, `updatePreview` (live score preview), `paintPreview` / `paintUnavailable` (prediction display), `syncLostReason` (shows lost-reason only on Closed Lost).

### 5.9 `properties.js` (13)

`render`, `row(p)` (inventory row), `form(p)` (admin add/edit modal), `payload()` (form → API object), `save()`, `remove(id)`, `reload`, `options`, `val`/`numberVal` (form readers), `propTitle`/`propImage`/`propFeatures` (display helpers).

### 5.10 `payments.js` (17)

`render` (plans table + payment ledger), `planRow(plan)`, `paymentRow(p)`, `openPlan(planId)` (schedule modal with installment list), `openPayment(inst)` (record-payment modal), `updatePlanPreview` (live totals in the modal), `exportCSV`, `reload`, `planStatus`, `sortedPayments`, `dueAmount`, `isOverdue`, `sumPaid`, `sumOutstanding`, `getLead`, `newIdempotencyKey` (safe payment retries), `value` (cell helper).

### 5.11 `analytics.js` (8)

`render` (funnel, trends, source/agent tables, lost-reason table, model metrics), `monthSeries(leads)` (per-month created/won buckets), `inRange(lead)` (date-window filter), `lostReasonTable(leads)`, `exportReport(leads)` (CSV), `label`/`value`/`callback` (local chart/table helpers).

### 5.12 `notifications.js` (2)

`render` (notification list grouped with type icons + mark-all), `reload`.

### 5.13 `team.js` (8) — admin

`render` (roster table), `form(m)` (add/edit member modal), `payload()`, `save(event)`, `update(id, patch)` (edit/deactivate), `reload`, `val`/`checked` (form readers).

---

## 6. Totals

| Layer | Files | Functions |
|---|---|---|
| Backend production (`backend/*.py`, excl. tests) | 11 | **193** (incl. 82 route handlers) |
| Backend tests | 6 | **93** (65 cases + 28 helpers) |
| **Backend total** | 17 | **286** |
| Frontend core (`assets/js/*.js`) | 9 | **195** |
| Frontend page scripts (`assets/js/pages/*.js`) | 13 | **121** |
| Frontend auth/public page scripts | 4 | **11** |
| **Frontend total** | 26 | **327** |
| **Grand total** | 43 | **613** |

Companion documents: `docs/API_CONTRACT.md` (request/response contracts), `docs/DATABASE_DOCUMENTATION.md` (schema and data dictionary).
