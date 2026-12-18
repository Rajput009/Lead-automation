# Production-readiness review and remediation

**Date:** 11 December 2026
**Scope:** the whole repository — Flask/SQLite API, browser frontend, Node static/proxy server, ML scoring, tests, packaging, and documentation.
**Starting point:** a well-tested local prototype (49 frontend + 45 backend tests) whose own review document concluded it was *"a local/FYP prototype, not a production system."*

This document records what stopped it being production-ready, what was changed, and what remains.

---

## Executive summary

The prototype's *behaviour* was carefully built and tested: authorization, payment idempotency, ownership transfer, and destructive-action guards were all enforced server-side with regression coverage. The problems were **structural and operational**, not a lack of features:

| Area | Before | After |
|---|---|---|
| Backend structure | one 2,260-line `app.py` with inside-function cross-imports | layered package: routes → services → database → support |
| Schema changes | `CREATE IF NOT EXISTS` + ad-hoc `ALTER` on every start | versioned, transactional migrations with a legacy baseline |
| Errors | `{ message }` only | `{ message, code }` with stable codes |
| Config | scattered `os.environ` reads inside the factory | one validated `config.py`; production refuses unsafe defaults |
| Production bootstrap | always seeded the **published demo admin/passwords** | seeding off by default in production; explicit `create-admin` CLI |
| Password policy | length 8–1024 only | configurable length, common-password list, no email/name, cost upgrade on login |
| Sessions | cookie never `Secure`; token stored in JS storage | `Secure` flag supported; `httpOnlySessions` mode removes the token from JS |
| Security headers | only `nosniff` on some responses | CSP, frame, referrer, permissions, HSTS (behind HTTPS), request ids |
| Observability | ad-hoc log lines, no health detail | structured JSON request logs, liveness + readiness with schema status |
| Backups | copied a live WAL file (risk of a torn snapshot) | SQLite backup API (consistent snapshot) in API and CLI |
| Deployment | README "use gunicorn" | Dockerfile, compose + Caddy TLS, `.env.example`, CI pipeline, operator CLI |
| Tests | 94 | **141** (88 backend, 53 frontend) |

---

## Findings, by risk

Each finding lists the risk, the change, and how it is verified.

### F1 — Critical · Deployment would have booted with published administrator credentials

An empty database was always seeded with `admin@estateiq.com / Admin@123` and four more accounts.
**Change:** seeding is now controlled by `ESTATEIQ_SEED_DEMO_DATA` (default on for local use, required `0` in production). `ESTATEIQ_ENV=production` aborts startup if demo seeding, demo reset, a default rate-limit secret, or a non-`Secure` cookie are configured. `python -m backend.cli create-admin` bootstraps the first real administrator against the same database.
**Verified:** `ProductionConfigTests` (refuses demo defaults; starts with zero users; clean 401/503 with no users).

### F2 — Critical · Configuration was implicit and unvalidated

43 `os.environ.get` calls were spread through the factory and helper functions; a typo silently fell back to a default.
**Change:** `backend/config.py` reads every tunable once, fails fast on non-integer values, and exposes `is_production()`. Startup validation (`_validate_production_config`) refuses unsafe production settings with an explicit list.
**Verified:** `ProductionConfigTests.test_production_refuses_insecure_cookies`, `...refuses_demo_defaults`.

### F3 — High · Session token readable by JavaScript; cookie never `Secure`

The bearer token was persisted in `localStorage`/`sessionStorage`/`window.name`, and the HttpOnly mirror cookie lacked `Secure`, so it would travel over plain HTTP.
**Change:** the cookie is `Secure` when `SESSION_COOKIE_SECURE` is set (also added to HSTS responses). A new `httpOnlySessions` frontend mode keeps the token **out of JavaScript entirely** — the browser then authenticates with the HttpOnly cookie via `credentials: 'include'`, so an XSS payload has nothing to steal. Password changes now revoke all sessions for that account, and login transparently re-hashes under-cost hashes.
**Verified:** `HardeningTests.test_secure_cookie_flag_follows_configuration`, `test_password_change_revokes_existing_sessions`, `test_login_upgrades_a_cheap_stored_hash`.

