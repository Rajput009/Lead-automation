# Plan — closing the five competitive gaps

*Written 11 December 2026. Companion to `docs/MARKET_COMPARISON.md`, which
identified these gaps. This is a build plan, not a promise of scope.*

The five gaps, in the order the market punishes them:

| # | Gap | Why it is this rank |
|---|---|---|
| 1 | No WhatsApp / SMS / email sending | Every Pakistani vendor leads with it; today reminders only reach the agent |
| 2 | No Zameen / Graana / Facebook Lead Ads intake | Leads land in a phone, not the CRM; the CRM becomes a reporting afterthought |
| 3 | No commission splits | "What did I earn?" is the agency owner's first question about a deal |
| 4 | No token / bayana flow | The money sequence in a Pakistani sale is token → bayana → balance |
| 5 | No CNIC / document records | Transfers need identity and paperwork; disputes need a trail |

## The sequencing decision

Three of these need the **same two things that do not exist yet**:

- an **outbox table + background worker** (nothing today runs off the request
  thread — `sync_due_notifications` is recomputed on every inbox load), and
- a **document/blob store** outside SQLite.

So the plan is **foundation → delivery → intake → commercial**, not five parallel
tracks. Phase 0 is not a feature; it is what stops Phase 1 and 2 from being
rewritten.

```
Phase 0  outbox + worker + provider abstraction + audit      (~6 days)   gap 1,2
Phase 1  WhatsApp / SMS / email delivery + consent + retry    (~10 days)  gap 1
Phase 2  intake: form + webhook + portal parsers + dedupe     (~10 days)  gap 2
Phase 3  commission splits on deals                           (~7 days)   gap 3
Phase 4  token/bayana receipts + CNIC + documents             (~12 days)  gaps 4,5
         ────────────────────────────────────────────────────────────────
         ~45 developer-days, 8–10 calendar weeks with review/testing
```

Each phase ships independently, behind a config flag, with its own migration and
tests. Nothing here requires touching the scoring model, the auth model, or the
response envelope — that is the benefit of the architecture work already done.

---

## Phase 0 — foundation (~6 days)

**Why first.** A background worker is needed by Phases 1 and 2 and would be
needed later by any automation. Building it now, once, is cheaper than two
schedulers.

### 0.1 Outbox + worker

- Migration 5: `outbox` table —
  `id, channel, to_address, template, payload_json, dedupe_key (unique),
  status (queued|sending|sent|failed|dead), attempts, next_attempt_at,
  last_error, related_type, related_id, created_at, sent_at`.
- `tools/worker.py`: a single `python -m tools.worker` loop, `SELECT … WHERE
  status='queued' AND next_attempt_at<=now`, claim with `BEGIN IMMEDIATE`
  (already the write pattern), exponential backoff, max attempts → `dead`.
- Delivery is **at-least-once**; `dedupe_key` makes the producer side
  exactly-once for the cases that matter (one reminder per installment per day).
- No new runtime dependency: the worker is a second container in
  `docker-compose.yml`, reusing `backend/`, the same DB file, and the existing
  config loader. Adding Redis or Celery here would be unjustified at this size —
  revisit only if the agency exceeds a few thousand messages a day.

### 0.2 Provider abstraction

`backend/services/messaging.py` with one interface and three adapters:

```python
class Channel(Protocol):
    def send(self, message: OutboundMessage) -> DeliveryResult: ...
```

| Channel | Provider | Notes |
|---|---|---|
| WhatsApp | Meta WhatsApp Cloud API | Template messages only, outside the 24-hour window. No unofficial gateways — they get numbers banned, and a CRM losing an agency's WhatsApp number is unforgivable |
| SMS | Twilio *or* a local aggregator | Pakistani aggregators are cheaper per SMS; keep both configurable |
| Email | SMTP (any provider) | Password reset also needs this — currently the API issues a token and sends nothing |

Adapters are selected by `ESTATEIQ_MESSAGING_*` env vars and **refuse to start in
production if unconfigured**, mirroring the existing `ALLOW_SELF_REGISTRATION`
guard. In development, a `console` adapter logs instead of sending.

### 0.3 Audit

Every outbound message becomes two `activities` rows (`message_queued`,
`message_sent`, with `mode` and provider id). The existing activity table is the
audit trail; keep using it rather than inventing a second one.

### 0.4 Decision gate

