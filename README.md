# EstateIQ — real-estate CRM prototype

EstateIQ is a responsive real-estate CRM and analytics dashboard. The project now includes both the **browser frontend** and a working **Flask + SQLite API**. The browser UI sends same-origin `/api/*` requests to Flask through the Node development server's server-side proxy.

> **Demo and model notice:** all seeded leads, contacts, activities and payments are fictional. `example.com` email addresses and synthetic phone numbers are test data. The API scores leads only with the bundled **Logistic Regression** model (`ml-ensemble-v1.0`, trained on synthetic data) loaded from `ml/artifacts/`, and serves held-out metrics from `ml/artifacts/model_metrics.json`. If the model is missing or cannot score, prediction requests fail with HTTP 503; there is no rules-based fallback. Mock frontend records are unscored.

## Features & screenshots

The screenshots below were captured from the running application using only its **synthetic demo data**. Full-page captures are in [`docs/screenshots/`](docs/screenshots/).

### Sign in
![EstateIQ sign-in page with admin and sales-agent demo access](docs/screenshots/login.jpg)

- Role-based admin and agent workspaces.
- Remember-me session handling.
- Public registration for sales agents in live API mode; published demo credentials are for local synthetic data only.
- **Public customer inquiry:** [`public-inquiry.html`](public-inquiry.html); separate from agent registration; consent + honeypot; requirements intake; assigned agent; `Pending Response`; no customer account is created.
- **Team management (admin):** create/edit team members; admin/agent roles; contact details; active/inactive; admin-generated password reset; last-active-admin protection; session revocation on deactivation.
- **In-app notifications:** due/overdue follow-ups; due/overdue payments; new inquiries; deal updates; unread counts; mark read / mark all read. External email/SMS/WhatsApp delivery is not included.