### F4 — High · No content-security policy; XSS impact amplified by token storage

No CSP was sent for the HTML or the API responses.
**Change:** a strict policy (`default-src 'self'; script-src 'self'; object-src 'none'; frame-ancestors 'self'`) is sent by both the Flask API and the Node static server. The UI already ships no inline scripts or inline handlers, so the policy needed no HTML rewrites. `X-Frame-Options`, `Referrer-Policy`, and `Permissions-Policy` accompany it.
**Verified:** backend `test_security_headers_are_present`; frontend `tests/security-headers.test.cjs` asserts the header **and** that the HTML contains no inline `<script>`.

### F5 — High · 2,260-line module with circular, function-local imports

`backend/app.py` held the schema, helpers, every route, and the factory. Sibling modules (`property_routes`, `team_routes`, `public_routes`) imported *from it inside functions* to dodge a cycle, which also caused a subtle bug (two copies of `ApiError`).
**Change:** a layered package with one-directional imports:

```
routes/  →  services/  →  database/  →  support/
                 ↘ scoring / matching
```

- `backend/routes/*` — 9 domain modules, each a `register_*_routes(app)` function; no route imports another route.
- `backend/services/deals.py` — the lead/property/deal state machine that `leads.py` and `properties.py` both needed.
- `backend/database/*` — schema, migrations, connection + `transaction()`.
- `backend/support/*` — constants, validation/auth/serialization, password policy.
- `backend/app.py` — 148-line factory.
- Compatibility shims (`backend/property_routes.py`, etc.) keep external imports working.

**Verified:** the full pre-existing suite passes unchanged in behaviour; `pyflakes` is clean for the package.

### F6 — High · "Migrations" were not migrations

The schema was re-declared with `CREATE TABLE IF NOT EXISTS` on every start, with additive `ALTER`s applied unconditionally and a single hard-coded `SCHEMA_VERSION = 1`.
**Change:** `backend/database/migrations.py` runs ordered, versioned migrations through schema version 4, each inside `BEGIN IMMEDIATE`, recording `(version, description, applied_at)`. A pre-`description` `schema_migrations` table is upgraded additively before any row is written, and a legacy database's baseline executes the idempotent `SCHEMA` before migration steps so newer tables (`password_resets`, `auth_rate_limits`) exist before their indexes are created. Concurrency is handled by re-checking under the write lock, and failures roll back to the previous version.
**Verified:** `test_migration.py` (atomic rollback on a populated database, rollback of a brand-new schema, serialized concurrent initialization, upgrade from an older `schema_migrations` shape, and legacy database missing newer tables) plus `schema_status` surfaced on `/api/health`.

### F7 — Medium · Not deployable as shipped

The only documented path was two terminal commands with the Flask development server; no WSGI entry point, container, proxy config, env template, or CI.
**Change:** `backend/wsgi.py`, a multi-stage `Dockerfile` (non-root user, healthcheck, tini) that ships `ml/pipeline.py` and `ml/__init__.py` beside the model artifact so scoring works inside the image, `docker-compose.yml` + `deploy/Caddyfile` for automatic TLS, `tools/start.sh`, `.env.example`, and a CI pipeline (lint, tests, coverage gate, image build + production-mode health and scoring smoke checks) shipped as `docs/ci-workflow.example.yml`; copy it to `.github/workflows/ci.yml` to enable GitHub Actions (it is kept out of the repository tree because the automation token used here cannot create workflow files). The example container smoke test runs with `ESTATEIQ_ENV=production`, `ESTATEIQ_SEED_DEMO_DATA=0`, and `ESTATEIQ_COOKIE_SECURE=1`.
**Verified:** `docker-compose.yml` and the workflow parse as YAML; `start.sh` passes `sh -n`; the live app was started and exercised through the proxy in this environment.