Before Phase 1 starts: which WhatsApp sender (agency's own number vs. a shared
sender), and which SMS aggregator. Both are commercial decisions, not code.

---

## Phase 1 — WhatsApp / SMS / email delivery (~10 days) → gap 1

### 1.1 Consent is a hard prerequisite

`leads` gains `whatsapp_opted_in_at`, `sms_opted_in_at`, `email_opted_in_at`,
`opt_out_at`, `opt_out_reason`, plus a `consent_events` audit table. Consent is a
**WhatsApp Business policy requirement**, not just good practice: messaging a
number that never opted in gets the sender restricted. The public inquiry page
already captures consent explicitly; reuse that pattern.

Rules enforced in one place (`messaging.py`), not per route:

- no message without a non-null opt-in for that channel,
- opt-out ("STOP") from an inbound message sets `opt_out_at` and suppresses all
  channels immediately,
- quiet hours (`ESTATEIQ_QUIET_HOURS=21:00-09:00` local) defers to the next slot
  instead of dropping — an installment reminder at 23:40 is a complaint.

### 1.2 Templates

`message_templates` table: `key, channel, locale, body, variables_json, approved`.
Seeded with the five that actually get used:

| Key | Trigger | Variables |
|---|---|---|
| `installment_due` | T-3 days before `installments.due_date` | name, amount, due date, plan |
| `installment_overdue` | T+1 day, repeating weekly | name, amount, days late |
| `followup_reminder` | Follow-up due today, to the **agent** | agent name, lead name, time |
| `inquiry_received` | Public inquiry submitted | name, property, assigned agent |
| `deal_update` | Deal stage change | name, stage, property |

WhatsApp needs pre-approved templates; SMS and email reuse the same body. Keep
the template set small — every template is a support burden.

### 1.3 Producers

| Producer | Where | Dedupe key |
|---|---|---|
| Installment reminders | `sync_due_notifications` sweep, moved to the worker | `inst:<id>:due:<date>` |
| Overdue escalation | worker daily sweep | `inst:<id>:overdue:<week>` |
| Follow-up reminders | worker, respecting quiet hours | `followup:<id>:reminder` |
| Inquiry acknowledgement | public inquiry route → outbox | `inquiry:<id>:ack` |
| Password reset email | `routes/auth.py` (closes a Round-1 gap at the same time) | `reset:<token>` |

**Old behaviour stays intact.** In-app notifications continue exactly as now; the
outbox is additive. If messaging is unconfigured, nothing breaks — the worker
container simply isn't started.

### 1.4 Inbound reply handling (included deliberately)

WhatsApp inbound webhooks are not "later": an opt-out path is required, and
"STOP" must work the day the first template is sent. The webhook also records a
`customer_response` on the matching follow-up, which the schema already supports.

### 1.5 UI

- Lead detail: channel badges (✓ opt-in / opted-out), "Send WhatsApp" with
  template picker, message history from `activities`.
- Admin: template editor, provider test-send, outbox health (queued / failed /
  dead) on the dashboard.
- Payments: "Remind" button on an overdue installment → one message, deduped.

### 1.6 Tests

Consent suppression, opt-out propagation, quiet hours deferral, template
variable validation, dedupe (double-submit sends once), retry/backoff and
`dead` transition, provider failure does not fail the request, unconfigured
provider refuses production start. **~18 tests.** Providers are faked with a
local `console` adapter; no test touches the network.

### 1.7 Risk

Sender reputation and template approval take days of calendar time, not
developer time. Start the WhatsApp Business account paperwork in Phase 0.

---

## Phase 2 — lead intake (~10 days) → gap 2

Two directions in one phase because they share a webhook framework.

### 2.1 Inbound webhook framework

- `inbound_sources` table: `id, name, kind (form|webhook|portal), token_hash,
  field_map_json, default_source, default_agent_id, active, last_seen_at,
  received_count`.
- `POST /api/intake/<source_slug>` — **no session auth**; authenticates with a
  per-source bearer token stored hashed, rate-limited with the existing
  `enforce_auth_rate_limit`, honeypot-aware like the public inquiry route.
- `intake_events` table with the **raw payload** and the derived lead id, so a
  parser bug is diagnosable and replayable. Idempotent on
  `(source_id, external_id)` — portals retry, and a retry must not create a
  second lead.
