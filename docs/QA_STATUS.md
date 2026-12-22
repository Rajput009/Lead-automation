# EstateIQ full-stack QA status

**Checked:** 16 December 2026 · **Scope:** responsive CRM frontend, Flask/SQLite API, same-origin development proxy, property matching, Booking, payments, public inquiry, notifications, team management, customer response, and review regressions

## Current automated checks

- `npm test` — **10/10 frontend tests passed** across 6 suites (auth UI, CSV export, CSV import, dev-server, payments form, pagination). The two mock-API parity suites were deleted with the browser mock database; `assets/js/api.js` is now a live-only adapter. Coverage remains, plus Deal/Lead/property synchronization, conflicts and atomic rollback, invalid-stage rollback, Deal-only cleanup, customer response + disposition + contract validation + safe disposition lookup, Deal/payment/follow-up notification cleanup and events, team validation/sanitization/revocation, agent scope, Flat vs Apartment, real zero + invalid matching price rejection, relative image paths, rendered-critical Booking fields, non-negative whole-number Booking amounts, `bookingAmount <= agreedPrice`, rendered matching, conversion checks, batched matching summary, shell bootstrap aggregation, and gzip/ETag revalidation in the development server.
- `.venv\Scripts\python.exe -m unittest discover` — **65/65 backend tests passed** against temporary SQLite databases. Original coverage remains, plus Flat vs Apartment, real zero + invalid matching price rejection, Deal/Lead/property synchronization, conflicts, atomic rollback, concurrent property updates, deletion, customer response, notifications, atomic/versioned migration, populated-database preservation, retry, rollback, concurrent initialization, batched matching summary, and scoped shell bootstrap counts. The repository's documented POSIX equivalent is `.venv/bin/python -m unittest discover`.
- JavaScript syntax checks (`node --check` across app scripts, pages, tools and tests) — passed.
- Python compilation checks (`backend/*.py`, `ml/generate_synthetic.py`) — passed.
- Tests use synthetic leads and temporary SQLite databases; the backend regression suite does not mutate the persistent demo database.
- Performance verification uses the synthetic scratch database. A 50-lead matching check measured concurrent per-lead matching at **~27.66 s** versus one batched `/matching-summary` request at **~1.45 s**, with identical status totals. The authenticated shell now issues one `/bootstrap` request per page instead of separate current-user, notification, and follow-up badge calls, and the development server gzips text assets and proxied JSON and returns `304 Not Modified` for unchanged `ETag` revalidations. In the 1440×900 headless-Chromium profile, dashboard API requests fell **13 → 10** and first-load transfer **986 KB → 216 KB** (**136 KB** on repeat); notifications fell **5 → 2** requests and **627 KB → 5.8 KB**. First-visit property thumbnails remain the largest static-image cost on the leads page.

## Open PR review and scale findings

- **PR #3** (`arena/169e5488-lead-automation`, “production architecture, security fixes, and a 105x faster import”) is still **open and not merged**. It is a 63-file, +7,426/−3,082 rewrite based on the commit immediately before the latest shell/static-cache pass; it conflicts in `backend/app.py`, `backend/team_routes.py`, and `tools/dev-server.mjs`, and it has no CI checks attached. It contains valuable security and import-performance work, but it should not be merged wholesale without resolving those conflicts and re-running the full suite.
- The PR’s dashboard/analytics fix is directionally correct but trades accuracy for speed: it walks bounded `fields=summary` pages and **silently caps client-side aggregates at 5,000 leads** while leaving the docs’ “server-side aggregates” item open. Above that cap, dashboard/analytics totals would no longer represent the full visible dataset.
- Measured on synthetic 20,000-lead databases: the capped 5,000-lead summary walk cost **~0.53 s across 5 requests** (2.1 MB raw, ~217 KB gzipped), versus current `main`’s single unbounded dashboard fetch at **3.34 s** (17.2 MB raw, ~1.01 MB gzipped). Walking all 20,000 summary rows with the PR took **~6.2 s across 20 requests** because SQLite offset pagination slows with depth (95 ms for page 1, 695 ms for page 20); the client-side approach is therefore bounded by its cap, not by the dataset.
- Re-running the PR’s own `tools/benchmark.py` at 20,000 leads on this machine measured 22 ms for leads page 1, 1.27 s for the capped unbounded array, 347 ms for pending follow-ups, and 462 ms for a 200-row import — 6–8× above the PR’s published figures, so those numbers are hardware-relative.
- At **20,000 synthetic leads / 30,000 follow-ups**, current `main` measured a dashboard-shaped load of **20,063 leads = 17.2 MB / 3.34 s** plus **30,178 follow-ups = 8.14 MB / 1.27 s** in the Flask test client. Gzip reduced those bodies to **~1.01 MB** and **~0.28 MB**. The proxy now applies that gzip transport compression on `main`; the client-side aggregation CPU and the server-side aggregate endpoint remain future work. At the current synthetic demo size (60 leads), dashboard loading remains well under the visible-latency threshold.

## Review rendered checks (synthetic scratch data)