### F8 — Medium · Backups could be inconsistent

`GET /api/backup` streamed the live `.sqlite3` file, which with WAL enabled can be a torn snapshot.
**Change:** both the API and `backend.cli backup` use the SQLite backup API, then checkpoint to a single file.

**Verified:** `test_backup_is_a_consistent_snapshot` restores the downloaded bytes and runs `PRAGMA integrity_check`.

### F9 — Medium · Error responses were not machine-readable

Every failure returned only `{ message }`, so clients had to parse prose.
**Change:** `backend/errors.py` centralises handlers and attaches stable `code` slugs. Unknown-route 404s and 405s now return JSON too (never an HTML page).

**Verified:** `test_errors_include_machine_readable_codes`.

### F10 — Medium · No production observability

Logs were unstructured and un-correlated; `/api/health` returned no schema or version detail.
**Change:** a request-id-aware `estateiq.request` logger emits one JSON line per API call with duration and acting user; `/api/health/live` and `/api/health` (database + schema + model version) support orchestrator probes; `X-Request-Id` is echoed to clients.

**Verified:** `test_request_id_is_returned_and_honoured`, `test_health_reports_schema_version_and_liveness`.

### F11 — Medium · Password policy and recovery gaps

Only a length check existed; recovery tokens had no delivery mechanism and admins had no supported way to bootstrap an account.
**Change:** `backend/support/passwords.py` adds a configurable minimum length, a common-password denylist, rejection of the account's email or name inside the password, and rehash-on-login. The remaining email-delivery gap is documented and deliberately not exposed as self-service.

**Verified:** `PasswordPolicyTests` and `HardeningTests.test_registration_enforces_password_policy`.

### F12 — Low · Housekeeping

Unused imports (`sys`, `time`, `hmac` in places), duplicate constants (`DEAL_STAGES` defined in two modules), dead compatibility aliasing for `__main__`, and a test that depended on `backend.app.secrets`.
**Change:** cleaned up; `pyflakes` clean; the compatibility surface (`ensure_column`, `iso_datetime`, shims) is explicit and documented rather than accidental.

---

## Round 2 — defects found by adversarial testing

After the structural work, the API was probed for bugs rather than reviewed for
smells: cross-tenant reads, state-machine shortcuts, write-from-`GET`, input
coercion, and unhandled exceptions. Fourteen malformed-input probes produced
**no** 5xx responses (validation is sound), but the probes surfaced seven real
defects.

### B1 — High · Agents could confirm another agent's lead by contact details

`find_duplicate_lead` searched **all** leads, so creating a lead with a phone
number returned *"A lead with this phone already exists: Junaid Akhtar (added
2026-12-09)"* to an agent who could not read that lead (`GET` correctly returned 404).
**Change:** duplicate detection is owner-scoped for agents (admins keep the full
detail), and the agent-facing message never includes the other record's name or date.
**Verified:** `test_agent_cannot_learn_another_agents_lead_through_duplicate_errors`, `test_admin_still_gets_duplicate_detail`.

### B2 — High · A completed sale could be reopened, re-reserving sold inventory

