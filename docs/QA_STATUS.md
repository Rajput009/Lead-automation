# EstateIQ full-stack QA status

**Checked:** 18 December 2026 · **Scope:** responsive CRM frontend, Flask/SQLite API, same-origin development proxy, property matching, Booking, payments, public inquiry, notifications, team management, customer response, Mock/Live parity, production-readiness hardening, and PR #3 review remediation

## Current automated checks

- `npm test` — **53/53 frontend tests passed**. Original coverage remains, plus Deal/Lead/property synchronization, conflicts and atomic rollback, invalid-stage rollback, Deal-only cleanup, customer response + disposition + contract validation + safe disposition lookup, Deal/payment/follow-up notification cleanup and events, team validation/sanitization/revocation, agent scope, Flat vs Apartment, real zero + invalid matching price rejection, relative image paths, rendered-critical Booking fields, non-negative whole-number Booking amounts, `bookingAmount <= agreedPrice`, rendered matching, conversion checks, batched matching summary, shell bootstrap aggregation, gzip/ETag revalidation in the development server, proxy X-Forwarded-For preservation and socket-peer fallback, and non-truncating aggregate walks above 5,000 rows (with an explicit max still honoured).
- `.venv\Scripts\python.exe -m unittest discover` — **88/88 backend tests passed** against temporary SQLite databases. Original coverage remains, plus Flat vs Apartment, real zero + invalid matching price rejection, Deal/Lead/property synchronization, conflicts, atomic rollback, concurrent property updates, deletion, customer response, notifications, atomic/versioned migration, populated-database preservation, retry, rollback, concurrent initialization, upgrade from the pre-description migration table shape, legacy database baselining missing newer tables, batched matching summary, scoped shell bootstrap counts, Closed Won terminal transitions (including Closed Lost via deal and lead routes), persisted-match response shape, unknown-field rejection during import, and admin password-reset policy enforcement. The repository's documented POSIX equivalent is `.venv/bin/python -m unittest discover`.
- JavaScript syntax checks (`node --check` across app scripts, pages, tools and tests) — passed.
- Python compilation checks (`backend/*.py`, `ml/generate_synthetic.py`) — passed.
- Tests use synthetic leads and temporary SQLite databases; the backend regression suite does not mutate the persistent demo database.
- Performance verification uses the synthetic scratch database. A 50-lead matching check measured concurrent per-lead matching at **~27.66 s** versus one batched `/matching-summary` request at **~1.45 s**, with identical status totals. The authenticated shell now issues one `/bootstrap` request per page instead of separate current-user, notification, and follow-up badge calls, and the development server gzips text assets and proxied JSON and returns `304 Not Modified` for unchanged `ETag` revalidations. In the 1440×900 headless-Chromium profile, dashboard API requests fell **13 → 10** and first-load transfer **986 KB → 216 KB** (**136 KB** on repeat); notifications fell **5 → 2** requests and **627 KB → 5.8 KB**. First-visit property thumbnails remain the largest static-image cost on the leads page.

## Open PR review and scale findings

