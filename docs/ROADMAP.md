# EstateIQ — Remaining roadmap and acceptance tests

This roadmap expands the [implemented phases reference](#implemented-phases-reference-phases-152), [calling pilot](CALLING_PILOT.md), and existing automated test suites into detailed remaining phases and measurable acceptance criteria.

The system is currently at **Phase 5.4**. The foundations, controlled automatic messaging (fixture-tested) and multi-step lead nurturing (14-day simulated-clock tested) are implemented; live AI calling, live channel delivery verification, Phases 5.5–5.8 and production validation remain unfinished.

Phases 4.7–4.9 and Phase 6 are expanded into implementation phases and measurable acceptance criteria below. Phases 7–9 cover additional recommendations for making EstateIQ a production-ready agentic CRM.

---

## 1. Overall progress

| Phase | Feature | Status |
|---|---|---|
| 1 | CRM foundation | ✅ Implemented |
| 2 | Reviewed messaging | ✅ Implemented |
| 3 | AI reply suggestions | ✅ Implemented |
| 3.1–3.5 | Supervised lead management | ✅ Implemented |
| 3.6–3.8 | Property intelligence, scheduling and evaluation | ✅ Implemented |
| 4.1 | AI call simulation | ✅ Implemented |
| 4.2 | Twilio click-to-call | 🟡 Live validation pending |
| 4.3 | Browser AI voice conversations | 🟡 Live validation pending |
| 4.4 | AI phone calls and human transfer | 🟡 Live validation pending |
| 4.5 | Call summaries and recovery | 🟡 Live validation pending |
| 4.6 | Reconciliation and provider health | 🟡 Live validation pending |
| 4.7–4.9 | Voice validation and rollout | ⏸️ Pending |
| 5.1 | Automation engine | ✅ Implemented |
| 5.2 | Scheduled follow-ups and SLA escalation | ✅ Implemented |
| 5.3 | Controlled automatic messaging | ✅ Implemented (live delivery pending) |
| 5.4 | Multi-step lead nurturing | ✅ Implemented |
| 5.5–5.8 | Builder, scheduling, routing, monitoring | ⬜ Remaining |
| 6 | Performance and feedback | ⬜ Remaining |
| 7 | Advanced agentic intelligence | ⬜ Recommended |
| 8 | Production readiness | ⬜ Recommended |
| 9 | Deployment and commercial readiness | ⬜ Recommended |

**Important:** Implemented means the code and tested workflows exist. Production-ready requires additional integration, reliability and real-world testing.

The numerical acceptance thresholds below are proposed targets. They are not current measured results.

---

# Phase 4 — Complete AI calling

These phases can remain pending until provider credentials are configured.

## Phase 4.7 — Live provider integration and validation

### Features

- Configure real Twilio credentials.
- Configure Retell AI, ElevenLabs and OpenAI Realtime.
- Configure public HTTPS webhooks and WebSocket connections.
- Verify inbound and outbound audio.
- Validate provider connection stability.
- Record actual call duration, cost and latency.
- Add provider-specific diagnostics.

### Required tests

| Test | Expected result |
|---|---|
| Twilio authentication | Account successfully verified |
| Retell outbound call | Two-way conversation established |
| ElevenLabs outbound call | Two-way conversation established |
| OpenAI Realtime outbound call | Two-way conversation established |
| Invalid API credentials | Clear error without exposing credentials |
| Missing credentials | Provider disabled |
| Invalid destination | Call blocked |
| Missing consent | Call blocked |
| Do Not Contact lead | Call blocked |
| Duplicate call submission | Only one call placed |
| Interrupted connection | Correct failure status |
| Missing final webhook | Status recovered through reconciliation |
| Browser refresh during call | Active call remains accessible |
| Unauthorized agent | Access denied |
| Call termination | Audio and connection released |

### Completion criteria

- [ ] At least 10 successful consenting staff test calls per provider.
- [ ] All three providers independently verified.
- [ ] Zero unauthorized calls.
- [ ] Zero duplicate calls.
- [ ] 100% of completed test calls have a reconciled final status.
- [ ] All credentials remain server-side.
- [ ] Actual billing and duration verified.

---

## Phase 4.8 — Voice intelligence and conversation quality

### Features

- Natural English and Urdu conversations.
- Mixed Urdu-English conversations.
- Customer interruptions.
- Property-specific conversations.
- Customer qualification.
- Budget extraction.
- Viewing appointment requests.
- Objection handling.
- Human escalation.
- Customer preference extraction.
- Grounded property answers using approved inventory.

### Required conversation tests

| Customer statement | Expected AI behavior |
|---|---|
| “My budget is 2 crore.” | Extract PKR 20 million |
| “Mujhe DHA mein 10 marla ka ghar chahiye.” | Extract location, size and property type |
| “Call me tomorrow at 4.” | Propose the correct dated callback |
| “I am busy.” | Offer to reschedule |
| “Stop calling me.” | Record opt-out and end call |
| “I want to speak to a human.” | Transfer to assigned agent |
| “Is this property definitely available?” | Check verified inventory or defer |
| “Can you guarantee the price?” | Avoid unsupported promises |
| “I already purchased a house.” | Record the appropriate outcome |
| “You have the wrong number.” | Stop the conversation |
| Customer interrupts AI | Stop speaking and listen |
| Customer remains silent | Retry politely and terminate appropriately |

### Suggested quality targets

| Metric | Target |
|---|---:|
| Intent classification accuracy | ≥95% |
| Budget extraction accuracy | ≥95% |
| Location extraction accuracy | ≥95% |
| Summary factual accuracy | ≥95% |
| Opt-out recognition | 100% |
| Human transfer request recognition | 100% |
| Unsupported property claims | 0 |
| Median conversational response delay | ≤1.5 seconds |
| 95th percentile response delay | ≤3 seconds |

### Completion criteria

- [ ] At least 100 labeled conversation scenarios.
- [ ] English, Urdu and mixed-language scenarios covered.
- [ ] All critical safety scenarios pass.
- [ ] Human reviewers approve conversation quality.
- [ ] Provider comparison report completed.

---

## Phase 4.9 — Controlled AI calling rollout

### Features

- Daily calling budgets.
- Agent-specific calling limits.
- Approved calling hours.
- Maximum call duration.
- Retry policy.
- Provider outage handling.
- Emergency calling kill switch.
- Live call monitoring.
- Cost monitoring.
- Supervised customer pilot.

### Required tests

- [ ] Daily budget exhaustion prevents additional calls.
- [ ] Calls outside approved hours are blocked.
- [ ] Revoked consent cancels pending calls.
- [ ] Failed transfers generate recovery tasks.
- [ ] Provider outage never causes duplicate dialing.
- [ ] Emergency shutdown blocks new calls immediately.
- [ ] Existing calls can be terminated.
- [ ] Every attempted call is audited.
- [ ] Customer data retention settings are verified.
- [ ] Approved pilot staff sign off on results.

### Completion criteria

A controlled pilot completes without unauthorized contact, missed opt-outs, inaccurate financial or property claims, or unapproved bookings.

---

# Phase 5 — Autonomous CRM automation

**Recommended next area for active development.**

## Phase 5.3 — Controlled automatic messaging

### Features

- Automatic WhatsApp messages.
- Automatic SMS.
- Automatic email.
- Approved message templates.
- Template variables such as customer name, location and assigned agent.
- Channel-specific consent checks.
- Quiet hours.
- Daily sending limits.
- Per-lead contact limits.
- Duplicate-message prevention.
- Global emergency kill switch.
- Human approval mode and automatic mode.

### Example workflow

```text
New lead received
        ↓
Check lead ownership
        ↓
Check consent and DNC
        ↓
Check communication hours
        ↓
Check sending limits
        ↓
Generate approved message
        ↓
Send through existing provider
        ↓
Record delivery status
        ↓
Schedule next action
```

### Required tests

| Test | Expected result |
|---|---|
| Consented WhatsApp lead | Approved message submitted |
| Missing WhatsApp consent | Blocked |
| Email consent only | WhatsApp blocked |
| Do Not Contact enabled | All outreach blocked |
| Consent revoked while queued | Message cancelled |
| Duplicate event | One message |
| Two workers processing same message | One submission |
| Outside communication hours | Deferred |
| Daily limit reached | Deferred or blocked |
| Invalid template variable | No submission |
| Provider timeout | Reconcile before retry |
| Provider rejection | Failure recorded |
| Kill switch activated | No new submissions |
| Unauthorized rule modification | Access denied |

### Completion criteria

- [x] All automated messages use the existing Phase 2 sending infrastructure.
- [x] Zero unauthorized sends.
- [x] Zero duplicate sends during concurrency tests.
- [x] Every submission has an audit record.
- [x] Dry runs generate no external communication.
- [ ] Live delivery verified for each enabled channel before production activation.

---

## Phase 5.4 — Multi-step lead nurturing

### Features

Create automated sequences that adapt to customer behavior.

Example:

| Time | Action |
|---|---|
| Immediately | Welcome message |
| After 24 hours | Check for response |
| After 48 hours | Follow-up reminder |
| Day 3 | Recommend relevant properties |
| Day 5 | Propose a callback |
| Day 7 | Escalate to an agent |
| Day 14 | Move to long-term nurturing |

Additional controls:

- Pause and resume sequences.
- Stop on customer response.
- Stop on conversion.
- Stop on opt-out.
- Branch based on customer interest.
- Prevent overlapping campaigns.
- Respect customer contact preferences.

### Required tests

- [x] Sequence starts exactly once.
- [x] Steps execute in order.
- [x] Future steps remain pending until due.
- [x] Customer reply pauses inappropriate outreach.
- [x] Opt-out immediately stops the sequence.
- [x] Closed leads exit sequences.
- [x] Lead reassignment transfers responsibility.
- [x] Restarting the server preserves sequence progress.
- [x] Failed steps follow the configured retry policy.
- [x] Paused campaigns perform no actions.

### Completion criteria

A complete 14-day sequence can be tested with a simulated clock, including lifecycle changes, failures and restarts. (**Verified in `backend/test_phase5_4.py`.**)

---

## Phase 5.5 — AI-assisted workflow builder _(implemented — schema v14; `backend/workflows.py`)_

> **Status:** Implemented across `backend/db.py` (v14), `backend/workflows.py`, `backend/automation.py`, `backend/app.py`, `assets/js/api.js`, and `assets/js/pages/pipeline.js` (including full visual builder, version-history restore, and execution-history modals). All 9 required backend tests plus event-hook / disabled-branch safety pass (`backend/test_phase5_5.py` 10/10) alongside `tests/phase5-5-api.test.cjs` (1/1) and full regression suite (137/137 backend, 23/23 frontend). Live outbound delivery inside `send_message` actions still depends on real provider credentials.

### Features

A visual automation builder for administrators.

```text
WHEN
    Lead score exceeds 80

IF
    Customer is interested
    AND budget exceeds 20 million
    AND WhatsApp consent is granted

THEN
    Create high-priority task
    Recommend matching properties
    Prepare WhatsApp message
    Notify assigned agent
```

Include:

- Trigger selector.
- Condition groups.
- AND/OR conditions.
- Multiple actions.
- Delays.
- Branching.
- Workflow duplication.
- Version history.
- Preview affected leads.
- Visual execution history.
- AI-assisted rule creation from natural language.

### Required tests

- [x] Invalid rules cannot be activated.
- [x] Contradictory conditions are identified.
- [x] Circular workflows are prevented.
- [x] Dry-run results match actual execution.
- [x] Editing a workflow preserves unrelated settings.
- [x] Previous versions can be restored.
- [x] Unauthorized users cannot modify workflows.
- [x] AI-generated workflows require administrator confirmation.
- [x] Workflow execution limits prevent infinite loops.

### Completion criteria

An administrator can build, preview, activate, monitor and disable a workflow without writing code.

---

## Phase 5.6 — Autonomous appointment scheduling _(implemented — schema v15; `backend/scheduling.py`)_

> **Status:** Implemented across `backend/db.py` (v15), `backend/scheduling.py`, `backend/appointments.py`, `backend/messaging.py`, `backend/app.py`, `assets/js/api.js`, and `assets/js/pages/lead-detail.js`. All 11 required tests pass (`backend/test_phase5_6.py` 12/12 including inbound webhook, reminders, no-show recovery & v14→v15 migration) alongside `tests/phase5-6-api.test.cjs` (1/1). Live Google Calendar / Outlook sync requires a configured `CALENDAR_ADAPTER`.

Phase 3.7 already provides internal appointment management. This phase extends it to customer-driven scheduling.

### Features

- AI detects appointment requests.
- Checks agent availability.
- Checks property availability.
- Offers available time slots.
- Handles customer confirmation.
- Creates appointments.
- Sends reminders.
- Handles cancellations and rescheduling.
- Google Calendar or Outlook integration.
- No-show recovery.

### Required tests

- [x] Two customers cannot reserve the same slot.
- [x] Conflicting appointments are rejected.
- [x] Agent time blocks are respected.
- [x] Time-zone conversion is correct.
- [x] “Tomorrow at 4” resolves correctly.
- [x] Ambiguous dates require clarification.
- [x] Cancellation releases the slot.
- [x] Rescheduling updates all linked records.
- [x] Duplicate confirmation creates one appointment.
- [x] Calendar provider failure preserves CRM consistency.
- [x] No booking is made without the required confirmation.

### Completion criteria

Complete the customer request → availability → confirmation → appointment → reminder → outcome workflow successfully.

---

## Phase 5.7 — Automatic lead qualification and routing _(implemented — schema v16; `backend/routing.py`)_

> **Status:** Implemented across `backend/db.py` (v16), `backend/routing.py`, `backend/team_routes.py`, `backend/app.py`, `assets/js/api.js`, and `assets/js/pages/pipeline.js`. All 8 scenario tests plus RBAC and v15→v16 migration pass (`backend/test_phase5_7.py` 9/9) alongside `tests/phase5-7-api.test.cjs` (1/1).

### Features

- AI-based lead qualification.
- Automatic lead assignment.
- Workload balancing.
- Location-based routing.
- Language-based routing.
- Budget specialization.
- Agent availability.
- Senior-agent escalation.
- Reassignment when an agent becomes unavailable.

### Required tests

| Scenario | Expected result |
|---|---|
| High-value lead | Assigned according to premium routing policy |
| Urdu-speaking customer | Appropriate available agent |
| Agent at capacity | Alternative eligible agent |
| Agent deactivated | No new assignments |
| No suitable agent | Administrative review queue |
| Duplicate lead | Duplicate handling before assignment |
| Lead reassignment | Related tasks and appointments follow ownership rules |
| Existing active conversation | No conflicting reassignment |

### Completion criteria

- [x] No eligible leads silently remain unassigned.
- [x] No inactive agent receives new work.
- [x] Assignment decisions are explainable.
- [x] Workload limits are enforced.
- [x] Previous agents lose unauthorized access after reassignment.

---

## Phase 5.8 — Automation monitoring and recovery _(implemented — schema v17; `backend/monitoring.py`)_

> **Status:** Implemented across `backend/db.py` (v17), `backend/monitoring.py`, `backend/workflows.py`, `backend/scheduling.py`, `backend/app.py`, `assets/js/api.js`, and `assets/js/pages/pipeline.js`. All 10 required recovery/resilience scenarios plus RBAC and v16→v17 migration pass (`backend/test_phase5_8.py` 8/8) alongside `tests/phase5-8-api.test.cjs` (1/1).

### Features

- Central automation dashboard.
- Pending, running, completed and failed actions.
- Retry queue.
- Failed-action review.
- Execution traces.
- Provider monitoring.
- Daily AI spending.
- Stuck workflow detection.
- Automation alerts.
- Emergency pause controls.

### Required tests

- [x] Worker crash during execution.
- [x] Database temporarily unavailable.
- [x] Provider rate limiting.
- [x] Expired API credentials.
- [x] Duplicate webhook delivery.
- [x] Out-of-order webhook delivery.
- [x] Network interruption.
- [x] Server restart.
- [x] Partial workflow failure.
- [x] Manual retry after investigation.

### Completion criteria

Every automation must be traceable, recoverable and stoppable. Ambiguous external submissions must be reconciled before another attempt.

---

# Phase 6 — Performance, evaluation and feedback

Phase 6 is divided into the following deliverables.

## Phase 6.1 — AI performance analytics

### Features

- AI-generated reply acceptance rate.
- Agent editing rate.
- Task recommendation acceptance.
- AI calling success rate.
- Human transfer rate.
- Appointment conversion.
- Lead conversion.
- Cost per qualified lead.
- Cost per appointment.
- Provider comparison dashboard.

### Required tests

- [ ] Dashboard values match database calculations.
- [ ] Date filters are accurate.
- [ ] Agent filtering respects ownership.
- [ ] Failed calls remain separate from successful calls.
- [ ] Simulated activity is excluded from live results.
- [ ] Staff tests are excluded from customer conversion metrics.
- [ ] Zero-data scenarios display correctly.
- [ ] Exported figures match displayed figures.

---

## Phase 6.2 — Agent feedback and AI improvement

### Features

Allow agents to rate suggestions and record rejection reasons.

- Incorrect recommendation.
- Wrong customer intent.
- Incorrect property.
- Poor language.
- Incorrect budget.
- Inappropriate timing.
- Missing context.

Store approved corrections for future evaluation.

### Required tests

- [ ] Feedback links to the original AI output.
- [ ] Edited and original versions are preserved appropriately.
- [ ] Duplicate feedback is handled correctly.
- [ ] Unauthorized users cannot modify feedback.
- [ ] Feedback metrics calculate correctly.
- [ ] Unreviewed corrections cannot automatically change production behavior.

---

## Phase 6.3 — ML scoring validation and retraining

### Features

- Compare predicted conversion probability against actual outcomes.
- Detect model drift.
- Detect feature-distribution changes.
- Evaluate scoring calibration.
- Introduce controlled retraining.
- Compare candidate and production models.
- Support model rollback.

### Required tests

| Metric | Proposed acceptance target |
|---|---:|
| ROC-AUC | ≥0.80 |
| Precision for high-priority leads | ≥80% |
| Recall for genuinely converting leads | ≥75% |
| Expected calibration error | ≤0.05 |
| Training/test data leakage | 0 |
| Missing model handling | 100% graceful |
| Model rollback | Successful |

These targets should be validated against real, representative CRM data. Synthetic-data performance alone is insufficient for production sign-off.

---

## Phase 6.4 — AI regression testing

### Features

Build a permanent evaluation dataset covering:

- English.
- Urdu.
- Roman Urdu.
- Mixed-language requests.
- Property recommendations.
- Customer intent.
- Budget extraction.
- Appointment scheduling.
- Refusals.
- Opt-outs.
- Human escalation.
- Unsupported questions.

### Required tests

- [ ] At least 500 labeled scenarios.
- [ ] Intent accuracy ≥95%.
- [ ] Correct extraction of essential customer requirements ≥95%.
- [ ] Critical opt-out and contact restriction cases pass 100%.
- [ ] No fabricated inventory.
- [ ] No unauthorized actions.
- [ ] Every model or prompt update runs the regression suite.

---

## Phase 6.5 — Business impact evaluation

### Features

Compare the performance of:

- Manual CRM workflows.
- AI-assisted workflows.
- Automated workflows.

### Metrics

- Average first-response time.
- Follow-up completion rate.
- Lead qualification rate.
- Appointment attendance.
- Conversion rate.
- Agent time saved.
- Customer complaints.
- Communication costs.

### Completion criteria

The system produces a reproducible report showing whether AI improves business outcomes, including costs, failures and customer experience.

---

# Phase 7 — Advanced agentic intelligence

**Recommended extension for making EstateIQ genuinely agentic.**

## Phase 7.1 — Persistent customer memory

Extend the current customer memory with:

- Long-term preferences.
- Previously rejected properties.
- Preferred locations.
- Budget changes.
- Customer objections.
- Previous commitments.
- Contact preferences.
- Conversation history across channels.
- Confidence and source references.

**Tests:** Memory persists across sessions, corrections supersede outdated facts, contradictory facts require review, and one customer's information never appears in another customer's conversation.

## Phase 7.2 — Goal-based AI agent

Give the agent controlled business objectives:

- Qualify this lead.
- Find matching properties.
- Arrange a site visit.
- Recover an inactive lead.
- Follow up after an appointment.
- Collect missing requirements.

The agent should plan steps, execute approved tools, observe outcomes and adjust its next action.

**Tests:** The agent respects permissions, stops when goals are completed, avoids repeated actions, handles missing information and escalates uncertain decisions.

## Phase 7.3 — Unified omnichannel agent

Connect customer interactions across:

- WhatsApp.
- Email.
- SMS.
- AI phone calls.
- Website inquiries.
- Human agent conversations.

**Tests:** A reply on one channel updates the shared conversation state and suppresses conflicting follow-ups on other channels.

## Phase 7.4 — Property recommendation agent

- Continuous inventory monitoring.
- New matching-property alerts.
- Property comparison.
- Alternative recommendations.
- Explanation of why a property matches.
- Availability verification.

**Tests:** Every recommendation references a real property, respects customer requirements, excludes unavailable inventory and explains important mismatches.

## Phase 7.5 — Human supervision and autonomy controls

Introduce configurable autonomy levels.

| Level | AI permissions |
|---|---|
| 0 | AI disabled |
| 1 | Suggestions only |
| 2 | Create drafts and internal tasks |
| 3 | Execute explicitly approved workflows |
| 4 | Limited autonomous outreach within approved policies |

**Tests:** Each level permits only its authorized actions. Changes are audited, restrictions are enforced by the backend, and an emergency pause takes effect before subsequent actions.

---

# Phase 8 — Production readiness

## Phase 8.1 — Security and access control

- Production authentication.
- Administrator MFA.
- Session management.
- Role and ownership enforcement.
- API rate limits.
- Secret management.
- Audit logging.
- AI tool authorization.
- Customer data protection.

### Required tests

- [ ] Agents cannot access other agents' restricted leads.
- [ ] Deactivated users lose access.
- [ ] Expired sessions are rejected.
- [ ] API credentials never appear in frontend responses.
- [ ] Invalid provider callbacks are rejected.
- [ ] AI systems cannot bypass backend permissions.
- [ ] Sensitive information is excluded from operational logs.
- [ ] No unresolved critical or high-severity security findings.

## Phase 8.2 — Database scalability and reliability

Evaluate migration from SQLite to PostgreSQL for concurrent production workloads.

### Required tests

- [ ] Existing records migrate successfully.
- [ ] Relationships remain intact.
- [ ] Migration rollback succeeds.
- [ ] Concurrent submissions preserve data consistency.
- [ ] Duplicate payment prevention remains effective.
- [ ] Database backups restore successfully.
- [ ] Automation workers cannot process the same action twice.

## Phase 8.3 — Load and performance testing

Suggested initial production targets:

| Test | Target |
|---|---:|
| Concurrent users | 100 |
| Leads | 100,000 |
| Communication records | 1,000,000 |
| Dashboard loading | ≤2 seconds |
| Lead search | ≤500 ms |
| Standard API response, p95 | ≤500 ms |
| Concurrent AI calls | 10 |
| Sustained application errors | <0.5% |
| Duplicate external submissions | 0 |

These are proposed capacity targets and should be adjusted to the expected deployment size.

## Phase 8.4 — Backup and disaster recovery

### Required tests

- [ ] Automatic daily backups.
- [ ] Encrypted backup storage.
- [ ] Restore into an empty environment.
- [ ] Recovery after interrupted migration.
- [ ] Recovery after server failure.
- [ ] Provider outage recovery.
- [ ] Verified restoration of customer history, payments and permissions.

Suggested targets:

- **Recovery time objective:** 60 minutes.
- **Recovery point objective:** 15 minutes, with corresponding incremental backup or replication support.

## Phase 8.5 — Complete UI/UX and accessibility testing

### Required browser coverage

| Browser | Desktop | Mobile |
|---|---|---|
| Chrome | Required | Required |
| Edge | Required | Optional |
| Firefox | Required | Optional |
| Safari | Required | Required |

### Required screen sizes

- 360px.
- 390px.
- 768px.
- 1024px.
- 1366px.
- 1920px.

### Required tests

- [ ] No horizontal page overflow.
- [ ] Tables remain usable on mobile.
- [ ] Forms validate correctly.
- [ ] Keyboard navigation works.
- [ ] Loading states are visible.
- [ ] Empty states are informative.
- [ ] Error recovery works.
- [ ] Dialogs remain usable on small screens.
- [ ] No uncaught browser errors.
- [ ] Accessibility review against WCAG 2.2 AA.

---

# Phase 9 — Deployment and commercial readiness

## Phase 9.1 — Production deployment

- Production application server.
- HTTPS and domain configuration.
- Environment management.
- Managed database.
- Background workers.
- Monitoring and alerts.
- Automated deployment pipeline.
- Rollback capability.

**Tests:** Fresh deployment, restart, deployment rollback, production health checks and worker recovery all succeed.

## Phase 9.2 — Organization management

If EstateIQ will be sold to multiple real estate agencies:

- Organization accounts.
- Company branding.
- Organization-specific users.
- Separate inventories.
- Independent provider configurations.
- Organization-level permissions and usage limits.

**Tests:** Complete isolation between organizations, including leads, payments, searches, files, analytics and AI conversation context.

## Phase 9.3 — Subscription and usage management

- Subscription plans.
- AI usage tracking.
- Voice minutes.
- Messaging usage.
- Billing limits.
- Feature entitlements.
- Trial management.

**Tests:** Usage matches provider records, duplicate billing is prevented, plan restrictions are enforced and cancellation behavior is correct.

## Phase 9.4 — User acceptance testing

Real estate agents and administrators should independently complete these workflows.

- Create and qualify a lead.
- Assign an agent.
- Review AI recommendations.
- Send a communication.
- Schedule a follow-up.
- Recommend properties.
- Place a call.
- Transfer a call.
- Schedule a viewing.
- Close a deal.
- Record payments.
- Review analytics.
- Configure automation.

**Completion criteria:** All critical workflows pass, no blocking defects remain and pilot users approve the system.

---

# Mandatory testing before any phase is marked complete

Regardless of the feature, every phase should satisfy the following definition of done.

| Test category | Required result |
|---|---|
| Backend unit tests | 100% passing |
| Frontend automated tests | 100% passing |
| Integration tests | 100% passing |
| Existing regression tests | 100% passing |
| Database migration tests | 100% passing |
| Critical browser workflows | 100% passing |
| Admin permissions | Pass |
| Agent permissions | Pass |
| Invalid-input handling | Pass |
| Duplicate-action prevention | Pass |
| Failure and recovery scenarios | Pass |
| Server restart and persistence | Pass |
| Mobile responsiveness | Pass |
| Critical security findings | 0 |
| Critical functional defects | 0 |
| Unauthorized external actions | 0 |
| Documentation | Updated |
| Live provider tests | Required where applicable |

## Automated test commands

The existing project supports the following checks from the repository root.

### Complete backend regression suite

```powershell
.venv\Scripts\python.exe -m unittest discover -s backend -t .
```

### Frontend tests

```powershell
npm test
```

### Database migration tests

```powershell
.venv\Scripts\python.exe -m unittest backend.test_migration
```

### AI evaluation

```powershell
.venv\Scripts\python.exe -m backend.evaluation
```

### Calling tests

```powershell
.venv\Scripts\python.exe -m unittest backend.test_phase4 backend.test_voice
```

### Automation tests

```powershell
.venv\Scripts\python.exe -m unittest backend.test_phase5
```

The previous Phase 5.2 run passed **25 targeted backend tests and 17 frontend tests**. That was a selected regression run. A complete application-wide regression run still needs to be performed for release certification.

---

# Recommended development order

With voice providers configured later, the recommended sequence is:

| Priority | Phase | Deliverable |
|---:|---|---|
| 1 | **5.3** | Controlled automatic messaging |
| 2 | **5.4** | Multi-step lead nurturing |
| 3 | **5.5** | Visual workflow builder |
| 4 | **5.6** | Autonomous appointment scheduling |
| 5 | **5.7** | Lead qualification and routing |
| 6 | **5.8** | Automation monitoring and recovery |
| 7 | **6.1–6.5** | Analytics, evaluation and feedback |
| 8 | **4.7–4.9** | Live voice validation when credentials are available |
| 9 | **7.1–7.5** | Advanced agentic intelligence |
| 10 | **8.1–8.5** | Production readiness |
| 11 | **9.1–9.4** | Deployment and commercialization |

Phases 5.3 onward can be developed using isolated provider fixtures. Keep live automatic outreach disabled until the relevant provider, consent and safety checks pass.

Complete Phase 5 before adding more AI features. EstateIQ already has substantial AI functionality. The greatest remaining improvement is making those capabilities work together reliably, automatically and under measurable human supervision.

---

# Implemented phases reference (Phases 1–5.2)

> Academic summary of Phases 1–5: `docs/FYP_DOCUMENTATION.md` → Chapter 5.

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

## Phase 3 — AI reply suggestions (implemented)

In a lead profile, open **Communications** and select **Suggest reply** beside an inbound SMS, WhatsApp message or email. Review and edit the text, then select **Save draft**. Sending requires a separate confirmation and the Phase 2 consent checks.

Set `OPENAI_API_KEY` in the Flask environment and restart Flask to enable OpenAI Responses API suggestions. The default model is `gpt-4.1-mini`. Set `ESTATEIQ_REPLY_MODEL` to select another compatible model. With no key, the composer labels the result **Template suggestion** and uses local rules for visits, pricing and availability. Provider errors leave the original message intact and allow manual drafting.

The model receives the property type, preferred location, purpose and up to eight messages from the same channel ending with the selected inbound message. The request excludes contact fields, internal notes and unsent drafts. Message text can contain details customers supplied. Requests use `store: false`.

The endpoint records an `ai_reply_suggested` activity for each successful suggestion. Only the agent's explicit save creates a draft. The implementation uses the existing schema and records the source on the activity. See [API_CONTRACT.md](API_CONTRACT.md) and `backend/test_phase3.py` for endpoint behavior.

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

## Phase 4 — AI Calling (implemented through 4.6)

**4.1 implemented** — Open a lead and choose AI calls or Communications → Simulate AI call. A valid number, granted Call consent, an open lead and a callback permission reference are required. The agent chooses a purpose and language, confirms the recipient and plays the customer. The scripted simulation supports English, Urdu and Roman Urdu. A saved review can create an internal task due in 24 hours.

The simulation uses a text dialogue and keyword rules. It records outcomes, elapsed time and transcript history. Simulated opt-outs end the exercise and block task creation for that session. Actual consent changes are handled through Contact & consent. A simulation leaves contact clocks untouched.

**4.2 implemented** — Communications → Call lead rings the assigned agent first. The agent reviews both numbers and presses 1 on their phone to connect. Signed callbacks update call progress, outcome and duration. The server checks current lead ownership, phone numbers, Call consent, lead status and Do Not Contact before dialing the lead. See [Twilio setup](CALLING_PILOT.md#twilio-voice-setup).

**4.3 implemented** — Browser voice rehearsal with Retell AI, ElevenLabs and OpenAI Realtime. Agents can mute, end, edit the transcript and save an internal note. Chrome workflow tested with provider doubles.

**4.4 implemented** — Manual Twilio AI viewing callbacks with provider selection, keypad consent, assigned-agent transfer, opt-out and call history. Browser and carrier tests use doubles. Off by default.

**4.5 implemented** — Dashboard call reviews, structured voice-agent recaps, recovery for missed calls and failed transfers, editable task proposals and summary-only approval. No automatic redial. Chrome tested with simulated providers.

**4.6 implemented** — Automatic Twilio status reconciliation, provider API checks and staff test controls with audio verdicts. Live staff calls deferred until provider configuration.

Live staff testing and rollout (Phases 4.7–4.9) remain pending. See the [calling pilot](CALLING_PILOT.md).

## Phase 5 — Automation rule execution (implemented through 5.2)

**5.1 implemented — Internal actions and previews.** Admins can dry-run saved rules against current lead data, toggle a rule and see its latest result in Pipeline settings → Automation rules. A preview simulates the trigger against current records, including when execution is off. It never enqueues work.

Set `ESTATEIQ_AUTOMATION_ENABLED=1` and restart the API to allow active supported rules to run on future events. Review existing active rules before enabling. Unset the flag and restart to disable execution. Supported events are `lead_created`, `stage_changed` on lead edits and `opt_out` on refusal or opt-out. Conditions include `stage` and `minScore`. Supported actions are assigned tasks, unsent drafts, internal notifications and confirming the contact block on opt-out. Evaluations are audited. Closed or contact-blocked leads cannot receive rule-created tasks or drafts.

**5.2 implemented — Scheduled follow-ups and SLA escalation.** Under Pipeline settings → Automation rules, edit the no-response rule or add an SLA escalation rule. Preview with Dry run before switching it on. Unlike events in 5.1, timers include existing eligible leads. Run due checks evaluates all enabled timer rules immediately.

- No response requires an outbound contact in the current stage, no recorded later reply and no pending follow-up. The default wait is 48 hours. Choose a Call, WhatsApp or Email follow-up and its deadline relative to scheduling (default 24 hours). A follow-up is an internal reminder assigned to the current owner. A later reply does not delete an existing reminder.
- SLA rules use the first active policy. The first-response clock restarts on stage entry. Open tasks and pending follow-ups use the overdue grace period. The owner is notified and active administrators receive escalations when enabled. Existing on-demand reminders continue independently.
- Closed and contact-blocked leads are excluded. Runs are deduplicated per rule and contact, stage entry or overdue item. No messages are dispatched.
- Set `ESTATEIQ_AUTOMATION_ENABLED=1` and restart the API. The standard `python -m backend.app` process checks timers every minute. For WSGI deployments run `python -m flask --app backend.app:create_app automation-worker` against the same database with the same settings.

Phases 5.3–5.8 remain planned above.

## Cross-phase engineering rules

1. **Migration discipline:** additive columns only; first `iso_datetime()` inside the transaction; `backend/test_migration.py` (empty-DB rollback, populated-DB fail+retry no-op, concurrency) stays green for every schema change.
2. **Live-only frontend (done):** the browser mock database and all mock fallbacks were removed; every `EQ.api` method calls the Flask API, so new API methods need only the live path.
3. **Tests both sides:** each phase adds `backend/test_phaseN.py` and a frontend suite; current baseline **79 backend + 15 frontend**.
4. **Docs with the phase:** `API_CONTRACT.md`, `DATABASE_DOCUMENTATION.md`, `FUNCTION_REFERENCE.md`, and this roadmap are updated in the same change-set.
5. **Roles unchanged:** Admin + Agent only. Provider/LLM/voice keys are env-only; adapters must degrade gracefully when keys are absent; no new infrastructure beyond a worker loop if the send queue needs it.
