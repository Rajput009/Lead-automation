# EstateIQ — code review remediation

**Review date:** 2 December 2026  
**Scope:** Flask/SQLite API and schema, authentication/authorization, payment and follow-up flows, browser JavaScript/HTML, Node static server/API proxy, seed/scoring code, tests, and project documentation.  
**Status:** The seven prioritized findings from the original review are fixed, and the subsequent code-side follow-ups for auth/session behavior, rate limiting, pagination, bounded exports, and Windows timezone data are implemented with regression coverage. EstateIQ remains a local/FYP prototype, not a production system for real client or financial records.

## Remediated findings

### CR-01 — High: static server exposed the database and repository files — fixed

**Changes:** `tools/dev-server.mjs` now serves only the approved root pages (`index.html`, `login.html`, `register.html`) and files under `assets/` or `pages/`. It resolves and verifies real paths against those allowlisted roots, rejects hidden path segments, and returns `404` for backend files, the SQLite database, configuration, and other repository files.

**Regression coverage:** `tests/dev-server.test.cjs` runs the server over HTTP, confirms public pages/assets still load, and confirms `/backend/app.py`, `/backend/instance/estateiq.sqlite3`, `/.gitignore`, `/README.md`, and the synthetic CSV are not served.

### CR-02 — High: deleting a lead could erase its payment history — fixed

**Changes:** `DELETE /api/leads/{id}` now returns `409` if the lead has an installment plan. A SQLite trigger also prevents the deletion at the database layer, protecting against alternate code paths and races. The confirmation copy in both lead views explains the restriction. The mock adapter follows the same policy instead of cascading through plans, installments, and payments.

**Regression coverage:** backend tests assert that a plan-bearing lead and its schedule, payments, and activities remain intact after a rejected delete; a direct SQL deletion is also blocked by the trigger. Leads without a financial plan remain deletable.

### CR-03 — High, conditional on transfer policy: previous owners retained access after reassignment — fixed

**Changes:** admin reassignment runs in a write transaction and transfers linked follow-up and plan ownership together with the lead. Startup also repairs stale child-owner IDs in databases created by the earlier implementation. Follow-up, plan, installment, payment, and activity reads now check the current lead owner; follow-up update/completion and plan access do likewise. Historical activities retain their original actor IDs. The mock adapter also transfers linked follow-up and plan ownership.

**Regression coverage:** a backend integration test moves a lead from Ayesha to Hamza. Ayesha then receives `404` for the lead, follow-up mutations, plan schedule, and replay of an old payment request, and no longer sees the linked records. Hamza sees and can operate on the records. A startup-migration test simulates stale ownership from the old schema and verifies child records are repaired without changing the original activity actor.

### CR-04 — Medium: payment POST retries could create duplicate transactions — fixed

**Changes:** `POST /api/payments` now requires an `Idempotency-Key` header. The backend stores a per-user key, normalized request hash, and original response in `payment_idempotency` in the same transaction as the payment and balance update. An identical retry returns the original response with `200` and `Idempotent-Replay: true`; reuse of the key with different details returns `409`. The UI retains a stable key for an unchanged submission/retry and creates a new key if payment details change. The Node proxy forwards the header, and the mock adapter deduplicates retries too. Replays also re-check current plan ownership, so a former owner cannot use an old key to retrieve a payment after reassignment.

**Regression coverage:** backend and mock tests replay identical payment requests, verify only one transaction is created, and verify changed details using the same key are rejected. The proxy test confirms `Idempotency-Key` is forwarded.

### CR-05 — Medium: installment-plan eligibility was enforced only in the UI — fixed

**Changes:** the backend now rejects plan creation unless the lead is in `Qualified`, `Site Visit`, `Negotiation`, or `Closed Won`, matching the stages offered by the payments UI. The server policy is explicit in `PLAN_ELIGIBLE_STATUSES`.

**Regression coverage:** backend tests verify `New`, `Contacted`, and `Closed Lost` leads are rejected; existing schedule tests verify an eligible lead can receive a plan.

### CR-06 — Medium: default down-payment values could fail native form validation — fixed