- **PR #3** (`arena/169e5488-lead-automation`, “production architecture, security fixes, and a 105x faster import”) remains **open and not merged**. Its review findings are resolved on the `pr3-fixes` branch, which merges current `main` (preserving `/api/bootstrap`, shared notification sync, static ETag/304 caching, and API gzip) into the PR's modular architecture. The previous conflicts in `backend/app.py`, `backend/team_routes.py`, and `tools/dev-server.mjs` are resolved; no GitHub CI checks are attached, so verification is from the local suites above.
- Review remediation covered: upgrade-safe `schema_migrations` and legacy baselining; `Closed Won` as a terminal deal state for every transition (including `Closed Lost`) through both deal and lead routes; `ml/pipeline.py` shipping in the Docker image plus a production-mode CI smoke check with secure cookies and demo seeding disabled; preserving a trusted edge's `X-Forwarded-For` in the Node proxy with socket-peer fallback; SQLite-backup-API snapshots for `GET /api/backup`; persisted matches returning the same `{ status, items, alternatives, matches, message }` envelope as live matching; import rows with unknown fields rejected per row rather than silently coerced; admin password resets enforcing the configured password policy; and client aggregate walks no longer silently truncating at 5,000 rows.
- The dashboard/analytics/follow-ups/payments pages still aggregate client-side, walking bounded `fields=summary` pages (up to 5,000 rows per page) until `hasNext` is false. Totals now cover the full visible dataset; a server-side summary endpoint remains the next step for large tenants.
- Measured on synthetic 20,000-lead databases: the earlier capped 5,000-lead summary walk cost **~0.53 s across 5 requests** (2.1 MB raw, ~217 KB gzipped), versus `main`'s single unbounded dashboard fetch at **3.34 s** (17.2 MB raw, ~1.01 MB gzipped). Walking all 20,000 summary rows with 1,000-row pages took **~6.2 s across 20 requests** because SQLite offset pagination slows with depth (95 ms for page 1, 695 ms for page 20); that deep-offset cost is why page size was raised for summary requests and server-side aggregates remain open.
- Re-running the PR’s own `tools/benchmark.py` at 20,000 leads on this machine measured 22 ms for leads page 1, 1.27 s for the capped unbounded array, 347 ms for pending follow-ups, and 462 ms for a 200-row import — 6–8× above the PR’s published figures, so those numbers are hardware-relative.
- At **20,000 synthetic leads / 30,000 follow-ups**, earlier `main` measured a dashboard-shaped load of **20,063 leads = 17.2 MB / 3.34 s** plus **30,178 follow-ups = 8.14 MB / 1.27 s** in the Flask test client. Gzip reduced those bodies to **~1.01 MB** and **~0.28 MB**. The proxy applies that gzip transport compression; the client-side aggregation CPU and the server-side aggregate endpoint remain future work. At the current synthetic demo size (60 leads), dashboard loading remains well under the visible-latency threshold.

## Review rendered checks (synthetic scratch data)

- Live rendered checks used temporary Flask + proxy servers and a scratch SQLite database. Flat matching returned `Match 100%`; relative `/assets/img/prop-house.jpg` passed `checkValidity`; Booking `agreedPrice`, `bookingAmount`, notes, and stage rendered and saved; created + editable Deal forms remained synchronized. Requested Alternatives rendered `Customer response: Requested Alternatives` and `Lead disposition: Pending Response`.
- Rendered completed customer response + disposition, Mock/Live shared output, notification rendering, team rendering, and agent restrictions were checked. Agent rendered Properties has no Add property control, team access is rejected, and lead/payment scope remains restricted. Admin access remained available.
- Isolated rendered dashboard checks at **375 px** and **1440 px** had no horizontal overflow and rendered Property matching + Deals/payments. Injected Properties, Deals, Payments, Installments, and matching failures rendered an explicit incomplete-data warning rather than silently presenting failed loads as zeros/no-match.
- After the shell-performance pass, admin and agent rendered sidebar badges and notification dots matched `/api/bootstrap` counts; seven admin pages and the agent dashboard rendered with zero page errors or failed API responses, and the agent UI showed no Team navigation. The development proxy returned gzip text assets and `304` for unchanged `ETag` revalidation.
- After the PR #3 remediation merge, the live Flask + proxy pair was re-checked in headless Chromium: admin and agent bootstrap badges/dots matched API counts (29 and 8 respectively), seven admin pages rendered with zero page/console errors and zero failed API calls, `/api/leads` and `/api/followups` were gzip-compressed with `Vary: Accept-Encoding`, static assets returned `304` on matching `ETag`, and the agent UI stayed free of Team navigation. Mock-mode rendered checks for lead-search races, `Closed Lost` lost-reason payloads, follow-up pagination, and token-free URLs also passed.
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
- Analytics renders **Evaluated model** metrics when `evaluated` is true, marks mock data as sample-only, displays unavailable metrics as dashes, and does not claim unevaluated model performance. Scoring itself now fails closed when no trained model is loaded.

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