- Unknown fields are logged, not rejected — a parser must never lose a lead
  because a portal added a column. (Contrast with `POST /api/leads`, which
  correctly rejects unknown fields; intake is a different contract and this
  difference must be documented.)

### 2.2 Processors

| Source | How | Notes |
|---|---|---|
| Website form | JSON POST, no mapping needed | The public inquiry page can migrate onto this, deleting a bespoke route |
| Generic webhook | Fully configurable `field_map_json` (dot paths → lead fields) | Covers OLX, Meta Lead Ads, Zapier/Make, anything with a webhook |
| Facebook Lead Ads | Meta webhook + `leadgen_id` fetch | Needs a Meta app; same app as WhatsApp — do it once |
| Zameen / Graana | Polling adapter **only if** the agency has an API agreement | See below |

**On Zameen and Graana specifically:** I will not design a scraper. Both sites
prohibit automated collection in their terms, they break silently, and an agency
blaming EstateIQ for a legal notice is a worse outcome than missing the feature.
Both offer agency-facing packages; the realistic integration is their official
API or a forwarded-email/WhatsApp parser. The plan therefore ships the generic
webhook first (which covers an API the day access is granted) and leaves the
portal parser as a thin adapter behind the same interface. **This is the one
place where the market comparison's "no portal integration" needs a commercial
prerequisite before code, not after.**

### 2.3 Routing and dedupe

Reuse what exists: `find_duplicate_lead` (now index-backed via `phone_key`) and
`_next_inquiry_owner` (least-loaded-first). A portal enquiry that duplicates an
existing lead returns 200 with `related: true` and does **not** create a second
lead — it appends an activity and, optionally, re-opens a `Not Interested` lead.
Round-robin vs. least-loaded is already a documented choice; keep it.

### 2.4 Tests (~14)

Idempotent replay, token auth (wrong/absent/rotated), rate limit, field-map
edge cases (missing phone, unicode name, lakh/crore strings), duplicate merge
path, honeypot, raw payload retention, and a fixture per source so a parser
change is caught.

---

## Phase 3 — commission splits (~7 days) → gap 3

Mostly a data-modelling task; the arithmetic is easy, the rules are not.

### 3.1 Schema (migration 6)

- `commission_plans`: `id, name, basis (percent_of_price|fixed), rate_bps,
  payer (buyer|seller|both), active`.
- `deal_commissions`: `id, deal_id, plan_id, role (agency|agent|co_agent),
  user_id, share_bps, gross_amount, net_amount, status (accrued|payable|paid),
  paid_at`.
- Snapshot, not live-calculate: when a deal closes, write rows. A later rate
  change must not rewrite last quarter's payout.

### 3.2 Rules, stated explicitly

- `share_bps` across agency+agents must sum to 10,000 — enforce in the
  transaction, not the UI.
- Buyer and seller side can both be earned (`payer=both` → two collections).
- Co-agent deals: split agreed **before** close; block close if a co-agent is
  assigned but has no share.
- Only closeable when the deal reaches `Closed Won` (that transition is already
  terminal and already audited, B2).
- Rounding: compute net in bps from `agreed_price`, round **down** to the rupee,
  and record the residual on the agency row so totals always reconcile exactly.

### 3.3 API + UI

- `GET/POST /api/commission-plans`, `GET /api/deals/<id>/commissions`,
  `POST /api/deals/<id>/commissions/accrue`, `POST /api/commissions/<id>/pay`.
- `GET /api/reports/commissions?from=&to=&agent=` — payout per agent for a month.
  This is the report an owner actually asks for; it is also the natural first
  server-side aggregate (the dashboard currently aggregates in the browser).
- Deal detail: commission panel. Team page: "what I'm owed".

### 3.4 Tests (~10)

Split sums, both-payer deals, co-agent guard, immutability after close, rounding
residual, permission (agent sees own, admin sees all), accrual idempotency.

---

## Phase 4 — token / bayana receipts, CNIC, documents (~12 days) → gaps 4, 5

### 4.1 Money sequence

`deals` currently has `booking_amount` and a stage list. Add:

- `deal_receipts`: `id, deal_id, kind (token|bayana|installment|balance|other),
  amount, received_at, method (cash|bank|raast|cheque), reference, receipt_no,
  document_id, created_by`. Append-only; a mistake is a reversing row, never an
  edit.
- Deal stages become `Negotiation → Token → Bayana → Agreement → Transfer →
  Closed Won`, with the existing stage values migrated, not dropped. `Closed Won`
  stays terminal.