- Live rendered checks used temporary Flask + proxy servers and a scratch SQLite database. Flat matching returned `Match 100%`; relative `/assets/img/prop-house.jpg` passed `checkValidity`; Booking `agreedPrice`, `bookingAmount`, notes, and stage rendered and saved; created + editable Deal forms remained synchronized. Requested Alternatives rendered `Customer response: Requested Alternatives` and `Lead disposition: Pending Response`.
- Rendered completed customer response + disposition, Mock/Live shared output, notification rendering, team rendering, and agent restrictions were checked. Agent rendered Properties has no Add property control, team access is rejected, and lead/payment scope remains restricted. Admin access remained available.
- Isolated rendered dashboard checks at **375 px** and **1440 px** had no horizontal overflow and rendered Property matching + Deals/payments. Injected Properties, Deals, Payments, Installments, and matching failures rendered an explicit incomplete-data warning rather than silently presenting failed loads as zeros/no-match.
- After the shell-performance pass, admin and agent rendered sidebar badges and notification dots matched `/api/bootstrap` counts; seven admin pages and the agent dashboard rendered with zero page errors or failed API responses, and the agent UI showed no Team navigation. The development proxy returned gzip text assets and `304` for unchanged `ETag` revalidation.
- Console errors were checked on rendered pages; none were reported. Screenshot export occurred, but image inspection was unavailable in this environment. No physical-device, cross-browser, accessibility-audit, or production verification is claimed.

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
- Analytics renders **Evaluated model** metrics when `evaluated` is true, displays unavailable metrics as dashes, and does not claim unevaluated model performance. Scoring itself now fails closed when no trained model is loaded.

## Earlier mock-mode responsive review

- **64 Chromium checks passed:** all eight authenticated views at **320, 390, 600, 768, 820, 1024, 1280 and 1440 px**. Document/body widths stayed within the viewport; no JavaScript errors or failed requests were observed.
- Desktop and mobile screens were reviewed for dashboards, lead pipeline/form/profile, follow-ups, payments, analytics, sign-in and registration; the dashboard was also reviewed at tablet width.
- Admin and agent demo-account sign-ins reached their expected dashboards.
- Responsive refinements include constrained donut-chart/legend sizing, a compact priority-lead table, a two-column mobile lead-filter layout with an in-field search icon, and a tablet-specific team-performance layout. Wide data tables scroll inside their own containers.

## Not yet verified

- Real-world model accuracy is not established; the bundled `ml-ensemble-v1.0` metrics are held-out results on **synthetic** data, not evidence of real-market performance. Scoring requires the trained artifact; no hand-written fallback is used.
- The server-paginated lead pipeline, remember-me UI, and updated payment/reassignment workflows have not had a new post-change full browser/Chromium pass; current fix-specific coverage is automated regression testing.
- Cross-browser testing, a physical-device/touch review, and a screen-reader/accessibility audit remain outstanding.
- This local FYP prototype has not had a production deployment, backup, or load review. Do not expose the Flask/Node development servers as production services or use real client/payment records.

## Suggested review before FYP presentation

1. Repeat the role and workflow checks on the presentation device/browser, including reassignment and the updated installment form.
2. In the UI, edit a lead, change its stage, reschedule a follow-up, and record a final payment in addition to the previously live-verified creation/completion/partial-payment flow.
3. Check the lead, payment, and analytics CSV exports in spreadsheet software.
4. Re-run held-out evaluation against an approved model + dataset before making production or real-market claims; current metrics are synthetic.

## Test strategy for Phases 2–5

Baseline today: **65 backend** (`unittest discover`, incl. 3 migration-atomicity tests) + **10 frontend** (`npm test`, 6 suites) green. Each later phase extends both sides:

| Phase | Backend suite | Frontend suite | Key assertions |
|---|---|---|---|
| 2 — Sending | `backend/test_phase2.py` | `tests/phase2-api.test.cjs` | DNC/consent re-check at send site (`403`), `Draft→Queued→Sent` state machine, webhook signature rejection, STOP keyword → `OptedOut` + DNC |
| 3 — AI replies | `backend/test_phase3.py` | `tests/phase3-api.test.cjs` | Suggest-reply requires lead access, template fallback without API key, audit activity written, **no status change** (never writes `Sent`) |
| 4 — AI calling | `backend/test_phase4.py` | `tests/phase4-api.test.cjs` | `Call`-channel consent gate, call logged as `communications` on the timeline, transcript shape |
| 5 — Automation | `backend/test_phase5.py` | `tests/phase5-api.test.cjs` | Per-trigger evaluation, actions only from Phase 1 primitives, rule-sent message to DNC lead **impossible**, `automation_runs` audit rows, dry-run writes nothing, kill-switch stops execution |

Regression invariants that must hold through every phase:
1. `backend/test_migration.py` stays green (additive-only, atomic, retry-safe, concurrency-safe).
2. Existing suites (65 + 10) stay green — no gate/DNC/consent behavior changes without an explicit contract update in `API_CONTRACT.md`.
3. Frontend stays live-backend only: no mock fallbacks and no browser-side database; repository-wide searches for the removed mock identifiers stay empty.