Patching a `Closed Won` deal to `Booking` (or the lead's status likewise) moved the
property from `Sold` back to `Reserved`, allowing a second buyer to book a unit
that had already been sold.
**Change:** `apply_deal_stage` treats `Closed Won` as terminal: moving a won deal to
any other stage (including `Closed Lost`) returns 409. Both the deal route and the
lead-status route go through the same service, so neither can release a sold unit.
**Verified:** `test_closed_won_deal_cannot_be_reopened_or_unsell_the_property`
(reopening to `Booking` or `Closed Lost` via either the deal or lead endpoint).

### B3 — High · Anyone who could reach the app received an authenticated agent seat

`POST /api/auth/register` was always open, and a fresh account could read the team
directory and create leads.
**Change:** self-registration is off by default (`ESTATEIQ_ALLOW_SELF_REGISTRATION`),
returns `403 registration_disabled`, and is refused outright under
`ESTATEIQ_ENV=production`. Staff accounts are created by an admin or the CLI.
**Verified:** `test_self_registration_is_disabled_by_default`, `test_production_refuses_open_self_registration`.

### B4 — Medium · Every public inquiry landed on one agent

Assignment used `ORDER BY name LIMIT 1`; four consecutive inquiries all went to Ayesha.
**Change:** least-loaded round-robin across active agents by open-lead count.
**Verified:** `test_public_inquiries_are_spread_across_active_agents`.

### B5 — Medium · The team directory exposed contact details to every agent, unpaginated

`GET /api/users` ignored pagination when called without parameters and returned every
active user's email and phone to any authenticated agent.
**Change:** agents receive only `id, name, role, title, active` (enough for the
assignment pickers, which now also order by workload); administrators keep the full,
paginated directory. Implemented with a `transform` hook on `pagination_envelope`
so the legacy array and the paginated envelope stay consistent.
**Verified:** `test_agent_directory_hides_contact_details_but_keeps_assignment_data`.

### B6 — Medium · `GET` requests wrote to the database

`GET /api/leads/{id}/matches` and `GET /api/matching-summary` computed matches and
`INSERT`ed them, taking a write lock on a page-view path and making retries non-idempotent.
**Change:** `GET` returns persisted matches when present and otherwise computes in
memory without writing; persistence happens only in `POST …/matches/refresh`.
**Verified:** `test_matching_endpoints_do_not_write_on_get`.

### B7 — Low · Silent data loss and meaningless predictions

Unknown lead fields (e.g. a `budgetMinimum` typo for `budgetMin`) were discarded and the
request still returned 200; `/ml/predict` stringified non-text categories (`{"source": ["a"]}`)
into a meaningless category and answered `0% / Cold`.
**Change:** unknown lead fields are rejected with the offending names; non-text
(or over-long) categorical scoring inputs are rejected. Unseen *string* categories
remain supported, because the existing suite documents them as an intended
what-if preview.
**Verified:** `test_unknown_lead_fields_are_rejected_instead_of_silently_dropped`, `test_prediction_rejects_non_text_categories_but_allows_unseen_ones`.

### Checked and found sound

Concurrent double-payment on one installment (two of three parallel requests with
different idempotency keys correctly receive 409; the balance never exceeds the
installment), `NaN`/`Infinity`/negative numeric input, and 26 malformed-input
probes across leads, properties, follow-ups, payments, team, deals and inquiry
endpoints (all return 4xx with a code; none produce a 500 or an unhandled exception).

---

## Round 3 — performance work (measured at 20,000 leads)

The plumbing was correct but slow in four distinct ways. Each was profiled with
`cProfile`, fixed, and re-measured with `tools/benchmark.py` (synthetic database,
`--leads 20000 --iterations 10`, p50 / p95). Tests and the security fixes from
Rounds 1–2 are unchanged and still green.

| Path | Before | After | Change |
|---|---|---|---|
| `POST /api/leads/import` (200 rows) | 5,979 ms | 57 ms | **105×** |
| `GET /api/leads/q=<phone or email>` | 26 ms | 3 ms | **8.7×** |
| `GET /api/leads` (legacy unbounded array) | 573 ms | 287 ms | 2.0× (and capped) |
| `GET /api/leads?fields=summary` (all rows) | 573 ms | 295 ms | 1.9×, 40% smaller payload |
| `GET /api/leads` (page 1) | 12.7 ms | 3.5 ms | 3.6× |
| `GET /api/followups?status=Pending` | 78 ms | 76 ms | unchanged, now bounded |
| `GET /api/notifications` | 12.6 ms | 6.2 ms | 2.0× |
| Wire size, `/api/leads` page 1 | 19.6 KB | 3.4 KB | 5.8× (gzip) |
| Wire size, every lead (dashboard/analytics) | 13.7 MB | 0.9 MB | **15×** |

### P1 — Scoring ran once per row, inside import

`predict()` costs ~6 ms per call regardless of input size, and the import loop
called it once per row: 200 rows spent 1.2 s in the model and the rest in
per-call pandas/sklearn overhead. `scoring.predict_many()` performs a single
`predict_proba` over a DataFrame; `save_predictions()` applies the results in one
pass after the batch is inserted (`insert_lead_record(..., score=False)`).
200 rows of scoring: **1,180 ms → 6.8 ms**, with byte-identical predictions
(asserted in `test_predict_many_matches_repeated_single_predictions`).

### P2 — Duplicate detection normalised the column instead of the value

`find_duplicate_lead()` matched phones with
`replace(replace(…phone…)) LIKE '%391234567%'`. A function on the column
disqualifies every index, so each imported row rescanned the lead table — this,
not the model, was the real import cost. Migration 4 adds `leads.phone_key`
(the last ten digits, written on every insert and update) with an index; the
lookup is now an equality probe. Formatting variants (`+92 300…`, `0300-…`,
`0300555…`) all resolve to the same key.

The security property from Round 2 is preserved: agent-scoped duplicate checks
still filter by `agent_id`, so an agent cannot confirm that another agent owns a
number.

### P3 — Every list was unbounded, and the UI relied on it

Dashboard, analytics, payments and follow-ups each fetched the entire lead *and*
follow-up collections, then filtered in JavaScript. At 20,000 leads that is a
13.7 MB response per dashboard load. Now:

* `GET /api/leads?fields=summary` returns a projection (no notes, factors or
  probability) — the fields those screens actually read.
* `EQ.api.getAllLeads()` / `getAllFollowups()` walk bounded pages instead of
  requesting everything. Lead aggregates use `fields=summary` pages of up to
  5,000 rows and continue until `hasNext` is false — there is no silent
  5,000-row cap; callers that need a hard bound can pass an explicit `max`.
* The legacy array shape is capped by `MAX_UNBOUNDED_ROWS` (default 10,000) and
  reports `X-EQ-Result-Truncated: true`, so one request cannot exhaust a worker.
  `MAX_UNBOUNDED_ROWS` is an `ESTATEIQ_*` environment variable.

### P4 — The proxy sent 13 MB of JSON uncompressed

`tools/dev-server.mjs` now gzips proxied API responses and text assets. JSON at
CRM scale is ~9–12× redundant; a dashboard payload drops from 13.7 MB to 0.9 MB.
Compression is skipped for binary assets and for clients that do not send
`Accept-Encoding: gzip`.

### P5 — Smaller wins

* **Search** now branches on input: a phone number is an indexed `phone_key`
  equality, an email is an indexed prefix, and only free text scans
  (case-insensitive) across name/location/title/source/email.
* **Indexes** (migration 3): agent+status, status, temperature, source, email,
  phone, follow-up status/due, agent workload, payments, installments, properties.
* **Notifications**: the per-request sweep replaced N `UPDATE`s with one
  `executemany`, and the pending-first ordering is now sargable, so the planner
  can stop at the page limit instead of sorting every follow-up.
* **Concurrency**: `start.sh` passed `--threads 4` without `--worker-class
  gthread`; the default `sync` worker ignores threads, so one slow import blocked
  every request on that worker. Fixed.

Regression coverage: `backend/test_performance.py` (9 tests — batch scoring
equivalence, phone-key normalisation and write-path consistency, formatting-
insensitive duplicate detection, self-edit, import batching and in-batch
duplicates, summary projection, response ceiling, index presence) and
`tests/mock-api.test.cjs` (bounded page walking for leads and follow-ups).
`tools/benchmark.py` is the repeatable before/after harness.

### Still open on performance

1. **Offset pagination.** `LIMIT ? OFFSET ?` degrades on deep pages (page 40 is
   fine; page 4,000 is not). Keyset pagination on `(created_at, id)` is the fix.
2. **`COUNT(*)` per list request.** Cheap now, but a materialised counter or a
   cached total is the next step for large tenants.
3. **Server-side aggregates.** Dashboard, analytics, follow-ups and payments
   still compute totals in the browser by walking every page; a
   `/api/reports/summary` endpoint would remove the multi-request walk and its
   deep-offset latency.
4. **Free-text search** is a table scan by nature. Full-text search
   (SQLite FTS5, or Postgres `tsvector`) is required for large datasets.

---

## Architecture decisions

| Decision | Rationale | Trade-off |
|---|---|---|
| Keep SQLite, isolate it behind `database/` | Zero operational footprint for a single-agency CRM; WAL + `BEGIN IMMEDIATE` is correct for moderate write rates. | Single writer. Moving to Postgres means rewriting `db.py` and the repositories, not the routes. |
| No ORM | The schema is small, the constraints are valuable, and explicit SQL keeps authorization predicates visible in code review. | More boilerplate; manual migration authoring (now versioned). |
| `ApiError` as the single expected failure type | One handler, one response shape, tests assert on status + code. | Non-`ApiError` exceptions must be trusted to be genuine bugs (they 500 and log). |
| Two-process deployment behind one proxy | Reuses the existing same-origin proxy that the prototype already depended on; avoids CORS entirely. | A reverse proxy is part of the deployment; documented in `DEPLOYMENT.md`. |
| Frontend stays dependency-free ES5 | No build step, tiny attack surface, CSP-friendly. | No module system; `config.js` is the contract. |

---

## Remaining work, ordered by risk

These are *not* done and are called out so nobody assumes they are.

1. **Authentication abuse beyond IP fixed-windows.** Current limits are per client IP per endpoint. Add per-account lockout with exponential backoff and alerting on distributed attempts; consider a WAF in front.
2. **Password recovery delivery.** The API issues a token but does not send email. Wire a transactional provider before enabling `/api/auth/forgot` for real users.
3. **Off-host backup automation and restore drills.** The primitives exist (CLI backup, consistent snapshot); scheduling, retention, encryption, and a rehearsed restore are platform work.
4. **Rate-limit store.** Counters live in SQLite, which is fine for one node. A multi-node deployment needs Redis or an edge limiter.
5. **Load and soak testing.** Validate p95 latency and SQLite write contention at the agency's expected concurrency before launch. `tools/benchmark.py` now measures single-user latency at 20,000 leads; concurrent-load and multi-hour soak runs are still required.
6. **Model governance.** The scoring artifact is trained on synthetic data. Retraining on real outcomes, monitoring drift, and versioning the deployed model are prerequisites for relying on scores commercially.
7. **Accessibility and cross-browser audit.** Reasonable markup is in place; a WCAG 2.2 AA audit and physical-device pass are still required.
8. **Audit export and data retention.** Activities are an audit trail in the database but there is no signed export or retention policy for financial records.
9. **Real email/SMS/WhatsApp notifications.** In-app notifications only; external delivery needs provider integration and consent handling.

---

## Verification performed

```bash
.venv/bin/python -m pyflakes backend ml        # clean
.venv/bin/python -m unittest discover          # 88 tests, OK
npm test                                       # 53 tests, pass 53
```

Additionally, the assembled system was started (Flask API + Node proxy) and
exercised: `/api/health` reported schema 4/4, login issued a session, an
authenticated paginated `/api/leads` request succeeded through the proxy, static
pages returned the CSP and hardening headers, and the operator CLI created an
administrator against an empty production-style database, rejected a weak
password, and wrote a consistent backup.