### Dashboard
![EstateIQ admin dashboard with KPIs, today's follow-ups, pipeline insights, team performance, and recent activity](docs/screenshots/dashboard.jpg)

- KPIs for total leads, active opportunities, closed won, pipeline value, conversion, and average AI score.
- Priority leads, today's and overdue reminders, pipeline stage progress, source breakdown, and recent activity.
- Admin team performance and agent-specific dashboards.
- Context-aware next actions and quick navigation.
- Property matching, Deal/Booking, payment, and matching-result summaries.
- Separate active/completed deal counts, received, pending, overdue, and property inventory status.

### Property inventory & matching
- **Properties:** add/edit/delete inventory; location; type; purpose; price; size + unit; bedrooms; features; image URL; `Available / Reserved / Sold`; search + filters.
- **Requirements:** leads collect required size, required bedrooms, financing readiness, preferred contact time, and structured outcome in addition to budget, location, type, purpose, timeline, and preferred property.
- **Transparent matching:** rank available properties by **location + budget + type + size/bedrooms**; `matchScore`, matching reasons, unmet requirements; exact match; clearly labelled alternatives; no-match; top-N results; saved `property_matches` records.
- **AI separation:** existing `score` / Hot/Warm/Cold predicts conversion propensity; `matchScore` evaluates property suitability. **No model retraining is required.** Simply adding property matching does not change `ml-ensemble-v1.0`.
- `Flat`, `Apartment`, `House`, `Villa`, `Plot`, and `Commercial` property types; `Booking`, `Closed Won`, `Closed Lost`, `Not Interested`, `No Match`, `Property Unavailable`, `Pending Response`, `Information Only`, and other outcomes where implemented.

### Lead management
![EstateIQ lead pipeline with search, filters, AI score, stage, temperature, ownership, budget, and pagination](docs/screenshots/leads.jpg)

- Search and filter leads by temperature, stage, source, property type, purpose, and owner.
- Sort by newest, highest/lowest AI score, or budget.
- AI conversion score and Hot/Warm/Cold temperature.
- Inline stage updates, ownership visibility, budget, property interest, and added date.
- Server-side pagination, lead profiles, CSV export, and role/ownership isolation.
- Leads with installment or payment history are protected from accidental deletion.

### Add / edit a lead
![EstateIQ lead form with contact, property, budget, timeline, stage, notes, live AI score preview, and reminders](docs/screenshots/lead-form.jpg)

- Capture contact details, acquisition source, property requirements, budget, purpose, timeline, stage, assignment, and notes.
- Contact requirement, required-field checks, and budget validation.
- Live **AI score preview** with score, temperature, and influencing factors.
- Edit existing leads and schedule a first reminder when creating a lead.

### Lead profile
![EstateIQ lead profile with contact details, AI scoring factors, activity timeline, follow-ups, notes, and installment plans](docs/screenshots/lead-detail.jpg)

- Full contact and property summary.
- AI probability, score, temperature, model version, and positive/negative scoring factors.
- Activity history, follow-ups, notes, ownership, and linked installment plans.
- Edit, reschedule, complete, schedule, and inspect follow-ups where permitted.
- Create an installment plan for eligible stages.

### Recommendations + Deal / Booking
- Recommend suitable available properties.
- Contact information; schedule a site visit.
- Select a property; create a **Booking**; save `agreedPrice`, `bookingAmount`, notes; track `Negotiation / Booking / Closed Won / Closed Lost`.
- Link deal + property to installment plans and payments.
- Mark a Booking `Closed Won` (property `Sold`) or `Closed Lost` (property released when appropriate).
- Ownership transfers carry follow-ups, deals, payment plans; historical activity actors are preserved.
- Not every lead reaches a deal; explicit no-match / property-unavailable / not-interested outcomes are supported.

### Follow-ups
![EstateIQ follow-ups page with upcoming, overdue, completed, scheduling, rescheduling, completion, filters, and search](docs/screenshots/follow-ups.jpg)

- Schedule calls, WhatsApp, email, meetings, and site visits.
- **Today, Overdue, Upcoming, Completed**, and **All** views.
- Search, reschedule, add notes, record outcomes, complete, and review history.
- Structured customer response: Interested / Not Interested / Pending Response / Requested Alternatives / Requested Callback / Site Visit Scheduled / No Match / Property Unavailable / Information Only.
- Admin team scope and per-agent filtering; agents see their own records.
- Follow-up counts and automatic lead scoring refresh after completion.

### Payments & installments
![EstateIQ payments page with collection totals, installment plans, payment receipts, schedules, partial payments, and exports](docs/screenshots/payments.jpg)

- Create monthly or quarterly installment plans.
- Contract value, down payment, installment count, first due date, down-payment schedule, and final-rounding adjustment.
- Eligible-stage checks and one-plan-per-lead protection.
- Partial and full payments, balance validation, payment methods, references, receipts, and overdue tracking.
- **Plans** and **Payments** views, upcoming collections, schedule details, receipt copying, CSV export, and role-scoped records.
- Full payment-history pagination (not limited to the 20 most recent transactions); CSV exports can include up to 5,000 rows.
- Optional `propertyId`, `dealId`, `propertyTitle`, `agreedPrice`, and `bookingAmount` linkage for booked properties.
- Idempotent payment retries, transactional balances, unique receipts, and financial-history preservation.

### Analytics & reports
![EstateIQ analytics with conversion KPIs, trends, temperature, sources, funnel, model performance, feature importance, and exports](docs/screenshots/analytics.jpg)

- Date ranges: last 30 days, 90 days, 6 months, 12 months, or all time.
- Lead volume, conversion rate, pipeline value, hot-lead tracking, monthly trends, source conversion, temperature distribution, and pipeline funnel.
- AI model algorithm/version, evaluated held-out metrics when available, feature importance, and honest baseline fallback.
- Agent-scoped reports for agents and full-team reports for admins.
- CSV reports with spreadsheet-formula protection and a 5,000-row cap.

## Run the full app locally

Requirements: Node.js 18+ and Python 3.10+.

### 1. Install the backend dependency

From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate       # Windows: .venv\\Scripts\\activate
pip install -r backend/requirements.txt
```

### 2. Start Flask in terminal one

```bash
source .venv/bin/activate
python3 -m backend.app
```

The API listens on `http://127.0.0.1:5000` by default. The first start creates `backend/instance/estateiq.sqlite3` and seeds five demo accounts, 60 synthetic leads, and related sample CRM records. The SQLite database persists between restarts. Set `ESTATEIQ_DATABASE=/absolute/path/to/estateiq.sqlite3` to use a different file.

Check it with:

```bash
curl http://127.0.0.1:5000/api/health
```

### 3. Start the frontend and same-origin API proxy in terminal two

```bash
ESTATEIQ_API_TARGET=http://127.0.0.1:5000 npm run dev
```

Open <http://localhost:8000/>. `assets/js/config.js` defaults to `apiBaseUrl: '/api'`. The browser calls only its own origin; `tools/dev-server.mjs` forwards API traffic to Flask from the server process. If the proxy target is not set, API requests intentionally return `503`. Text assets and proxied JSON are gzip-compressed; static assets are also revalidated with `ETag`s, so navigating between pages does not re-download unchanged JavaScript, CSS, or HTML. API payloads and response semantics are unchanged.

The frontend is live-backend only: `assets/js/api.js` always calls the Flask API, so `npm run dev` needs `ESTATEIQ_API_TARGET` for data pages (without it, API requests intentionally return `503`).

### Demo accounts

| Role | Email | Password |
|---|---|---|
| Admin | `admin@estateiq.com` | `Admin@123` |
| Sales agent | `ayesha@estateiq.com` | `Agent@123` |
| Sales agent | `hamza@estateiq.com` | `Agent@123` |
| Sales agent | `sara@estateiq.com` | `Agent@123` |
| Sales agent | `usman@estateiq.com` | `Agent@123` |

The backend stores password hashes (PBKDF2-HMAC-SHA256), not the original passwords, and returns opaque bearer tokens whose hashes are stored in SQLite. Remembered sessions last at most seven days; unchecked “Keep me signed in” sessions are tab-scoped and last at most 12 hours. Public registration creates an `agent` only; it cannot grant admin access.

## Backend features

- SQLite schema with foreign keys, idempotent payment retries, and transactional installment/payment records.
- Bearer-token login, agent registration, active-user listing and role/ownership checks; protected admin team management.
- Lead list/search/filter, detail, create, edit and delete; the lead pipeline uses server-side pagination and leads with financial plans cannot be deleted.
- Paginated collection APIs with backward-compatible array responses; CSV downloads are capped at 5,000 data rows and warn when truncated.
- Configurable login/registration rate limits with `429`/`Retry-After` responses.
- Model-only `/ml/predict` scoring; `/ml/metrics` returns held-out evaluation metrics when an evaluated model is bundled. Missing/unusable model artifacts return 503 for scoring; no hand-written scoring fallback is used.
- Property inventory + matching + recommendations; transparent matching; available-only inventory; match score + reasons; exact/alternative/no-match; `property_matches`.
- Deal/Booking + payment linkage; Booking; agreed price; selected property; payment plan property/deal IDs; property status `Available / Reserved / Sold`.
- Follow-up create, reschedule and completion with activity history, ownership transfer, customer response; in-app notification synchronization.
- Eligible-stage installment plan generation (monthly or quarterly), schedules, partial payments, balance validation and unique receipt numbers; `Booking` is payment-plan eligible.
- Payment recording requires an `Idempotency-Key` header; identical retries return the original payment instead of inserting a duplicate.
- Agent-scoped access to leads, follow-ups, plans, installments, payments and activity; admins can see the team.
- Synthetic seed data from `ml/data/leads_synthetic.csv`; no real customer contact data is used.

See [`docs/API_CONTRACT.md`](docs/API_CONTRACT.md) for request/response shapes and [`docs/BACKEND_REFERENCE.md`](docs/BACKEND_REFERENCE.md) for database tables, relationships, constraints, functions, and API handler responsibilities. All API paths are under `/api`.

### Reset the synthetic demo database

The reset endpoint is disabled by default. For a local demo only, restart Flask with:

```bash
ESTATEIQ_DEMO_RESET=1 python3 -m backend.app
```

Sign in as admin, then send an authenticated `POST /api/demo/reset`. Do not enable this switch in a deployed environment. To reset manually, stop Flask and remove `backend/instance/estateiq.sqlite3` (and its `-wal`/`-shm` files, if present); the next startup will recreate it.

## Roadmap — Phases 2–5

Phase 1 (CRM foundation — configurable pipeline, communications timeline, consent/DNC, tasks, tags, campaigns, stored automation rules, SLA) is **complete**. Phase 2 adds reviewed sending and Phase 3 adds editable reply suggestions. Provider configuration and the remaining phases are documented in **[`docs/ROADMAP.md`](docs/ROADMAP.md)** (operational plan: integration points, schema changes, tests per phase) and summarized in [`docs/FYP_DOCUMENTATION.md`](docs/FYP_DOCUMENTATION.md) Chapter 5:

1. **Phase 2 — Real WhatsApp/SMS/email sending** (manual send first; provider adapters; consent/DNC gates become the send gate; webhooks for delivery status; STOP-keyword opt-out).
2. **Phase 3 — AI reply suggestions** (editable text with a local template fallback). Set `OPENAI_API_KEY` in Flask to enable model suggestions. Agents save drafts and confirm sends separately.
3. **Phase 4 — AI calling** (click-to-call first, then AI voice with transcripts; logged on the existing timeline).
4. **Phase 5 — automation rule execution** (event-driven engine on existing hooks; actions reuse Phase 1 primitives; every run audited in `automation_runs`; dry-run + kill-switch).

For a local demo, start Flask with `ESTATEIQ_MESSAGING_MODE=mock`. See [provider setup](docs/ROADMAP.md#provider-setup) for Twilio, SMTP and signed callbacks.

## Tests

```bash
npm test                         # frontend UI, CSV, payments, pagination, and dev-server tests
.venv/bin/python -m unittest backend.test_backend
npm run test:all                 # runs both suites (activate the venv first)
```

The backend test suite uses temporary SQLite databases and covers auth/session expiry, rate limiting, pagination, ownership isolation and transfer, validation, scoring, follow-up lifecycle, installment schedules, payment idempotency, financial-history deletion protection, and protected demo reset.

## Project layout

```text
assets/css/ and assets/js/       Responsive frontend and browser API adapter
assets/js/config.js              API base URL (/api by default) and CRM options
assets/js/api.js                 Live API adapter (fetch → /api/*)
backend/app.py                   Flask app factory, core routes, validation, shared helpers
backend/db.py                    SQLite schema (SCHEMA), connections, atomic migrations
backend/auth_routes.py           Auth/session endpoints, role guards, SQLite rate limits
backend/payment_routes.py        Installment plans and idempotent payment endpoints
backend/crm_routes.py            Phase 1 CRM routes (pipeline, tasks, comms, tags, campaigns, SLA)
backend/seed.py                  Reproducible synthetic CRM seed data
backend/scoring.py               Trained-model-only lead scoring
backend/requirements.txt         Flask and timezone-data dependencies
backend/test_backend.py          Backend API and authorization tests
backend/instance/                Local SQLite file created on first backend start
ml/data/leads_synthetic.csv      5,000 synthetic, non-PII example rows
ml/generate_synthetic.py         Reproducible CSV generator
pages/                           Authenticated CRM screens
tools/dev-server.mjs             Static server and optional same-origin /api proxy
tests/                            Frontend UI/CSV/pagination and dev-server tests
docs/API_CONTRACT.md             API contract and integration notes
docs/BACKEND_REFERENCE.md        Database schema, relationships, functions and handlers
docs/CODE_REVIEW.md              Code-review findings and remediations
docs/QA_STATUS.md                Current browser and test verification
```

Regenerate the synthetic ML exercise data with:

```bash
npm run data:synthetic
```

The CSV is generated from a synthetic rule-based process and is suitable only for development/testing. It is not representative of a real property market and must not be used for business decisions or predictive-performance claims.

## Deployment & HTTPS

This is an evaluation build. Flask's built-in server and the included Node static/proxy server are for local development, not public production deployment. Before any public deployment:

- **Serve behind a production WSGI server** (gunicorn or uWSGI) with a TLS-terminating reverse proxy; terminate HTTPS there and mark session cookies `Secure`.
- **Rotate secrets and limits:** set a unique `ESTATEIQ_AUTH_RATE_LIMIT_HASH_SECRET`, keep `ESTATEIQ_LOGIN/REGISTER_RATE_LIMIT_ATTEMPTS` at sensible values (the local preview raises them for convenience), and replace or remove the seeded demo accounts.
- **Back up the database regularly:** admin users can download a consistent copy from Team management → *Download backup* (`GET /api/backup`), or copy `backend/instance/estateiq.sqlite3` while the app is stopped. Store copies off-host.
- **Password recovery:** Reset codes are never returned by the API in normal operation. `devCode` is included only when `ESTATEIQ_DEMO_RESET=1` is explicitly enabled for a local/demo environment. Configure transactional email delivery before enabling password recovery for a production deployment.
- **Model claims:** replace `backend/scoring.py` with the approved trained model and verified held-out metrics before presenting production AI claims.
