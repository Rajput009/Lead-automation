# EstateIQ full-stack QA status

**Checked:** 9 December 2026 · **Scope:** responsive CRM frontend, Flask/SQLite API, same-origin development proxy, the seven code-review remediations, follow-up auth/pagination/export improvements, property matching, Booking, payments, public inquiry, notifications, and team management

## Current automated checks

- `npm test` — **25/25 frontend tests passed**. Covers mock auth/workflows, remember-me storage and expiry, API login choice, mock pagination/scope, mock ownership transfer, mock plan-stage eligibility, agent reassignment blocking, `getLeads` sorting/scope, `getFollowups` scope/pagination, payment idempotency and financial-delete protection, CSV formula neutralization and the 5,000-row export cap, down-payment step validation, static-file allowlisting, API-proxy header forwarding, property matching + Booking + payment readiness, reserved/sold exclusion, public inquiry, team management, and notifications.
- `.venv/bin/python -m unittest discover` — **15/15 backend tests passed** against temporary SQLite databases. Includes current-owner access after reassignment, lead deletion protection, plan-stage eligibility, `create_plan` validation rollback, correct acting-admin attribution, `/ml/metrics` requiring an active model artifact, same-key payment retry handling, 7-day/12-hour session TTL caps, login/registration rate limits, paginated collection routes, normal payment/follow-up flows, matching exact/alternative/no-match, property CRUD support, Booking + property/deal payment links, public inquiries, team management, customer response, and notifications.
- JavaScript syntax checks (`node --check` across app scripts, pages, tools and tests) — passed.
- Python compilation checks (`backend/*.py`, `ml/generate_synthetic.py`) — passed.
- Tests use synthetic leads and temporary SQLite databases; the backend regression suite does not mutate the persistent demo database.

## Remediation-specific regression coverage

- The Node server's HTTP test confirms approved frontend pages/assets load while backend source, SQLite, hidden files, documentation, and synthetic data return `404`.
- A repeated payment request with the same idempotency key returns the same payment and creates no second ledger entry; changed details under the same key are rejected. The test proxy forwards the key header.
- Lead reassignment transfers follow-up/plan ownership, revokes the previous agent's access, gives access to the new owner, and keeps historical activity actors intact; startup also repairs stale ownership columns left by older database versions.
- Leads with a plan cannot be deleted through the API or directly through the database trigger; records without a financial plan remain deletable.
- Plan creation is rejected for `New`, `Contacted`, and `Closed Lost` leads.
- A PKR 57,000,000 budget yields a PKR 14,250,000 down-payment default valid with the whole-rupee input step.
- CSV export tests cover values prefixed by tabs/control characters and `=`, `+`, `-`, or `@`; numeric amounts remain unprefixed. A separate case confirms a hard 5,000-row cap and a truncation result for UI warnings.
- Remember-me tests verify tab-only versus persistent browser storage, expiry cleanup, the `rememberMe` API field, and server-provided expiry capped by client policy.
- Backend pagination tests cover users, leads, follow-ups, activities, plans, installments, and payments; legacy array responses and activity `limit` behavior remain compatible. The lead UI uses paged API data, and its pagination controls stay compact for very large page counts.
- Login and registration rate-limit tests verify per-client isolation, `429` responses with `Retry-After`, and that raw IPs/credentials are not stored in the rate-limit table.

## Previously verified live Flask + browser integration

The following manual integration results predate the current remediation pass and were run against the synthetic local demo:

- Flask health/login/token flow worked through the same-origin proxy; unauthenticated protected calls were rejected.
- Chromium admin and agent checks covered eight CRM views at 390 px and 1440 px: **32 role/view/viewport combinations passed**, with no page errors, failed API responses, or horizontal overflow.
- Live creation of a lead, follow-up, installment plan, and partial payment worked. The test used synthetic data and was cleaned up at the time. Current automated tests now enforce the financial-history deletion guard.
- Analytics renders **Evaluated model** metrics when `evaluated` is true, falls back to `baseline-rules-v1` **Baseline only** otherwise, marks mock data as sample-only, displays unavailable metrics as dashes, and does not claim unevaluated model performance.

## Earlier mock-mode responsive review

- **64 Chromium checks passed:** all eight authenticated views at **320, 390, 600, 768, 820, 1024, 1280 and 1440 px**. Document/body widths stayed within the viewport; no JavaScript errors or failed requests were observed.
- Desktop and mobile screens were reviewed for dashboards, lead pipeline/form/profile, follow-ups, payments, analytics, sign-in and registration; the dashboard was also reviewed at tablet width.
- Admin and agent demo-account sign-ins reached their expected dashboards.
- Responsive refinements include constrained donut-chart/legend sizing, a compact priority-lead table, a two-column mobile lead-filter layout with an in-field search icon, and a tablet-specific team-performance layout. Wide data tables scroll inside their own containers.

## Not yet verified

- Real-world model accuracy is not established; the bundled `ml-ensemble-v1.0` metrics are held-out results on **synthetic** data, not evidence of real-market performance. The `baseline-rules-v1` scorer is a transparent fallback.
- The server-paginated lead pipeline, remember-me UI, and updated payment/reassignment workflows have not had a new post-change full browser/Chromium pass; current fix-specific coverage is automated regression testing.
- Cross-browser testing, a physical-device/touch review, and a screen-reader/accessibility audit remain outstanding.
- This local FYP prototype has not had a production deployment, backup, or load review. Do not expose the Flask/Node development servers as production services or use real client/payment records.

## Suggested review before FYP presentation

1. Repeat the role and workflow checks on the presentation device/browser, including reassignment and the updated installment form.
2. In the UI, edit a lead, change its stage, reschedule a follow-up, and record a final payment in addition to the previously live-verified creation/completion/partial-payment flow.
3. Check the lead, payment, and analytics CSV exports in spreadsheet software.
4. Re-run held-out evaluation against an approved model + dataset before making production or real-market claims; current metrics are synthetic.
