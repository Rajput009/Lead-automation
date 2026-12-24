# EstateIQ Roadmap — Phases 2–5

**Status:** Phase 1 (CRM foundation) is **complete** (schema v2, 26 tables, 82 endpoints). **Phase 2 (real sending) is complete** (schema v3: `Queued` CHECK widening + `provider`/`provider_message_id`/`queued_at` columns via transactional table rebuild; `backend/channels/` adapter package with mock fallback; gated send endpoint; signature-verified webhooks; STOP/UNSUBSCRIBE opt-out; Send UI + provider indicator; `backend/test_phase2.py` (10) + `tests/phase2-api.test.cjs` (4) — baseline now **75 backend + 14 frontend tests green**). This document is the operational plan for the remaining phases: what gets built, where it plugs into existing code, what schema it needs, and how it is verified.

> Academic summary of the same plan: `docs/FYP_DOCUMENTATION.md` → Chapter 5.

---

## What Phase 1 already provides (the hooks)

| Hook | Location | Consumed by |
|---|---|---|
| Consent gate + DNC block (`403`) | `create_communication`, `record_consent` in `backend/crm_routes.py` | Phase 2 send gate |
| Communication status machine (`Draft/Queued/Sent/Delivered/Failed/Received`) | `communications` table + `_communication_values` | Phase 2 lifecycle |
| Inbound records (`direction: Inbound`) | `communications` | Phases 3–4 (AI reads the thread) |
| Stored rules: `automation_rules` (trigger/condition/action JSON) + empty `automation_runs` | schema v2 | Phase 5 engine |
| `executionEnabled: false` reporting | `serialize_automation_rule` | Phase 5 flag flip |
| Deterministic notification/audit pattern | `create_notification`, `record_activity`, `sync_due_notifications` | all phases |
| SLA clock fields | `leads.stage_entered_at`, `last_outbound_at` | Phase 5 no-response triggers |
| Migration discipline | `ensure_column` + `schema_migrations` + `backend/test_migration.py` | every schema change |

---

## Phase 2 — Real WhatsApp/SMS/Email Sending (manual send first) ✅ **complete**

**Goal:** operators can send a reviewed draft through real providers, with compliance enforced by the Phase 1 gates.

> **Delivered:** everything below shipped as specified, with one sequencing detail made explicit — because SQLite cannot `ALTER` a CHECK constraint, the `Queued` status arrived via a transactional `communications` table rebuild inside the existing atomic migration path (`SCHEMA_VERSION 2 → 3`), exactly as `docs/FYP_DOCUMENTATION.md` §5.1 planned. The send flow persists `Draft → Queued` (committed `queued_at`) *before* the adapter call, then `Queued → Sent` or `Queued → Failed`; adapters run outside the transaction so no network I/O happens under `BEGIN IMMEDIATE`. Keyless environments resolve to the deterministic mock adapter (`mock-{communicationId}`), and the webhook fails closed (503) when `ESTATEIQ_WEBHOOK_SECRET` is unset. `POST /channels/status` powers the read-only provider indicator in pipeline settings.

**Build**
1. **Channel adapter layer** — new package `backend/channels/`:
   - `base.py` — `send(message) → provider_id` interface + status callback contract;
   - `sms_whatsapp.py`, `email.py` — provider adapters (env-configured credentials, never stored in the DB);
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

**Tests:** `backend/test_phase2.py` (gate re-checks, state machine, webhook signature, STOP keyword), adapter behavior in `tests/phase2-api.test.cjs`.

---

## Phase 3 — AI-Powered Reply Drafts

**Goal:** an AI suggests a reply from the conversation context; a human always approves and sends.

**Build**
1. **Endpoint** — `POST /api/leads/{id}/communications/{id}/suggest-reply`:
   - builds thread context from `communications` (inbound + outbound) + lead profile basics;
   - calls an LLM provider (env key) → returns suggested text; **no DB write except an audit trail**;
   - fallback: template-based suggestion when no key is configured (keeps demo/test environments working).
2. **UI** — "Suggest reply" button in the communications panel; suggestion appears in the draft composer for editing; user saves as `Draft` (Phase 1) then sends via Phase 2 flow.
3. **Audit** — activity row `ai_reply_suggested` per generation; optional `suggested_by_ai` flag column on `communications` when a draft came from AI.

**Schema (optional, additive):** `communications.suggested_by_ai INTEGER NOT NULL DEFAULT 0`.

**Safety line:** AI never writes `Sent`/`Delivered` and never bypasses the consent/DNC gates — it only proposes text for the existing draft flow.

**Tests:** endpoint contract + fallback behavior (no key → template), audit written, no-status-change guarantee.

---

## Phase 4 — AI Calling

**Goal:** click-to-call now, AI-assisted calling next, all recorded on the same timeline.

**Build**
1. **Click-to-call** — `POST /api/leads/{id}/calls` through a voice adapter (Twilio-style):
   - consent check on the `Call` channel (same gates as messaging);
   - result logged as a `communications` record (`channel: Call`, `direction: Outbound`) — renders on the existing timeline with zero new UI concepts.
2. **AI voice agent** — scripted outbound flow with STT/TTS:
   - transcript stored (new `call_transcripts` table or additive `transcript TEXT` column on `communications`);
   - parsed outcome → existing `communications.outcome` field; summary activity row.
3. **Compliance** — recordings/transcripts retention documented in `DATABASE_DOCUMENTATION.md`; DNC applies to calls exactly as to messages; manual call logging remains the fallback.

**Schema (pick one at implementation time):** additive `communications.transcript` + `recording_url`, or a `call_transcripts` table (`id`, `communication_id FK`, `duration_seconds`, `transcript_text`, `created_at`).

**Tests:** consent gate on calls, timeline rendering data-shape, adapter behavior.

---

## Phase 5 — Automation Rule Execution (Auto-Send)

**Goal:** stored rules actually run — **last**, because auto-sending is only safe after Phases 2–4 prove channels, consent, and audit.

**Build**
1. **Event-driven engine** — `backend/automation.py` with evaluation hooked at existing code points:
   - `create_lead` → `lead_created` triggers;
   - `update_lead` stage change → `stage_changed` / `no_response` triggers;
   - `record_consent` → `opt_out` trigger;
   - `sync_due_notifications` → `sla_breach` / timer triggers.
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
3. **Tests both sides:** each phase adds `backend/test_phaseN.py` and a frontend suite; current baseline **75 backend + 14 frontend** (after Phase 2).
4. **Docs with the phase:** `API_CONTRACT.md`, `DATABASE_DOCUMENTATION.md`, `FUNCTION_REFERENCE.md`, and this roadmap are updated in the same change-set.
5. **Roles unchanged:** Admin + Agent only. Provider/LLM/voice keys are env-only; adapters must degrade gracefully when keys are absent; no new infrastructure beyond a worker loop if the send queue needs it.

## Suggested order and why

`Phase 2 (send) → Phase 3 (AI drafts) → Phase 4 (AI calls) → Phase 5 (auto-execute)`

- Phases 3–4 are human-in-the-loop on top of Phase 2's send path;
- Phase 5 auto-sends only through the proven Phase 2 path with the proven Phase 1 gates;
- alternative: a **drafts/tasks-only automation slice** could be pulled earlier (it uses only Phase 1 primitives and needs no providers) — decision point before starting Phase 2.
