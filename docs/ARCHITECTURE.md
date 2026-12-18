# EstateIQ architecture

This document describes how the code is organised, why, and where the remaining
gaps are on the road from prototype to production. It complements
[`PRODUCTION_READINESS.md`](PRODUCTION_READINESS.md) (what changed and why) and
[`DEPLOYMENT.md`](DEPLOYMENT.md) (how to run it).

## System context

```text
Browser (static HTML/JS, no build step)
        │  same-origin fetch('/api/...', credentials: 'include')
        ▼
Node static server + /api reverse proxy          tools/dev-server.mjs
        │  server-side proxy (no CORS, no browser-facing localhost)
        ▼
Flask API (application factory)                  backend/app.py
        │
        ├─ routes/        HTTP: parse → authorize → delegate → serialize
        ├─ services/      business rules shared across routes
        ├─ database/      schema, versioned migrations, connection lifecycle
        ├─ support/       constants, validation, auth, serialization, passwords
        ├─ scoring.py     trained-model only lead scoring (fails closed)
        └─ matching.py    property suitability scoring
        │
        ▼
SQLite (WAL) + trained scikit-learn artifact in ml/artifacts/
```

Two deployment shapes are supported with the same code:

| Shape | Frontend | API | Notes |
|---|---|---|---|
| Local development | `node tools/dev-server.mjs` (port 8000) | `python -m backend.app` (port 5000) | The Node server proxies `/api/*`; this is the documented `npm run dev` flow. |
| Container / production | Node server inside the image (public :8000) | gunicorn `backend.wsgi:app` on loopback :5000 | A TLS reverse proxy (Caddy in `deploy/`) terminates HTTPS. |

## Backend layering

Dependencies point **downward only**; nothing imports upward.

| Module | Responsibility | Imports from |
|---|---|---|
| `backend/app.py` | Composition root: read config, validate it for production, register error handlers, security headers, request logging, routes, run migrations. | everything below |
| `backend/routes/*` | One module per domain (auth, leads, followups, payments, properties, team, admin, public, ml). Handlers parse input, call helpers/authorization, delegate cross-route rules to services, and serialize responses. | services, support, database |
| `backend/services/*` | Business rules used by more than one route. `deals.py` keeps lead/property/deal state transitions in one place. | support |
| `backend/database/*` | `schema.py` (declarative DDL), `migrations.py` (versioned, transactional), `db.py` (connection + `transaction()` context manager). | support |
| `backend/support/*` | `constants.py` (enumerations), `core.py` (validation, auth, serialization, rate limits), `passwords.py` (hashing + policy). | — |
| `backend/scoring.py`, `matching.py` | Pure computation; no request context required except reading config. | — |

**Why this matters:** the previous single 2,260-line `backend/app.py` required
local imports *inside* route functions (`from .app import ...`) so that sibling
modules could see the request context. That pattern hid circular dependencies,
made every route depend on the whole application, and made the module impossible
to reason about in isolation. The split removes all route-to-route imports and
makes each module testable and replaceable on its own.

### Request lifecycle

1. `before_request` assigns a request id (honouring `X-Request-Id`) and starts a timer.
2. `require_auth` resolves the caller from the bearer header, `X-EstateIQ-Token`, or the HttpOnly session cookie, and stores the user on `g`.
3. The handler opens a write transaction with `database.transaction()` **before** reading the records it authorises, so a stale owner cannot act on a reassigned record.
4. `after_request` adds security headers and emits one structured JSON log line (method, path, status, duration, request id, user id).
5. Any `ApiError`, integrity error, or unexpected exception becomes a JSON body with `message` + `code` and an appropriate status.
6. The frontend shell calls `GET /api/bootstrap` once per page for the current user, unread count, and scoped follow-up badges. It and `GET /api/notifications` share `support.core.sync_due_notifications`, so due reminders are created/retired identically whichever endpoint runs first.

### Error contract

All API failures return `{ "message": "...", "code": "<stable-slug>" }`:

| Status | `code` | Example |
|---|---|---|
| 400 | `invalid_request`, `weak_password` | malformed JSON, password policy |
| 401 | `unauthenticated` | missing/expired session |
| 403 | `forbidden` | agent trying an admin action |
| 404 | `not_found` | unknown record or out-of-scope record |
| 409 | `conflict` | duplicate lead, plan already exists |
| 413 | `payload_too_large` | body over 1 MB |
| 429 | `rate_limited` | sign-in attempts exhausted (`Retry-After`) |
| 503 | `model_unavailable`, `service_unavailable` | scoring artifact missing |