**Changes:** the down-payment input now uses `step="1"`, consistent with the API's whole-rupee validation and 25% defaults. A PKR 57,000,000 budget therefore produces a valid PKR 14,250,000 default.

**Regression coverage:** `tests/payments-form.test.cjs` checks the markup step and verifies a representative 25% default that is not divisible by 100,000 is valid for the whole-rupee step.

### CR-07 — Medium: CSV exports could trigger spreadsheet formulas — fixed

**Changes:** `csvCell()` now prefixes formula-leading string values with an apostrophe when a spreadsheet formula character (`=`, `+`, `-`, or `@`) follows leading whitespace/control characters. CSV quoting and quote escaping remain in place. Numeric values are not prefixed, so exported amount columns remain numeric.

**Regression coverage:** `tests/csv-export.test.cjs` checks tab-prefixed `=`, `+`, `-`, and `@` payloads are neutralized while a numeric amount is left unchanged.

## Follow-up code improvements completed

- **Registration disclosure and session choice:** copy now distinguishes live API storage from browser-only mock data. The login checkbox selects persistent `localStorage` (maximum seven days) or tab-scoped `sessionStorage` (maximum 12 hours); client and server expiry are both enforced.
- **Auth abuse controls:** login and registration have configurable SQLite-backed, per-client fixed-window rate limits. Requests above the threshold return `429` with `Retry-After`; only an HMAC-derived client key is stored.
- **Pagination and exports:** collection routes accept `page`/`pageSize` (maximum 5,000 rows per page) and return items plus total/page metadata, while omitted pagination preserves legacy array responses. The lead pipeline uses server-side pagination and filtering. CSV generation is capped at 5,000 data rows and the UI warns when an export is truncated.
- **Windows time zones:** `backend/requirements.txt` now includes `tzdata` for `zoneinfo` installations without an OS timezone database.

## Remaining production / external work

- **Known demo administrator:** an empty database is seeded with credentials published for the FYP demo. Replace or disable demo bootstrap before deployment.
- **Browser token storage/logout:** bearer tokens remain in browser storage, and logout revocation is best-effort if navigation interrupts the request. Production should use an appropriate secure session design and add CSP/XSS defenses.
- **Proxy-aware rate limiting:** when deployed behind a reverse proxy, configure a trusted proxy setup so the limiter sees the true client address; do not trust arbitrary forwarded headers.
- **Model and operations:** integrate/evaluate the approved trained model only with suitable real data and held-out evaluation, and perform production WSGI/HTTPS, backup, monitoring, load, accessibility, cross-browser, and physical-device reviews before real use.

## Positive observations retained

- Passwords use salted PBKDF2 hashes; random bearer tokens are hashed before persistence.
- Lead ownership, role checks, parameterized SQL, input validation, and payment-balance transactions are enforced server-side.
- Dynamic UI output is generally escaped; no direct DOM-XSS path was confirmed in the reviewed code.
- The scoring module serves evaluated metrics when a trained artifact is bundled, clearly marks mock data as sample-only, and falls back to the transparent `baseline-rules-v1` scorer without claiming unevaluated metrics.
- Seed and generated lead data are synthetic and identified as demo data.

## Verification performed

- `npm test`: **25 frontend tests passed**.
- `.venv/bin/python -m unittest discover`: **15 backend tests passed** against temporary test databases.
- Coverage now includes remember-me storage/expiry, login payload choice, mock/API pagination, CSV row caps, backend session TTLs, auth throttling, paginated collection responses, property matching + Booking + payment links, public inquiries, notifications, team management, and payment history, alongside the earlier regressions.
- JavaScript syntax checks (`node --check` across app scripts, pages, tools, and tests) and Python compilation checks passed.
- HTTP regression tests exercised the static-server allowlist and same-origin API proxy, including payment idempotency-header forwarding.
- The persistent demo database was not used by the backend regression tests; test leads and payments are synthetic and isolated in temporary databases.

**Bottom line:** the seven documented code-review findings are fixed and covered by regression tests. Continue using synthetic data only until the remaining deployment and operational hardening is addressed.
