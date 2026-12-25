# EstateIQ Roadmap — Phases 2–5

**Phases 1–3.8 are implemented.** Schema v6 adds property sources, site visits and agent availability. Phase 4.1 adds AI call simulation. Phase 4.2 adds agent-first Twilio Voice in schema v8.

> Academic summary of the same plan: `docs/FYP_DOCUMENTATION.md` → Chapter 5.

---

## Current workspace

Lead profiles now separate **Overview**, **Communications**, **Contact & consent**, **Matches & deals**, **Tasks** and **History**. The following locations are the starting points for the remaining work.

- **Communications** logs past interactions and saves drafts. Operators review and send drafts here. Agents can request and edit replies to incoming messages.
- **Contact & consent** shows channel permissions and the lead-wide contact block. The external WhatsApp shortcut requires recorded WhatsApp consent and no contact block. The send endpoint checks both again at submission.
- **History** combines activity and communication records. Simulated calls appear here with their outcomes and reviewed summaries.
- **Pipeline settings → Automation rules** shows dry runs, execution state and the latest result. The server switch defaults to off.

## What Phase 1 already provides (the hooks)

| Hook | Location | Consumed by |
|---|---|---|
| Consent gate + DNC block (`403`) | `create_communication`, `record_consent` in `backend/crm_routes.py` | Phase 2 send gate |
| Communication status machine (`Draft/Queued/Sent/Delivered/Failed/Received`) | `communications` table + `_communication_values` | Phase 2 lifecycle |
| Inbound records (`direction: Inbound`) | `communications` | Phases 3–4 (AI reads the thread) |
| Stored rules: `automation_rules` (trigger/condition/action JSON) + `automation_runs` | schema v2 | Phase 5 engine |
| `executionEnabled` reporting | `automation.describe` | Phase 5 controls |
| Deterministic notification/audit pattern | `create_notification`, `record_activity`, `sync_due_notifications` | all phases |
| SLA clock fields | `leads.stage_entered_at`, `last_outbound_at` | Phase 5 no-response triggers |
| Migration discipline | `ensure_column` + `schema_migrations` + `backend/test_migration.py` | every schema change |

---

## Phase 2 — Reviewed SMS, WhatsApp and email sends (implemented)

**Goal:** operators can send a reviewed draft through real providers, with compliance enforced by the Phase 1 gates.

**Implementation**
1. **Channel adapter layer** — new package `backend/channels/`:
   - `base.py` — `send(message) → provider_id` interface + status callback contract;
   - `sms_whatsapp.py`, `email.py` — Twilio and SMTP adapters configured through environment variables;
   - `mock.py` — deterministic fake adapter used by tests and keyless demos.
2. **Send endpoint** — `POST /api/communications/{id}/send`:
   - re-checks DNC (`403`) and consent (`Granted` required for `WhatsApp/SMS/Email/Call`);
   - transitions `Draft → Queued → Sent`, stores `provider` + `provider_message_id` + `queued_at`;
   - writes an activity row (`communication_sent`).
3. **Provider webhooks** — `POST /api/webhooks/provider` (signature-verified): `Delivered` / `Failed` / inbound messages; inbound messages create `communications` records (`direction: Inbound`).
4. **Opt-out keywords** — inbound "STOP"/"UNSUBSCRIBE" records `OptedOut` consent via the existing `record_consent` logic (flips DNC automatically).
5. **UI** — "Send" action on `Draft` records in the lead-detail communications panel; delivery-status pill; provider settings note in pipeline settings (read-only env indicator).

**Schema** — additive columns on `communications`: `provider TEXT NOT NULL DEFAULT ''`, `provider_message_id TEXT NOT NULL DEFAULT ''`, `queued_at TEXT NULL`; `SCHEMA_VERSION 2 → 3` through the standard atomic path.

**Compliance:** nothing sends without `Granted` consent and without `do_not_contact = 0` — both already enforced; Phase 2 makes them operational. Every send is an activity + a communication row (audit complete).

**Tests:** `backend/test_phase2.py` covers consent, duplicate sends, provider requests, callbacks, opt-outs and upgrading existing records. `tests/phase2-api.test.cjs` covers browser requests and errors.