Clients branch on `code`; `message` stays human-readable and may change wording.

## Data layer

- **Schema as code** (`backend/database/schema.py`): every check constraint, foreign key, index, and the delete-protection trigger live in one readable script.
- **Versioned migrations** (`backend/database/migrations.py`): each migration runs once, inside `BEGIN IMMEDIATE`, and records its version with a description and timestamp. A failure rolls back the whole step and leaves the previous version intact and retryable. A pre-`description` `schema_migrations` table is upgraded with an additive `ALTER TABLE` before any row is written, so existing databases created by the earlier implementation migrate instead of failing.
- **Legacy baseline**: a database created before this change (tables but no `schema_migrations` rows) is normalised and stamped at the current version instead of being re-created, so existing installs upgrade in place without data loss. The idempotent `SCHEMA` runs before migration steps so newer tables (such as `password_resets`) exist before later migrations index them.
- **Indexed hot paths**: migrations 3–4 add indexes for the read and write paths that scale with data — lead filters (agent/status/temperature/source), indexed `q` search (email prefix, `phone_key` equality), pending-first follow-ups, the notification sweep, and payment lists. `leads.phone_key` (last ten digits, written on insert and update) exists so duplicate detection is an index probe instead of a function-on-column scan.
- **Bounded collections**: list endpoints return a `{items, pagination}` envelope when paginated and a legacy array otherwise; the legacy shape is capped by `MAX_UNBOUNDED_ROWS` and advertises truncation via `X-EQ-Result-Truncated`. Aggregate screens use `?fields=summary` and walk pages (`EQ.api.getAllLeads`) until the server reports no next page, so totals are not silently truncated; callers may pass an explicit `max` when they want a hard bound.
- **Batched scoring**: `scoring.predict_many()` scores a whole import in one `predict_proba` call; single-record paths keep `predict()`. Both share `predict()`'s thresholds and output shape.
- **Compression**: the Node proxy gzips JSON and text assets. The Flask API does not compress (the proxy is the only client-facing hop in the shipped topology).
- **Concurrency**: SQLite in WAL mode with `busy_timeout`; write paths take `BEGIN IMMEDIATE` first. Multiple gunicorn worker processes are safe, and `start.sh` uses the `gthread` worker so `--threads` is effective. If write volume grows past SQLite's single-writer ceiling, the connection factory and repositories are the only places that need to change for Postgres.

## Frontend

- Plain ES5 scripts, no bundler; `assets/js/config.js` is the single place for the API base URL, thresholds, and the `httpOnlySessions` switch.
- `assets/js/api.js` is the only module that talks to the network; pages call `EQ.api.*`. In mock mode the same module serves `assets/js/mock-db.js`, which is why the UI works without a backend.
- **Session handling**: the server issues an HttpOnly cookie and (in the default local mode) also returns a bearer token for storage. In production set `httpOnlySessions: true` so the token never reaches JavaScript; the browser then authenticates with the cookie alone (`credentials: 'include'`).
- The static server sends a strict `Content-Security-Policy` (`script-src 'self'`, no inline scripts). The UI contains no inline `<script>` blocks or inline event handlers, so the policy is enforceable without changes.

## Observability & operations

| Concern | Where |
|---|---|
| Structured request logs | `backend/observability.py` (`estateiq.request` logger, JSON lines) |
| Health probes | `GET /api/health/live` (process only), `GET /api/health` (database + schema version + model version) |
| Operator CLI | `python -m backend.cli status / migrate / create-admin / backup` |
| Consistent backups | `GET /api/backup` and `backend.cli backup` both use the SQLite backup API |
| Startup guards | `create_app` refuses to start with `ESTATEIQ_ENV=production` and demo defaults |

## Known remaining gaps

See [`PRODUCTION_READINESS.md`](PRODUCTION_READINESS.md#remaining-work-ordered-by-risk).
The largest are: first-party authentication abuse monitoring beyond fixed-window
IP limits, transactional email for password recovery, automated off-host
backups, and a load/soak test at expected concurrency.