- Receipt PDF: generated server-side from a template, stored via 4.2, and the
  number sequence is per-agency and gapless (`receipt_no` already exists on
  `payments`; reuse the format).

### 4.2 Documents and CNIC

- **Storage first.** Files do not belong in SQLite. `storage/` abstraction with a
  local-filesystem driver (default, Docker volume) and an S3-compatible driver.
  `documents` table holds metadata only: `id, owner_type (lead|deal|property),
  owner_id, kind (cnic_front|cnic_back|agreement|receipt|noc|other), filename,
  mime, size, sha256, uploaded_by, uploaded_at, deleted_at`.
- CNIC as **structured data**, not a free-text note: `lead_identities` with
  `kind ('cnic'), number, name_on_id, verified_at, verified_by`, and the number
  **masked in every non-admin response and masked in logs** — it is the single
  most sensitive field in the system. Only admin and the owning agent see the
  full value; export requires an explicit action and is audited.
- Retention and deletion rules documented, not implied: soft delete, 30-day
  recovery, then hard delete with the file.

### 4.3 Why this phase is last and largest

It touches files, PDFs, masked PII, and money-shaped records that people will
argue about. Doing it after commission splits means the receipt rows have a deal
and a payout to attach to. Doing it before would create rework.

### 4.4 Tests (~16)

Upload type/size limits and mime sniffing, sha256 dedupe, access control per
owner, CNIC masking in every response shape and in the log scrubber, PDF
generation determinism, receipt numbering under concurrency (two simultaneous
receipts must not share a number), append-only enforcement, soft delete/restore.

---

## Cross-cutting requirements

| Concern | Rule for all five features |
|---|---|
| Config | Every new integration is `ESTATEIQ_*`, defaulted **off**, and production refuses to start half-configured |
| Error contract | New routes use `ApiError`; providers never leak vendor errors to the client, only a code |
| Logging | Never log message bodies, CNIC, or document contents; extend the existing redactor and test it |
| Rate limits | Intake is unauthenticated — it must be limited per source *and* per IP |
| Performance | Benchmarks must not regress; `tools/benchmark.py` gains outbox drain and intake throughput |
| Security review | Every phase gets the same adversarial pass B1–B8 came from, with regressions committed |
| Docs | `ARCHITECTURE.md`, `API_CONTRACT.md`, `.env.example` updated in the same commit as the code, not after |

## Effort and what it buys

| Phase | Dev-days | Market effect |
|---|---|---|
| 0 | 6 | Nothing visible; unblocks 1 and 2 |
| 1 | 10 | Ends the single biggest gap vs. every Pakistani vendor |
| 2 | 10 | Stops leads living in agents' phones |
| 3 | 7 | Answers "what did I earn", which no competitor gets wrong |
| 4 | 12 | Makes a deal defensible in a dispute; enables the "money sequence" story |

**~45 developer-days.** With review, tests and the WhatsApp/Meta account
paperwork interleaved: **8–10 weeks** for one competent developer. Phases 1 and 3
together (~17 days) change the sales conversation the most per day spent.

## Deliberately not in this plan

- **Portal scraping.** Legal and fragile; needs a commercial agreement instead.
- **An autonomous AI sales agent** (Lofty-class). Different product, different
  risk profile; the score should be retrained on real outcomes first.
- **A mobile app.** A responsive UI plus offline-tolerant intake forms covers most
  site visits; a native app is a separate programme.
- **Multi-tenancy.** Stays single-agency until there is a second customer.
- **Postgres.** SQLite is not the bottleneck at this scale; the outbox worker adds
  a second writer, which the existing `BEGIN IMMEDIATE` + `busy_timeout` pattern
  already handles.

## To start, I need four decisions

1. **WhatsApp sender:** the agency's own number on WhatsApp Cloud API (cheapest,
   needs business verification) or a BSP with a shared sender (faster, monthly
   fee)?
2. **SMS:** Twilio (simple, foreign pricing) or a local aggregator (cheap,
   contract)?
3. **Zameen/Graana:** does the agency already pay for an agency package with API
   access, or is the realistic path a forwarded-email parser? This decides
   whether Phase 2's portal adapter is 1 day or 6.
4. **Phase order:** confirm 1 → 2 → 3 → 4, or start with commissions (Phase 3)
   because it is self-contained and needs no external accounts?