### Provider setup

Set variables in the Flask process environment and restart Flask. Pipeline settings displays the configured channels. Unconfigured channels show **Unavailable**.

- **Demo** — set `ESTATEIQ_MESSAGING_MODE=mock` to simulate all three channels. Unset it for live providers.
- **Twilio** — set `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_SMS_FROM` and/or `TWILIO_WHATSAPP_FROM` (international numbers beginning with +). Set `ESTATEIQ_WEBHOOK_URL` to the exact public HTTPS URL ending in `/api/webhooks/provider` without a query string. Configure the same URL for incoming messages using POST. EstateIQ appends the communication ID to outbound status callbacks. WhatsApp uses free-form text within the provider's allowed conversation window.
- **SMTP** — set `SMTP_HOST`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM` and optionally `SMTP_PORT` (implicit TLS, default 465). SMTP acceptance records Sent. For inbound mail and delivery reports, configure a trusted relay to submit signed events as described in [API_CONTRACT.md](API_CONTRACT.md).
- **Signed JSON events** — set `ESTATEIQ_WEBHOOK_SECRET` to a separate shared secret for the relay. Twilio form callbacks use the account token.

A provider timeout may leave delivery uncertain. Check provider history before preparing a replacement draft. If the process stops mid-send, the durable claim stays Queued until a matching callback resolves it.

---

## Phase 3 — AI reply suggestions (implemented)

In a lead profile, open **Communications** and select **Suggest reply** beside an inbound SMS, WhatsApp message or email. Review and edit the text, then select **Save draft**. Sending requires a separate confirmation and the Phase 2 consent checks.

Set `OPENAI_API_KEY` in the Flask environment and restart Flask to enable OpenAI Responses API suggestions. The default model is `gpt-4.1-mini`. Set `ESTATEIQ_REPLY_MODEL` to select another compatible model. With no key, the composer labels the result **Template suggestion** and uses local rules for visits, pricing and availability. Provider errors leave the original message intact and allow manual drafting.

The model receives the property type, preferred location, purpose and up to eight messages from the same channel ending with the selected inbound message. The request excludes contact fields, internal notes and unsent drafts. Message text can contain details customers supplied. Requests use `store: false`.

The endpoint records an `ai_reply_suggested` activity for each successful suggestion. Only the agent's explicit save creates a draft. The implementation uses the existing schema and records the source on the activity. See [API_CONTRACT.md](API_CONTRACT.md) and `backend/test_phase3.py` for endpoint behavior.

---

## Phases 3.1–3.5 — Supervised lead management

| Phase | Implemented workflow |
|---|---|
| 3.1 Customer memory | Agents confirm, correct or retire details in Intelligence. Each field has one current value and a history. A source edit retires affected facts. |
| 3.2 Tools and permissions | Agents can inspect available properties, create tasks, save consent-checked drafts, schedule follow-ups and mark urgent escalations. |
| 3.3 Internal automation | New leads, incoming messages, inventory changes and overdue follow-ups generate reviews. Event processing retries failures and records attempts. |
| 3.4 Next Best Action | Rules use message intent, lead priority, confirmed budget context, open tasks and live inventory. The original message accompanies the recommendation. |
| 3.5 Work queue | Dashboard search, action filters, decision counts, snooze and dismissal. Admins can reassign a lead and its work. |

The dashboard and Intelligence tab process pending events when opened. For scheduled processing run `python -m flask --app backend.app:create_app lead-worker` with the same database settings as the web app. Each pass checks overdue follow-ups and processes up to 50 events. The worker runs every minute. The admin run log is available at `GET /api/work-queue/runs`.

The system uses keyword rules for English and selected Roman Urdu phrases. Agents verify facts before saving them. Property lookup uses confirmed location, property type and a numeric budget ceiling when available. A 24-hour snooze hides a recommendation from the dashboard. The lead profile retains it for review. Drafts require separate send review. Escalation creates an urgent task for the assigned agent.

## Phases 3.6–3.8 — Property knowledge, scheduling and evaluation

- **3.6 Property knowledge** — Admins approve or withdraw text excerpts in Properties → Sources. Include the document name and page. Intelligence → Check properties retrieves up to three available listings with current prices, locations and approved excerpts. The source endpoint supports keyword search.
- **3.7 Scheduling** — Site visits on the lead profile supports availability checks, booking, rescheduling, cancellation and recorded outcomes. Agents can block personal time. Times display in the browser's local zone and persist in UTC. A visit occupies its start time up to the end time. Pending meeting and site visit reminders reserve their due instant. Availability reflects the internal calendar.
- **3.8 Evaluation** — Run `python -m backend.evaluation` for the labeled English, Roman Urdu and Urdu intent examples. The admin evaluation endpoint returns mismatches. Dashboard acceptance equals approved decisions divided by all approved and dismissed decisions in the current ownership scope. The regression set measures task classification on specific examples. Live acceptance measures agent choices.

## Phase 4 — AI Calling

**4.1 implemented** — Open a lead and choose AI calls or Communications → Simulate AI call. A valid number, granted Call consent, an open lead and a callback permission reference are required. The agent chooses a purpose and language, confirms the recipient and plays the customer. The scripted simulation supports English, Urdu and Roman Urdu. A saved review can create an internal task due in 24 hours.

The simulation uses a text dialogue and keyword rules. It records outcomes, elapsed time and transcript history. Simulated opt-outs end the exercise and block task creation for that session. Actual consent changes are handled through Contact & consent. A simulation leaves contact clocks untouched.

**4.2 implemented** — Communications → Call lead rings the assigned agent first. The agent reviews both numbers and presses 1 on their phone to connect. Signed callbacks update call progress, outcome and duration. The server checks current lead ownership, phone numbers, Call consent, lead status and Do Not Contact before dialing the lead. See [Twilio setup](CALLING_PILOT.md#twilio-voice-setup).

**Phase 4.3** — Browser voice rehearsal with Retell AI, ElevenLabs and OpenAI Realtime. Agents can mute, end, edit the transcript and save an internal note. Chrome workflow tested with provider doubles.

**Phase 4.4** — Manual Twilio AI viewing callbacks with provider selection, keypad consent, assigned-agent transfer, opt-out and call history. Browser and carrier tests use doubles. Off by default.

**Phase 4.5** — Dashboard call reviews, structured voice-agent recaps, recovery for missed calls and failed transfers, editable task proposals and summary-only approval. No automatic redial. Chrome tested with simulated providers.

**Phase 4.6** — Automatic Twilio status reconciliation, provider API checks and staff test controls with audio verdicts. Live staff calls deferred until provider configuration.

- **Phase 4.7 — Pending**
- **Phase 4.8 — Pending**
- **Phase 4.9 — Pending**

Live staff testing remains deferred. See the [calling pilot](CALLING_PILOT.md).

---

## Phase 5 — Automation Rule Execution (in progress)

**5.1 implemented — Internal actions and previews.** Admins can dry-run saved rules against current lead data, toggle a rule and see its latest result in Pipeline settings → Automation rules. A preview simulates the trigger against current records, including when execution is off. It never enqueues work.

Set `ESTATEIQ_AUTOMATION_ENABLED=1` and restart the API to allow active supported rules to run on future events. Review existing active rules before enabling. Unset the flag and restart to disable execution. Supported events are `lead_created`, `stage_changed` on lead edits and `opt_out` on refusal or opt-out. Conditions include `stage` and `minScore`. Supported actions are assigned tasks, unsent drafts, internal notifications and confirming the contact block on opt-out. Evaluations are audited. Closed or contact-blocked leads cannot receive rule-created tasks or drafts.

**5.2 implemented — Scheduled follow-ups and SLA escalation.** Under Pipeline settings → Automation rules, edit the no-response rule or add an SLA escalation rule. Preview with Dry run before switching it on. Unlike events in 5.1, timers include existing eligible leads. Run due checks evaluates all enabled timer rules immediately.

- No response requires an outbound contact in the current stage, no recorded later reply and no pending follow-up. The default wait is 48 hours. Choose a Call, WhatsApp or Email follow-up and its deadline relative to scheduling (default 24 hours). A follow-up is an internal reminder assigned to the current owner. A later reply does not delete an existing reminder.
- SLA rules use the first active policy. The first-response clock restarts on stage entry. Open tasks and pending follow-ups use the overdue grace period. The owner is notified and active administrators receive escalations when enabled. Existing on-demand reminders continue independently.
- Closed and contact-blocked leads are excluded. Runs are deduplicated per rule and contact, stage entry or overdue item. No messages are dispatched.
- Set `ESTATEIQ_AUTOMATION_ENABLED=1` and restart the API. The standard `python -m backend.app` process checks timers every minute. For WSGI deployments run `python -m flask --app backend.app:create_app automation-worker` against the same database with the same settings.

**Pending** — Controlled outbound sending. Automatic sending stays unavailable pending channel and calling validation.

**Build**
1. **Event-driven engine** — `backend/automation.py` with evaluation hooked at existing code points:
   - `create_lead` → `lead_created` triggers;
   - `update_lead` stage change → `stage_changed` / `no_response` triggers;
   - `record_consent` → `opt_out` trigger;
   - `backend/timers.py` → `sla_breach` and `no_response` timer triggers.
2. **Actions reuse Phase 1 primitives:** `create_task`, `create_draft` (creates a `Draft` communication), `set_dnc`, `notify` — and finally `send`, which routes through the Phase 2 adapter **behind the same consent gate** (a rule can never send to a DNC or non-consented lead).
3. **Audit** — every evaluation writes an `automation_runs` row (`rule_id`, `lead_id`, `status: executed|skipped|failed`, `details_json`); `serialize_automation_rule` flips `executionEnabled` to the real per-rule value.
4. **Controls** — dry-run endpoint `POST /automation/rules/{id}/dry-run` (evaluates + reports without writing), per-rule `isActive` toggle (already editable), admin kill-switch config flag.
5. **UI** — pipeline settings automation section: enable/disable, last-run status from `automation_runs`, dry-run button.

**Schema:** expected **no changes** (tables exist); at most a `config` key for the kill-switch (e.g. existing settings row or env var `ESTATEIQ_AUTOMATION_ENABLED`).

**Tests:** `backend/test_phase5.py` — trigger coverage per rule type, action primitives, DNC/consent impossibility (rule attempts send → blocked), audit rows written, dry-run writes nothing, kill-switch stops everything. Migration suite must stay green (no schema change expected).

---

## Cross-phase engineering rules

1. **Migration discipline:** additive columns only; first `iso_datetime()` inside the transaction; `backend/test_migration.py` (empty-DB rollback, populated-DB fail+retry no-op, concurrency) stays green for every schema change.
2. **Live-only frontend (done):** the browser mock database and all mock fallbacks were removed; every `EQ.api` method calls the Flask API, so new API methods need only the live path.
3. **Tests both sides:** each phase adds `backend/test_phaseN.py` and a frontend suite; current baseline **79 backend + 15 frontend**.
4. **Docs with the phase:** `API_CONTRACT.md`, `DATABASE_DOCUMENTATION.md`, `FUNCTION_REFERENCE.md`, and this roadmap are updated in the same change-set.
5. **Roles unchanged:** Admin + Agent only. Provider/LLM/voice keys are env-only; adapters must degrade gracefully when keys are absent; no new infrastructure beyond a worker loop if the send queue needs it.

## Suggested order and why

`Phase 2 (send) → Phase 3 (AI drafts) → Phases 3.1–3.8 (supervised workflows) → Phase 4 (AI calls) → Phase 5 (controlled outreach) → Phase 6 (performance and feedback)`

- Phases 3–4 are human-in-the-loop on top of Phase 2's send path;
- Phase 5 auto-sends only through the proven Phase 2 path with the proven Phase 1 gates;
- alternative: a **drafts/tasks-only automation slice** could be pulled earlier (it uses only Phase 1 primitives and needs no providers) — decision point before starting Phase 2.
