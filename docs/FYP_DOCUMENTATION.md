# AI-Powered Lead Automation and Management System (EstateIQ)

**FINAL YEAR PROJECT DOCUMENTATION · PHASE 1 (CRM FOUNDATION) — IMPLEMENTATION-ALIGNED · WITH PHASES 2–5 ROADMAP**

**Developed By:**
- Member 01 — `UOC-CS-F2023-001` *(replace with actual name & roll no)*
- Member 02 — `UOC-IT-F2023-002` *(replace with actual name & roll no)*
- Member 03 — `UOC-CS-F2023-003` *(replace with actual name & roll no)*

**Supervised By:** Supervisor Name *(replace with actual supervisor name)*  
**Department:** Department of Computer Science & Information Technology  
**Faculty:** Faculty of Computing & Information Technology  
**University:** The University of Chakwal  
**Program:** Bachelor of Science in Computer Science / Information Technology (2023–2027)  
**Collaboration Partner:** Aamer Habib Group  

> **Accuracy & Demo Disclaimer:** All seeded leads, contacts, activities, properties, deals, and payments in the current EstateIQ build are **synthetic demonstration data**. Lead-conversion scoring uses a **Logistic Regression (L2)** model (`ml-ensemble-v1.0`) trained on 5,000 synthetic rows (`ml/data/leads_synthetic.csv`). Held-out metrics reported in this document evaluate performance on that synthetic split only and must **not** be presented as real-world market accuracy.

---

## Table of Contents

- Chapter 1: Introduction of the Project
  - 1.1 Introduction
  - 1.2 Scope
  - 1.3 Purpose
  - 1.4 Objectives
  - 1.5 Tools and Technologies
- Chapter 2: Literature Review & Existing Systems
  - 2.1 Literature Review
  - 2.2 Problem Statement
  - 2.3 Implemented Solution & Core Workflow
  - 2.4 Comparative Analysis between Existing and Implemented Solution
  - 2.5 Machine Learning Techniques, Training & Evaluation
  - 2.6 Research Gap and Project Contribution
- Chapter 3: Software Requirements Specification
  - 3.1 Functional Requirements
  - 3.2 Non-Functional Requirements
  - 3.3 Use Case Diagram
  - 3.4 Methodology, Software Lifecycle & Testing
- Chapter 4: Design and Architecture
  - 4.1 Entity Relationship Diagram (ERD)
  - 4.2 Sequence Diagrams
  - 4.3 Architecture Design Diagram
  - 4.4 Class Diagram
  - 4.5 System Modules & Code Structure
  - 4.6 Database Design (26 Implemented SQLite Tables)
  - 4.7 Interface Design & Screenshots
- Chapter 5: Project Roadmap — Planned Phases 2–5
  - 5.1 Phase 2: Real WhatsApp/SMS/Email Sending
  - 5.2 Phase 3: AI-Powered Reply Drafts
  - 5.3 Phase 4: AI Calling
  - 5.4 Phase 5: Automation Rule Execution (Auto-Send)
  - 5.5 Cross-Phase Engineering Rules
- References

---

## Chapter 1: Introduction of the Project

### 1.1 Introduction

The real-estate industry receives customer inquiries from multiple channels, including property portals, websites, social media, telephone calls, referrals, and walk-in visits. Managing these inquiries manually with spreadsheets and ad-hoc messages makes it difficult for agents to identify serious buyers, match requirements accurately, maintain timely follow-ups, and track installment collections.

**EstateIQ (AI-Powered Lead Automation and Management System)** is a full-stack web-based CRM and analytics prototype designed to automate and streamline the real-estate sales workflow. It connects **public customer inquiry intake**, **centralized lead management**, **machine-learning conversion scoring (`Hot / Warm / Cold`)**, **transparent property matching (`matchScore 0–100`)**, **follow-up scheduling and structured outcomes**, **deal/booking synchronization**, **installment and idempotent payment tracking**, **in-app notifications**, and **analytics reporting** through a single role-scoped dashboard. Phase 1 (CRM foundation) additionally delivers an **admin-configurable sales pipeline**, a **unified communications timeline with manual logging and message drafts**, **contact preferences with per-channel consent and hard do-not-contact (DNC) enforcement**, **general task management**, **tags and campaign attribution**, **stored automation rules with a run-audit table**, and **SLA policies driving first-response and escalation notifications**.

The project is being developed in collaboration with **Aamer Habib Group** as an academic Final Year Project.

### 1.2 Scope

The implemented scope covers the end-to-end real-estate lead-handling lifecycle from initial inquiry to deal closure and payment collection:

1. **Authentication, Registration & Team Management**
   - Salted `PBKDF2-HMAC-SHA256` password hashing and opaque bearer-token sessions (`SHA-256` hashes stored in SQLite).
   - Remember-me session expiry (up to 7 days) and tab-only sessions (up to 12 hours).
   - Public registration creates restricted `agent` accounts only; admins cannot be self-registered.
   - Admin team management: create/edit/deactivate users, assign `admin`/`agent` roles, admin password resets, last-active-admin protection, and automatic session revocation on deactivation.
2. **Public Customer Inquiry Intake (`public-inquiry.html`)**
   - Separate from agent registration; captures customer contact, location, property type, budget, requirements, and consent with honeypot spam protection (`websiteUrl`/`companyWebsite`) and per-client rate limiting (`POST /api/inquiries`).
   - Automatically assigns the first active sales agent (falling back to an active admin), sets `source = Website`, `status` to the first active pipeline stage (seeded `New`), and `outcome = Pending Response` without creating a customer account.
3. **Lead Management & Customer Requirements**
   - Full CRUD, search, server-side pagination, multi-filter querying, sorting (newest, score, budget), and ownership transfers (atomically reassigning linked follow-ups, tasks, deals, and installment plans while preserving activity/communication authorship as audit history).
   - Captures budget range, location, property type (`Flat`, `Apartment`, `House`, `Villa`, `Plot`, `Commercial`), purpose (`Buy`, `Invest`, `Rent`), timeline, required size/unit, required bedrooms, financing readiness, preferred contact time, and structured outcome.
   - CSV export capped at 5,000 rows with spreadsheet-formula injection protection.
4. **AI-Based Lead Qualification (`backend/scoring.py`)**
   - Live scoring preview (`POST /api/ml/predict`) and automatic persistence scoring on lead creation, updates, and follow-up completion.
   - Uses the bundled **Logistic Regression (L2)** artifact (`ml-ensemble-v1.0`) to output probability (`0.0–1.0`), integer score (`0–100`), and temperature band (`Hot ≥ 70`, `Warm ≥ 40`, `Cold < 40`).
   - **Fail-closed design:** missing or broken model artifacts return HTTP `503` (`code: "model_unavailable"`); there is no hand-written rules fallback.
5. **Property Inventory & Transparent Matching (`backend/matching.py`, `backend/property_routes.py`)**
   - Admin-managed property inventory with `Available`, `Reserved`, and `Sold` statuses.
   - Ranks **available** properties using a transparent `matchScore` (`0–100`): location (`30`) + budget (`30`) + property type (`20`) + optional size/bedrooms (`20`, renormalized when omitted).
   - Explicitly separates `matchScore` (property suitability) from AI conversion `score` (buying propensity). Saves snapshots in `property_matches`.
6. **Follow-Up Management**
   - Schedule calls, WhatsApp, email, meetings, and site visits; view **Today**, **Overdue**, **Upcoming**, **Completed**, and **All** buckets.
   - Completing a follow-up records `customerResponse` (`Interested`, `Not Interested`, `Pending Response`, `Requested Alternatives`, `Requested Callback`, `Site Visit Scheduled`, `No Match`, `Property Unavailable`, `Information Only`), updates lead disposition, refreshes recency/follow-up counts, and refreshes the AI conversion score.
7. **Deal / Booking Management**
   - One active Booking per lead linked to an available property with `agreedPrice`, `bookingAmount`, and notes (`Negotiation`, `Booking`, `Closed Won`, `Closed Lost`).
   - Transactional synchronization: creating a Booking advances the lead to the pipeline stage mapped from the Deal stage (exact active stage name; otherwise the active won/lost-marked stage for `Closed Won`/`Closed Lost`; if nothing matches, the lead's stage is left untouched) and sets property to `Reserved`; `Closed Won` marks property `Sold`; `Closed Lost` releases property when no other active deal remains.
8. **Installment Plans & Idempotent Payment Tracking**
   - Eligible stages: `Qualified`, `Site Visit`, `Negotiation`, `Booking`, or `Closed Won` (fixed API stage names; renaming these stages in the pipeline does not extend eligibility); one plan per lead.
   - Generates monthly or quarterly schedules (with installment `0` for down payments) in a single transaction, optionally linked to `propertyId` and `dealId`.
   - Partial and full payments with balance validation, unique server-side receipt numbers, and mandatory **`Idempotency-Key`** header (`201` created, `200` replay with `Idempotent-Replay: true`, `409` conflict on mismatched payload).
   - Database trigger blocks deleting any lead with an installment plan.
9. **In-App Notifications & Activity Audit Trail**
   - Synchronizes due/overdue follow-ups, due/overdue payments, new inquiries, deal updates, and payments with unread counts and read-all controls.
10. **Analytics, Reports & Centralized Dashboard**
    - Role-scoped admin and agent dashboards with KPIs, priority leads, matching summaries (`GET /api/matching-summary`), pipeline funnel, source conversion, temperature distribution, model metrics (`GET /api/ml/metrics`), feature importance, and CSV exports.
11. **Admin-Configurable Sales Pipeline (Phase 1)**
    - Eight seeded stages (`New → Contacted → Qualified → Site Visit → Negotiation → Booking → Closed Won / Closed Lost`) stored in `pipeline_stages`; admins create, rename, reorder, deactivate, and delete stages from `pages/pipeline.html`.
    - Renaming a stage atomically migrates every lead in it; stages holding leads cannot be deactivated or deleted, and the pipeline's last ACTIVE stage can never be deactivated or deleted (`409`); active stage names are the only valid `leads.status` values everywhere (row dropdowns, detail page, forms) via the `GET /bootstrap` → `crm.stageNames` config path.
12. **Unified Communications Timeline & Consent (Phase 1)**
    - Manual logging of `Call / WhatsApp / SMS / Email / Meeting / Note` records plus **message drafts** on each lead (`GET/POST /api/leads/{id}/communications`, `PATCH/DELETE /api/communications/{id}`), merged into one lead timeline with activity events.
    - Per-channel consent history (`GET/POST /api/leads/{id}/consents`): `Granted / Denied / OptedOut / Unknown`. `OptedOut`/`Denied` sets the lead's `doNotContact` flag; a fresh `Granted` clears it.
    - **Hard guards:** new outbound `Call`/`WhatsApp`/`SMS`/`Email` records (including drafts) are rejected with `403` while DNC is set; marking such a record `Sent`/`Delivered`/`Read` requires the latest per-channel consent to be `Granted`. Inbound, `Internal`, and non-contact `Meeting`/`Note` records remain available so history stays complete.
    - Contact clocks (`lastOutboundAt`, `lastInboundAt`, `lastContactAt`) are recomputed from history by `sync_lead_contact_clocks` on every communication create, edit, or delete (qualifying outbound = `Logged/Sent/Delivered/Read` communications plus completed follow-ups, so a quick-log/completed-follow-up stamp survives later recomputes; `Draft`/`Failed` never advance the clock), while follow-up completion and quick-log stamp `last_contact_at`/`last_outbound_at` directly; the clocks feed the SLA engine; **no message is ever sent by the system in Phase 1** — statuses are operator-entered markers.
13. **General Task Management (Phase 1)**
    - Separate from follow-ups: priority (`Low/Normal/High/Urgent`), type (`Call/WhatsApp/SMS/Email/Meeting/Site Visit/Document/Escalation/General`), due dates, completion, owner-scoped visibility (`pages/tasks.html`, sidebar badge, `taskCounts` in bootstrap).
    - Overdue tasks raise `task` notifications and admin `task_escal_*` escalations per the active SLA policy; reassigning a lead transfers all of its tasks (open and completed) atomically.
14. **Tags & Campaign Attribution (Phase 1)**
    - Shared tags with attach/detach on leads and a `tagId` lead filter; admin-managed campaigns with `leadCount`, lead `campaignId` attribution, and a `campaignId` filter for campaign performance views (`pages/campaigns.html`).
15. **Automation Rules (Stored) & SLA Policies (Phase 1)**
    - `automation_rules` seeded with four inactive starter rules and always reported `executionEnabled: false`; `automation_runs` audit table exists and stays empty until Phases 2–5 execute rules — configuration is end-to-end (create/edit/enable) but **nothing executes automatically**.
    - A seeded active `Default SLA` policy (24 h first response / 24 h task overdue, admin escalation on) drives deterministic, de-duplicated breach notifications synchronized on every `GET /bootstrap` and `GET /notifications`. The API does not enforce a single active row: consumers read the oldest active policy (`ORDER BY created_at LIMIT 1`).

**Explicit Scope Exclusions:** Direct online payment gateway processing and external property portal scraping/sync are **not** included in this academic release. Real outbound WhatsApp/SMS/email delivery, AI-generated replies, AI calling, and automatic execution of automation rules are **deliberately deferred to Phases 2–5** (Chapter 5) so that consent, opt-out, and audit rails are proven first.

### 1.3 Purpose

The purpose of EstateIQ is to reduce manual effort in real-estate lead handling by centralizing inquiry intake, automating lead prioritization with a reproducible ML pipeline, providing explainable property recommendations, enforcing disciplined follow-up and booking transitions, and preserving accurate installment/payment ledgers.

### 1.4 Objectives

- Build a responsive, centralized web-based real-estate CRM with role-based access (`admin` and `agent`).
- Capture customer inquiries via both internal agent forms and a public inquiry page.
- Score and classify leads into `Hot`, `Warm`, and `Cold` using a trained, evaluated ML model (`Logistic Regression (L2)`).
- Match customer requirements transparently against available property inventory without conflating suitability with conversion propensity.
- Synchronize follow-ups, bookings, property availability, notifications, and installment ledgers transactionally.
- Guarantee payment integrity using idempotency keys, unique receipt numbers, balance checks, and deletion-protection triggers.
- Deliver honest analytics and reporting backed by real held-out evaluation metrics on clearly labeled synthetic data.
- Provide an **admin-configurable pipeline** whose stage names drive every screen consistently, without hard-coded statuses.
- Capture the **full engagement history** of each lead in one role-scoped view: manual communications and drafts merged with activity events in a unified timeline, plus a per-lead task list.
- Enforce **consent and hard opt-out (DNC)** before any future outbound messaging, with per-channel audit history.
- Store **automation rules and SLA policies as data** so later-phase execution and thresholds can be tuned without code changes, with every future execution recorded in an audit table.

### 1.5 Tools and Technologies

#### Frontend & Local Proxy

| Technology | Version / Source | Purpose |
|---|---|---|
| HTML5 & Vanilla JavaScript (classic scripts / IIFE modules) | Native (`pages/*.html`, `assets/js/*.js`) | Interactive multi-page CRM UI and live-only API adapter (backend-backed) |
| Bootstrap 5 | Bundled (`assets/vendor/bootstrap/`) | Responsive layout grid, forms, modals, tables, and navigation |
| Custom CSS | `assets/css/app.css` | Theme variables, visual hierarchy, cards, and mobile polish |
| Chart.js | Bundled (`assets/vendor/chartjs/chart.umd.js`) | Analytics charts (trends, funnel, temperature, feature importance) |
| Node.js (`>=18`) | `tools/dev-server.mjs` | Allowlisted static file server and same-origin `/api/*` gzip proxy |

#### Backend & Machine Learning

| Technology | Version (`backend/requirements.txt`) | Purpose |
|---|---|---|
| Python | `3.10+` | Core backend, ML training, and tooling language |
| Flask | `>=3.0,<4.0` | REST API routing, validation, auth, and SQLite access |
| SQLite | Built-in (`backend/instance/estateiq.sqlite3`) | Relational database (26 tables, WAL mode, FK enforcement, versioned atomic migrations) |
| scikit-learn | `>=1.5,<2.0` | Preprocessing pipeline, 5-fold CV, LogReg / GB / RF models |
| pandas | `>=2.2,<4.0` | Synthetic dataset loading and tabular feature transformation |
| NumPy | `>=1.26,<3.0` | Numeric sanitization, clipping, and array operations |
| joblib | `>=1.4,<2.0` | Exporting and loading `lead_scoring_model.joblib` |
| tzdata | `>=2024.1` | Windows timezone database support (`zoneinfo`) |

#### Development & Testing Tools

| Tool | Purpose |
|---|---|
| Visual Studio Code | Code editing and debugging |
| `node --test` | Frontend UI, CSV import/export, auth UI, pagination, and proxy tests |
| Python `unittest` | Backend API, authorization, migration, idempotency, and regression tests |
| Postman / `curl` | Manual REST API verification |

#### System Requirements

| Component | Minimum Requirement | Development Machine |
|---|---|---|
| Processor | Intel Core i5, minimum 2.4 GHz | Intel Core i5-7200U @ 2.50 GHz |
| RAM | 8 GB | 12 GB |
| Storage | 20 GB available space | 512 GB SSD + 512 GB HDD |
| Display | 1366 × 768 resolution | 1920 × 1080 |
| Input Devices | Keyboard and Mouse | Standard input devices |
| Operating System | Windows 10/11 (64-bit) | Windows 10/11 (64-bit) |

---

## Chapter 2: Literature Review & Existing Systems

### 2.1 Literature Review

Customer Relationship Management (CRM) platforms organize customer contacts, interactions, and sales pipelines. In real estate, buying cycles involve multiple follow-ups, site visits, requirement adjustments, property availability constraints, and multi-installment payment plans.

- **HubSpot CRM [2]:** Provides contact management, sales pipelines, and call/email activity logging suited for general sales teams.
- **Salesforce Sales Cloud [3]:** Offers enterprise lead tracking, automation, and reporting with broad customization options.
- **Zoho CRM [4]:** Delivers general lead management, pipeline tracking, and follow-up scheduling.
- **Predictive Lead Scoring Research [1]:** González-Flores et al. (2025) trained ML lead-scoring models on B2B CRM data across fifteen classifiers and demonstrated that supervised models can rank conversion likelihood using historical features. Because that study covers B2B software rather than real estate, its numeric findings are cited only as methodological motivation, not as EstateIQ performance benchmarks.

### 2.2 Problem Statement

Traditional real-estate agencies frequently manage inquiries across scattered spreadsheets, phone logs, and chat threads. Not all leads have equal buying intent, and agents spend substantial time manually filtering inquiries, searching available properties, tracking follow-ups, and reconciling installments. Commercial CRMs provide general pipelines but require heavy customization to connect real-estate requirement matching, Hot/Warm/Cold conversion scoring, booking-to-property availability sync, and installment idempotency inside one lightweight application.

### 2.3 Implemented Solution & Core Workflow

EstateIQ connects every stage of the real-estate sales workflow in a single application:

1. **Lead Intake:** Public inquiry (`POST /api/inquiries`) or agent entry (`POST /api/leads`).
2. **ML Conversion Scoring:** `backend/scoring.py` loads `ml/artifacts/lead_scoring_model.joblib` and assigns `probability`, `score` (`0–100`), and `temperature` (`Hot / Warm / Cold`).
3. **Property Matching:** `backend/matching.py` ranks only `Available` properties by `matchScore` (`0–100`) and saves snapshots to `property_matches`.
4. **Follow-Up & Site Visit:** Agents schedule and complete follow-ups with structured `customerResponse`, refreshing recency and AI score.
5. **Deal / Booking:** Creating a Booking maps the Deal stage onto the lead pipeline (exact active name, won/lost fallback, else skip the lead write) and sets property to `Reserved`; `Closed Won` marks property `Sold`; `Closed Lost` releases property.
6. **Installment & Payment Tracking:** Eligible leads receive one transactional plan (`Monthly` / `Quarterly`) with idempotent payment recording and unique receipt numbers.
7. **Dashboard, Notifications & Reports:** Role-scoped KPIs, in-app reminders, model metrics, and formula-safe CSV exports.
8. **CRM Engagement (Phase 1):** Agents log every touch (call/WhatsApp/SMS/email/meeting/note) and drafts on the lead's unified timeline, record per-channel consent (opt-out flips the DNC flag that hard-blocks outbound records), manage general tasks against SLA escalation rules, and segment with tags/campaigns — while admins reshape the pipeline stages, SLA thresholds, and stored (not yet executed) automation rules.

> **Interactive Diagram:** Open [docs/workflows/lead-to-deal.html](workflows/lead-to-deal.html) in a browser to explore the validated interactive end-to-end workflow with light/dark mode and export options.

![EstateIQ Implemented Lead-to-Deal Workflow](workflows/lead-to-deal.visual-check.1440x900.light.png)

```mermaid
flowchart LR
    A[Public Inquiry / Agent Entry] --> B[POST /api/inquiries or /api/leads]
    B --> C[ML Score: ml-ensemble-v1.0]
    C -->|Hot / Warm / Cold| D[Property Match: Available Only]
    C -->|Artifact missing| E[HTTP 503 Fail-Closed]
    D -->|Exact / Alternatives| F[Follow-up & Site Visit]
    D -->|No Fit| G[No Match / Hold]
    F -->|Refresh score| C
    F --> H[Deal / Booking: Reserved]
    H -->|Won| I[Closed Won: Property Sold]
    H -->|Lost| J[Closed Lost: Release Property]
    I --> K[Installment Plan & Payments]
    F --> L[Phase 1: Log Communication + Record Consent]
    L -->|OptedOut / Denied| M[DNC Flag: Outbound Blocked 403]
    L -->|Granted| N[Outbound Allowed after Consent]
    L --> O[General Tasks + SLA Escalation]
    O --> P[Tags / Campaign Segments]
    Q[Admin: Pipeline Stages, SLA Policy, Stored Rules] -.configures.-> F
```

*Figure 2.1: Implemented EstateIQ Lead-to-Deal Workflow — with the Phase 1 CRM engagement branch (communications, consent/DNC, tasks/SLA, tags/campaigns) and admin pipeline configuration.*

### 2.4 Comparative Analysis between Existing and Implemented Solution

| Feature | HubSpot CRM | Salesforce CRM | Zoho CRM | EstateIQ (Implemented) |
|---|---|---|---|---|
| Lead & Contact Management | Available | Available | Available | Available |
| Sales Pipeline Stages | Available | Available | Available | `New → Contacted → Qualified → Site Visit → Negotiation → Booking → Closed Won/Lost` |
| AI Conversion Scoring | Configuration / paid tier | Configuration / paid tier | Configuration / paid tier | Integrated `Logistic Regression (L2)` (`ml-ensemble-v1.0`) |
| `Hot / Warm / Cold` Bands | Configurable | Configurable | Configurable | Built-in (`≥70` / `≥40` / `<40`) |
| Transparent Property Matching | Requires customization | Requires customization | Requires customization | Built-in `matchScore` (`0–100`), separate from AI score |
| Booking-to-Inventory Sync | Requires customization | Requires customization | Requires customization | Transactional (`Available / Reserved / Sold`) |
| Installment & Idempotent Payments | Requires integration | Requires integration | Requires integration | Built-in plans, schedules, `Idempotency-Key`, unique receipts |
| Public Inquiry Intake | Configurable | Configurable | Configurable | Built-in `public-inquiry.html` (consent + honeypot + rate limit) |
| Configurable Pipeline Stages | Available (paid tiers) | Available | Available | Built-in admin CRUD + reorder (`pipeline_stages`), atomic rename-migrates leads |
| Unified Communications Timeline | Available | Available | Available | Built-in manual logging + drafts, merged with activity feed; outbound DNC/consent-gated |
| Consent & Do-Not-Contact | Available | Available | Available | Built-in per-channel consent history; `OptedOut`/`Denied` → hard DNC `403` guard |
| General Tasks & SLA Escalation | Available | Available | Available | Built-in tasks + SLA policy (first-response & overdue-task admin escalation) |
| Tags & Campaigns | Available | Available | Available | Built-in tags, campaign attribution, and filtered lead views |
| Automation Rules | Available (workflow builder) | Available (paid tier) | Available | Rules **stored with run-audit table**; execution deferred to Phases 2–5 (Chapter 5) |
| Technology Stack | Commercial SaaS | Commercial SaaS | Commercial SaaS | Python, Flask, SQLite, Bootstrap 5, Chart.js, Node proxy, scikit-learn |

### 2.5 Machine Learning Techniques, Training & Evaluation

#### Dataset (`ml/data/leads_synthetic.csv`)
Generated reproducibly by `ml/generate_synthetic.py` (`SEED = 20261202`, **5,000 rows**):
- **4,500 standard rows** covering sources (`Property Portal`, `Website`, `Referral`, `Walk-in`, `Social Media`, `Billboard`, `Cold Call`), property types (`Apartment`, `House`, `Villa`, `Plot`, `Commercial`), purposes (`Buy`, `Invest`, `Rent`), timelines (`Immediate`, `1-3 Months`, `3-6 Months`, `6+ Months`), PKR budgets, contact flags, follow-up counts, and contact recency.
- **500 edge-case rows** covering extreme budgets (`500,000`–`750,000,000` PKR), missing contacts, high follow-up counts (`0, 5, 8, 12`), and missing/stale recency (`""`, `0`, `120`, `365` days).
- **Important note:** For live scoring only, `Flat` leads explicitly map to the trained `Apartment` category without retraining. All data is synthetic and non-PII.

#### Feature Pipeline (`ml/pipeline.py`)
Normalizes both camelCase API payloads and snake_case CSV rows into 13 columns:
- Categorical (`source`, `property_type`, `purpose`, `timeline`, `recency_bucket`): missing/blank mapped to `"Unknown"`, encoded via `OneHotEncoder(handle_unknown="ignore")`.
- Numeric (`budget_pkr`, `log_budget`, `has_email`, `has_phone`, `followups_done`, `followups_capped`, `days_since_last_contact`, `has_last_contact`): sanitized, domain-clipped (`budget_pkr ∈ [0, 350,000,000]`, `followups_done ∈ [0, 20]`, `days_since_last_contact ∈ [0, 365]`), median-imputed for missing recency, and scaled via `StandardScaler()`.

#### 5-Fold Stratified Cross-Validation Comparison (4,000 Training Rows)

| Candidate Model | CV ROC-AUC | CV Accuracy | CV F1 |
|---|---:|---:|---:|
| **Logistic Regression (L2)** *(selected)* | **0.9801** | **0.9597** | **0.9674** |
| Gradient Boosting Classifier | 0.9706 | 0.9250 | 0.9398 |
| Random Forest Classifier | 0.9592 | 0.8977 | 0.9185 |

#### Held-Out Test Set Metrics (1,000 Unseen Synthetic Rows)

| Metric | Value |
|---|---:|
| Accuracy | **96.10%** (`0.9610`) |
| Precision | **97.04%** (`0.9704`) |
| Recall | **96.57%** (`0.9657`) |
| F1 Score | **0.9681** |
| ROC-AUC | **0.9851** |
| Brier Score | **0.0402** |
| Confusion Matrix `[[TN, FP], [FN, TP]]` | `[[370, 18], [21, 591]]` |
| Trained At | `2026-12-06T09:09:02Z` |

#### Permutation Feature Importance (Held-Out Set)

| Feature | Normalized Importance |
|---|---:|
| `timeline` | `0.5086` (50.9%) |
| `source` | `0.1872` (18.7%) |
| `budget_pkr` | `0.1063` (10.6%) |
| `days_since_last_contact` | `0.0718` (7.2%) |
| `followups_done` | `0.0668` (6.7%) |
| `purpose` | `0.0227` (2.3%) |
| `property_type` | `0.0193` (1.9%) |
| `has_phone` | `0.0097` (1.0%) |
| `has_email` | `0.0076` (0.8%) |

#### Edge-Case Stress Tests

| Test Case | Probability | Score |
|---|---:|---:|
| `empty_payload` | `0.0000` | `0` |
| `unknown_categories` | `0.0014` | `0` |
| `missing_contact_and_zero_budget` | `0.0000` | `0` |
| `negative_and_invalid_values` | `0.0000` | `0` |
| `extreme_high_value_hot_lead` | `1.0000` | `100` |

> **Interactive Diagram:** Open [docs/workflows/ml-scoring-pipeline.html](workflows/ml-scoring-pipeline.html) to inspect the ML training and live inference pipeline.

![EstateIQ ML Lead Scoring Pipeline](workflows/ml-scoring-pipeline.visual-check.1440x900.light.png)

```mermaid
flowchart LR
    A[leads_synthetic.csv: 5,000 rows] --> B[ml/pipeline.py: 13 features]
    B --> C[5-Fold Stratified CV: LogReg vs GB vs RF]
    C -->|Selected: LogReg L2| D[ml/artifacts: joblib + model_metrics.json]
    D --> E[POST /api/ml/predict]
    D --> F[GET /api/ml/metrics]
    E -->|OK| G[Hot >=70 / Warm >=40 / Cold <40]
    E -->|Missing Artifact| H[HTTP 503 model_unavailable]
```

*Figure 2.2: Implemented ML Lead Scoring Pipeline.*

### 2.6 Research Gap and Project Contribution

EstateIQ demonstrates how a lightweight, locally runnable full-stack application can unify: (1) public inquiry intake, (2) fail-closed ML conversion scoring separated from transparent property matching, (3) transactional deal/property state sync, (4) idempotent installment collection with auditability, and (5) honest evaluation reporting on reproducible synthetic data.

---

## Chapter 3: Software Requirements Specification

### 3.1 Functional Requirements

| ID | Module | Implemented Behavior & Primary Endpoint(s) |
|---|---|---|
| FR-01 | Auth & Sessions | Login, logout, tab/remember-me session expiry, agent registration, password recovery (`POST /api/auth/login`, `/register`, `/forgot`, `/reset`, `GET /bootstrap`) |
| FR-02 | Team Management | Admin-only user creation, editing, role assignment (`admin`/`agent`), deactivation with session revocation, last-admin guard (`GET/POST /api/team`, `PATCH /api/team/{id}`) |
| FR-03 | Public Inquiry | Unauthenticated customer inquiry intake with consent, honeypot, rate limiting, and auto-assignment (`POST /api/inquiries`) |
| FR-04 | Lead Management | CRUD, search, filter, sort, server-side pagination, ownership transfer, formula-safe CSV export (`GET/POST /api/leads`, `GET/PATCH/DELETE /api/leads/{id}`) |
| FR-05 | AI Lead Scoring | Live preview and persisted scoring via `ml-ensemble-v1.0`; fail-closed HTTP `503` on artifact failure (`POST /api/ml/predict`, `GET /api/ml/metrics`) |
| FR-06 | Property Inventory | Admin-managed property catalog with `Available`/`Reserved`/`Sold` status (`GET/POST /api/properties`, `PATCH/DELETE /api/properties/{id}`) |
| FR-07 | Property Matching | Transparent `matchScore` (`0–100`) ranking of available properties with reasons/unmet needs saved in `property_matches` (`GET /api/leads/{id}/matches`, `POST /refresh`, `GET /matching-summary`) |
| FR-08 | Follow-Ups | Schedule, reschedule, filter buckets, complete with `customerResponse`, update disposition & refresh AI score (`GET/POST /api/followups`, `PATCH /api/followups/{id}/complete`) |
| FR-09 | Deals / Bookings | One Booking per lead; synchronize `deal.stage` and `property.status` transactionally and advance `lead.status` through the Deal-stage → lead-pipeline mapping (exact active name, won/lost fallback, else skip) (`GET/POST /api/deals`, `PATCH /api/deals/{id}`) |
| FR-10 | Installment Plans | One plan per eligible lead (`Monthly`/`Quarterly`), down payment `number=0`, linked `propertyId`/`dealId` (`GET/POST /api/installments/plans`, `GET /api/installments`) |
| FR-11 | Idempotent Payments | Partial/full payments validated against remaining balance, unique receipt number, mandatory `Idempotency-Key` (`GET/POST /api/payments`) |
| FR-12 | Notifications & Activity | In-app reminder sync (auto-clears resolved reminders), unread counts, read-all, and activity timeline (`GET /api/notifications`, `GET /api/activities`) |
| FR-13 | Dashboard & Reports | Admin and agent dashboards, date-range analytics, CSV exports capped at 5,000 rows, admin SQLite backup (`GET /api/backup`) |
| FR-14 | Configurable Pipeline | Admin CRUD + reorder of stages; rename migrates leads; used-stage and last-active-stage delete/deactivate blocked (409); stage names served to all screens via `GET /bootstrap` → `crm.stageNames` (`GET/POST /api/pipeline/stages`, `PATCH/DELETE /api/pipeline/stages/{id}`, `POST /reorder`) |
| FR-15 | Communications Timeline | Manual logging + drafts per lead with edit/delete; merged activity+communication timeline; direction/status consistency rules (`GET/POST /api/leads/{id}/communications`, `PATCH/DELETE /api/communications/{id}`) |
| FR-16 | Consent & DNC | Per-channel consent history; `OptedOut`/`Denied` sets `doNotContact`, `Granted` clears it; DNC blocks new outbound `Call`/`WhatsApp`/`SMS`/`Email` records including drafts (`403`); marking such outbound records `Sent`/`Delivered`/`Read` requires the latest per-channel `Granted` consent (`GET/POST /api/leads/{id}/consents`) |
| FR-17 | General Tasks | CRUD + completion with priority/type/due dates; owner-scoped visibility; overdue notifications + admin escalation; tasks reassign with the lead (`GET/POST /api/tasks`, `PATCH/DELETE /api/tasks/{id}`, `PATCH /complete`) |
| FR-18 | Tags | Tag create/list (authenticated users) and delete (admin) + attach/detach on leads + `tagId` lead filter (`GET/POST /api/tags`, `DELETE /api/tags/{id}`, `GET/POST /api/leads/{id}/tags`, `DELETE /api/leads/{id}/tags/{tagId}`) |
| FR-19 | Campaigns | Admin create/list/edit (no delete endpoint) with `leadCount`; lead `campaignId` attribution + `campaignId` lead filter (`GET/POST /api/campaigns`, `PATCH /api/campaigns/{id}`) |
| FR-20 | Automation Rules (Stored) | Admin create/list/edit (no delete endpoint) of trigger/condition/action rules reported with `executionEnabled: false`; run-audit endpoint returns empty until execution ships (`GET/POST /api/automation/rules`, `PATCH /{id}`, `GET /api/automation/runs`) |
| FR-21 | SLA Policies | Admin create/list/edit (no delete endpoint) of first-response/overdue hours + escalation flag; the oldest active policy drives deterministic breach/escalation notifications on bootstrap/notification sync (`GET/POST /api/sla/policies`, `PATCH /{id}`) |

### 3.2 Non-Functional Requirements

| ID | Attribute | Implemented Control |
|---|---|---|
| NFR-01 | Usability | Responsive Bootstrap 5 interface with clear validation feedback, pagination, and contextual next actions |
| NFR-02 | Performance | Gzip compression and `ETag` revalidation in Node proxy; SQLite composite indexes; single-transaction `/bootstrap` and `/matching-summary` |
| NFR-03 | Security | Salted `PBKDF2-HMAC-SHA256` passwords; `SHA-256` hashed bearer tokens; SQLite-backed rate limits (`429` + `Retry-After`); honeypot; CSV formula protection |
| NFR-04 | Reliability | Atomic transactions for deal/property sync, ownership transfer, plan generation, and payment idempotency; WAL mode with 10s busy timeout |
| NFR-05 | Maintainability | Clean separation between `assets/js/`, `tools/dev-server.mjs`, `backend/` route modules, `ml/` pipeline, and automated tests |
| NFR-06 | Integrity | `FOREIGN KEY`, `CHECK`, `UNIQUE` constraints plus `prevent_lead_delete_with_installment_plan` trigger |
| NFR-07 | Compatibility | Modern desktop and mobile browsers via standard HTML5/CSS/JS; `tzdata` included for Windows |
| NFR-08 | AI Transparency | Displays model version, score, temperature band, and held-out synthetic metrics; never fabricates a fallback score |

### 3.3 Use Case Diagram

```mermaid
flowchart LR
    V[Public Visitor]
    AG[Sales Agent]
    AD[Admin]

    subgraph EstateIQ System
        UC1(Submit Public Inquiry)
        UC2(Login / Logout / Bootstrap)
        UC3(Manage Assigned Leads & Requirements)
        UC4(View AI Score & Property Matches)
        UC5(Schedule & Complete Follow-ups)
        UC6(Create Booking & Manage Deal Stage)
        UC7(Create Plans & Record Idempotent Payments)
        UC8(View Notifications & Analytics)
        UC9(Manage Team & Roles)
        UC10(Manage Property Inventory)
        UC11(Download Database Backup)
        UC12(Log Communications & Record Consent)
        UC13(Manage General Tasks)
        UC14(Administer Tags & Campaigns)
        UC15(Configure Pipeline, SLA & Automation Rules)
    end

    V --> UC1
    AG --> UC2
    AG --> UC3
    AG --> UC4
    AG --> UC5
    AG --> UC6
    AG --> UC7
    AG --> UC8
    AD --> UC2
    AD --> UC3
    AD --> UC4
    AD --> UC5
    AD --> UC6
    AD --> UC7
    AD --> UC8
    AD --> UC9
    AD --> UC10
    AD --> UC11
    AG --> UC12
    AG --> UC13
    AD --> UC12
    AD --> UC13
    AD --> UC14
    AD --> UC15
```

*Figure 3.1: Use Case Diagram reflecting the actual actors (`Public Visitor`, `Sales Agent`, `Admin`). Agents can attach/detach shared tags on their own leads as part of UC3; tag deletion, campaign administration, and pipeline/SLA/automation configuration are admin-only.*

### 3.4 Methodology, Software Lifecycle & Testing

The project follows an **iterative Agile lifecycle**, delivering and testing vertical slices incrementally:
1. Core authentication, SQLite schema, and dev proxy.
2. Lead management, requirements, and activity timeline.
3. Synthetic dataset generation, ML training/evaluation, and fail-closed `/ml/predict` integration.
4. Property inventory, transparent matching, and Deal/Booking synchronization.
5. Follow-up completion lifecycle, notifications, installment schedules, and idempotent payments.
6. Dashboards, analytics, CSV exports, backup endpoint, and regression tests.
7. **Phase 1 — CRM foundation:** configurable pipeline (schema v2 migration), unified communications + consent/DNC guards, general tasks, tags, campaigns, stored automation rules, SLA notifications, plus the Tasks/Campaigns/Pipeline-settings screens. **Complete — 65 backend (6 suites) + 10 frontend (6 suites) tests green.**

**Automated Test Suites:**
- Frontend / proxy / UI: `npm test` (`node --test tests/*.test.cjs` — 6 suites: auth UI, CSV export, CSV import, dev-server proxy, pagination, payments form — 10 tests).
- Backend API & SQLite: `python -m unittest discover` (`backend/test_backend.py`, `test_improvements.py`, `test_migration.py`, `test_new_features.py`, `test_regressions.py`, **`test_phase1.py`** — 6 suites, 65 tests, including 3 migration-atomicity tests that constrain every schema change).

---

## Chapter 4: Design and Architecture

### 4.1 Entity Relationship Diagram (ERD)

EstateIQ implements **26 SQLite tables** defined in `backend/db.py` (`SCHEMA` at `SCHEMA_VERSION = 2` plus `schema_migrations`). The original 16 tables cover identity, leads, matching, deals, and finance; Phase 1 added 10 CRM-foundation tables (`pipeline_stages`, `contact_consents`, `communications`, `tasks`, `tags`, `lead_tags`, `campaigns`, `automation_rules`, `automation_runs`, `sla_policies`). Two standalone operational tables (`auth_rate_limits` and `schema_migrations`) have no foreign keys; Phase 1's `pipeline_stages` and `sla_policies` also carry no foreign-key columns (admin management is role-based).

![EstateIQ CRM, Identity & Property ERD (Updated)](diagrams/estateiq_erd_crm.png)

![EstateIQ Phase 1 CRM ERD (10 tables)](diagrams/estateiq_erd_phase1.png)

![EstateIQ Installment, Payment & Booking ERD (Updated)](diagrams/estateiq_erd_finance.png)

```mermaid
erDiagram
    USERS ||--o{ SESSIONS : authenticates
    USERS ||--o{ PASSWORD_RESETS : requests
    USERS ||--o{ LEADS : owns
    USERS ||--o{ FOLLOWUPS : assigned_to
    USERS ||--o{ DEALS : handles
    USERS ||--o{ NOTIFICATIONS : receives
    USERS o|--o{ ACTIVITIES : actor
    USERS ||--o{ INSTALLMENT_PLANS : owns
    USERS ||--o{ PAYMENT_IDEMPOTENCY : creates
    LEADS ||--o{ FOLLOWUPS : schedules
    LEADS ||--o{ PROPERTY_MATCHES : ranked_for
    PROPERTIES ||--o{ PROPERTY_MATCHES : matched_in
    LEADS ||--o| DEALS : converts_to
    PROPERTIES ||--o{ DEALS : selected_for
    LEADS ||--o| INSTALLMENT_PLANS : may_have
    PROPERTIES o|--o{ INSTALLMENT_PLANS : linked_to
    DEALS o|--o{ INSTALLMENT_PLANS : linked_to
    INSTALLMENT_PLANS ||--o{ INSTALLMENTS : schedules
    INSTALLMENTS ||--o{ PAYMENTS : receives
    INSTALLMENT_PLANS ||--o{ PAYMENTS : tracks
    LEADS ||--o{ PAYMENTS : paid_by
    PROPERTIES o|--o{ PAYMENTS : references
    DEALS o|--o{ PAYMENTS : references
    LEADS o|--o{ ACTIVITIES : logs
    LEADS o|--o{ NOTIFICATIONS : triggers
    USERS o|--o{ CONTACT_CONSENTS : records
    USERS o|--o{ COMMUNICATIONS : logs
    USERS ||--o{ TASKS : owns
    USERS o|--o{ TAGS : creates
    USERS o|--o{ CAMPAIGNS : administers
    USERS o|--o{ AUTOMATION_RULES : administers
    PIPELINE_STAGES ||..o{ LEADS : classifies
    LEADS ||--o{ CONTACT_CONSENTS : consents
    LEADS ||--o{ COMMUNICATIONS : communicates
    LEADS ||--o{ TASKS : tasks
    LEADS ||--o{ LEAD_TAGS : tagged
    TAGS ||--o{ LEAD_TAGS : assigned
    CAMPAIGNS o|--o{ LEADS : attributes
    AUTOMATION_RULES o|--o{ AUTOMATION_RUNS : audits
    LEADS o|--o{ AUTOMATION_RUNS : triggers_runs
```

*Figure 4.1: Implemented Entity Relationship Diagram (all relational tables in `backend/db.py`). `leads.status` classifies a lead by matching an active `pipeline_stages.name` in API validation rather than a database FK; admin management of stages and SLA policies is role-based with no user FK column.*

### 4.2 Sequence Diagrams

#### 4.2.1 Lead Creation & AI Scoring

```mermaid
sequenceDiagram
    actor Agent
    participant UI as Browser UI
    participant Proxy as Node Proxy (/api)
    participant API as Flask API
    participant ML as backend/scoring.py
    participant DB as SQLite

    Agent->>UI: Enter lead & requirements
    UI->>Proxy: POST /api/leads (Bearer token)
    Proxy->>API: Forward request
    API->>API: Validate fields & auth role
    API->>ML: Score features (ml-ensemble-v1.0)
    alt Model artifact loaded
        ML-->>API: probability, score, Hot/Warm/Cold
        API->>DB: INSERT leads + activities
        DB-->>API: Saved lead
        API-->>UI: 201 Created (lead + score)
    else Model missing/error
        ML-->>API: Unavailable
        API-->>UI: 503 model_unavailable
    end
```

*Figure 4.2: Sequence Diagram for Lead Creation and Fail-Closed ML Scoring.*

#### 4.2.2 Follow-Up Scheduling & Completion

```mermaid
sequenceDiagram
    actor Agent
    participant UI as Browser UI
    participant API as Flask API
    participant ML as backend/scoring.py
    participant DB as SQLite

    Agent->>UI: Complete follow-up + customerResponse
    UI->>API: PATCH /api/followups/{id}/complete
    API->>DB: Update followup status = Completed (completed_at)
    API->>DB: Update lead last_contact_at, followups_done, and outcome (if given)
    API->>ML: Re-score lead with updated recency
    ML-->>API: Refreshed score & temperature
    API->>DB: Persist refreshed score & activity
    API-->>UI: 200 OK (updated followup)
```

*Figure 4.3: Sequence Diagram for Follow-Up Completion and Score Refresh.*

#### 4.2.3 Installment Plan & Idempotent Payment Recording

> **Interactive Diagram:** Open [docs/workflows/payment-installment.html](workflows/payment-installment.html) for the interactive payment & retry workflow.

![EstateIQ Payment Collection Workflow](diagrams/estateiq_payment_workflow.png)

```mermaid
sequenceDiagram
    actor User as Admin / Agent
    participant UI as Browser UI
    participant API as Flask API
    participant DB as SQLite

    User->>UI: Submit payment + Idempotency-Key
    UI->>API: POST /api/payments
    API->>DB: Check payment_idempotency (user_id, key)
    alt New key
        API->>DB: Validate balance <= remaining amount
        API->>DB: INSERT payment (unique receipt_no), update installment & plan
        API->>DB: INSERT payment_idempotency + activity + notification
        API-->>UI: 201 Created (payment + receiptNo)
    else Matching retry key & payload
        API-->>UI: 200 OK (Idempotent-Replay: true)
    else Same key, different payload
        API-->>UI: 409 Conflict
    end
```

*Figure 4.4: Sequence Diagram for Idempotent Payment Recording.*

#### 4.2.4 Communication Logging with Consent & DNC Guards (Phase 1)

```mermaid
sequenceDiagram
    actor Agent
    participant UI as Browser UI
    participant API as Flask API
    participant DB as SQLite

    Agent->>UI: Log or draft a communication
    UI->>API: POST /api/leads/{id}/communications
    API->>DB: READ leads.do_not_contact
    alt DNC set and Outbound (Call/WhatsApp/SMS/Email), drafts included
        API-->>UI: 403 Do Not Contact (blocked)
    else Outbound contact channel with status Sent/Delivered/Read
        API->>DB: READ latest consent for channel
        alt consent != Granted
            API-->>UI: 403 consent required
        else Granted
            API->>DB: INSERT communication + sync_lead_contact_clocks
            API-->>UI: 201 Created
        end
    else Draft/Logged/Failed, Meeting/Note, or Inbound/Internal
        API->>DB: INSERT communication + sync_lead_contact_clocks
        API-->>UI: 201 Created
    end
    Note over API,DB: Clocks are recomputed from history (qualifying outbound =<br/>Logged/Sent/Delivered/Read + completed follow-ups; Draft/Failed never count).<br/>PATCH re-runs both guards + clock sync; DELETE removes, re-syncs and logs activity.<br/>OptedOut/Denied consent sets doNotContact; Granted clears it.
```

*Figure 4.5: Sequence Diagram for Communication Logging with Phase 1 Consent and DNC Guards.*

#### 4.2.5 SLA Synchronization & Escalation (Phase 1)

```mermaid
sequenceDiagram
    actor User as Admin / Agent
    participant UI as Browser UI
    participant API as Flask API
    participant DB as SQLite

    User->>UI: Open any authenticated page
    UI->>API: GET /api/bootstrap (or GET /api/notifications)
    API->>DB: READ due follow-ups, due installments, open tasks, leads, and oldest active SLA policy
    API->>DB: INSERT OR IGNORE followup_due_/payment_due_/task_due_ notifications
    alt First-response breach (do_not_contact=0, not won/lost, stage_entered_at past first_response_hours, no outbound contact since stage entry)
        API->>DB: INSERT OR IGNORE sla_first_{lead} for the lead owner
        API->>DB: On an admin sync with escalate_to_admin=1: INSERT OR IGNORE sla_first_{lead}_a{admin} per active admin (excluding the owner)
    else Overdue-task escalation (admin sync only, escalate_to_admin=1, task overdue beyond followup_overdue_hours)
        API->>DB: INSERT OR IGNORE task_escal_{task}_a{admin} per active admin
    end
    API->>DB: Auto-mark stale sync-managed notifications read
    API-->>UI: 200 {user, followupCounts, taskCounts, unreadCount, crm}
    Note over API,DB: Deterministic IDs guarantee no duplicates;<br/>resolved breaches retire automatically
```

*Figure 4.6: Sequence Diagram for SLA Synchronization and Escalation (runs on every bootstrap/notification load).*

### 4.3 Architecture Design Diagram

```mermaid
flowchart TB
    subgraph Client["Presentation Layer (Browser)"]
        UI[HTML5 + Bootstrap 5 + Chart.js + classic JS IIFEs]
    end
    subgraph Proxy["Local Dev Proxy (Node.js >= 18)"]
        P[tools/dev-server.mjs: static allowlist + /api/* gzip proxy]
    end
    subgraph Backend["Application Layer (Python + Flask)"]
        AUTH[Auth, Sessions, Team & Rate Limiting]
        CRM[Leads, Follow-ups, Deals, Payments, Notifications]
        PH1[Phase 1 CRM: Pipeline, Tasks, Communications, Consent/DNC, Tags, Campaigns, SLA, Stored Rules]
        MATCH[backend/matching.py: matchScore 0-100]
        SCORE[backend/scoring.py: ML Loader]
    end
    subgraph Data["Data & Model Layer"]
        DB[(SQLite: estateiq.sqlite3 — 26 Tables, SCHEMA_VERSION 2)]
        ART[(ml/artifacts/lead_scoring_model.joblib & model_metrics.json)]
    end

    UI <--> P
    P <--> AUTH
    P <--> CRM
    P <--> PH1
    CRM <--> MATCH
    CRM <--> SCORE
    AUTH <--> DB
    CRM <--> DB
    PH1 <--> DB
    MATCH <--> DB
    SCORE --> ART
```

*Figure 4.7: Implemented EstateIQ Layered System Architecture.*

### 4.4 Class Diagram

The application is function-based — Flask route handlers and module-level services in Python, and plain IIFE modules in the frontend — so the system's classes are the three exception/request-handler classes below, each shown with its real base class and how it is wired into the app.

```mermaid
classDiagram
    class Exception {
        <<builtin>>
    }
    class RuntimeError {
        <<builtin>>
    }
    class WSGIRequestHandler {
        <<Werkzeug>>
    }
    class ApiError {
        <<error response>>
        +message str
        +status int
        +headers dict
        +__init__(message, status, headers)
    }
    class ModelUnavailableError {
        <<error response>>
    }
    class RedactingWSGIRequestHandler {
        <<log scrubbing>>
        +log_request(code, size)
    }
    Exception <|-- ApiError : raised by route validators
    RuntimeError <|-- ModelUnavailableError : raised when the model cannot predict
    WSGIRequestHandler <|-- RedactingWSGIRequestHandler : overrides log_request
    note for ApiError "status defaults to 400 and headers to an empty dict; app.errorhandler returns the message JSON with that status and any headers"
    note for ModelUnavailableError "raised in scoring.py when the model file is missing, scoring fails, or the prediction is invalid; handled as HTTP 503 with code model_unavailable"
    note for RedactingWSGIRequestHandler "passed to app.run as request_handler so query-string credentials never reach the local request logs"
```

*Figure 4.8: Class Diagram of the implemented classes — `ApiError` (`backend/app.py` line 119), `RedactingWSGIRequestHandler` (`backend/app.py` line 1968), and `ModelUnavailableError` (`backend/scoring.py` line 25), with their inheritance and Flask wiring (`errorhandler` registrations at lines 1047/1043, `request_handler=` at line 1996). The frontend defines no classes.*

### 4.5 System Modules & Code Structure

| Layer | Path | Responsibility |
|---|---|---|
| Entry & Auth Pages | `index.html`, `login.html`, `register.html`, `forgot.html`, `public-inquiry.html` | Sign-in, agent signup, recovery, and public inquiry intake |
| Authenticated Screens | `pages/*.html` (14 pages) | Dashboards, leads, lead form/detail, properties, follow-ups, **tasks**, **campaigns**, **pipeline settings**, payments, notifications, analytics, team |
| Frontend JS Modules | `assets/js/*.js`, `assets/js/pages/*.js` | Shared API adapter (`api.js`), matching helper, config, auth, and per-page controllers |
| Same-Origin Proxy | `tools/dev-server.mjs` | Static allowlist server, `ETag`, gzip, and `/api/*` forwarding |
| Backend Core | `backend/app.py`, `backend/db.py` | Flask app factory, error handlers, shared validators/serializers, leads, follow-ups, quick-log, import, bootstrap, users, backup; **the 26-table schema (`SCHEMA_VERSION 2`), atomic `ensure_column` migrations, trigger, and 19 schema-defined indexes live in `db.py`** |
| Route Modules | `backend/auth_routes.py`, `backend/payment_routes.py`, `backend/crm_routes.py`, `backend/property_routes.py`, `backend/public_routes.py`, `backend/team_routes.py` | Auth/sessions/rate limits, plans/payments, **Phase 1 CRM (pipeline/tasks/communications/consents/tags/campaigns/automation/SLA)**, properties/matching/deals, public inquiries, and admin team endpoints |
| Domain Services | `backend/scoring.py`, `backend/matching.py`, `backend/seed.py` | ML inference wrapper, transparent property matcher, synthetic data seeder |
| ML Pipeline | `ml/generate_synthetic.py`, `ml/pipeline.py`, `ml/train.py`, `ml/artifacts/` | Reproducible synthetic CSV generation, preprocessing, CV selection, and exported model artifacts |
| Automated Tests | `backend/test_*.py` (6 suites, 65 tests), `tests/*.test.cjs` (6 suites, 10 tests) | API, authz, migration-atomicity, Phase 1 CRM behavior, UI/proxy/CSV/pagination regression |

### 4.6 Database Design (26 Implemented SQLite Tables)

All tables below are defined verbatim in `backend/db.py` (`SCHEMA` and `initialize_database()`). Monetary amounts are stored as integer **PKR**; timestamps are UTC ISO 8601 strings; foreign keys are enforced per connection with `PRAGMA foreign_keys = ON`. Tables 17–26 were added with the Phase 1 migration (`SCHEMA_VERSION 2`): the `CREATE TABLE IF NOT EXISTS` statements and the `ensure_column` backfills for existing tables run inside the versioned, atomic, concurrency-safe transaction guarded by `schema_migrations` — verified by `backend/test_migration.py`.

| # | Table | Primary Key | Key Foreign Keys / Constraints | Purpose |
|---|---|---|---|---|
| 1 | `users` | `id` | `email UNIQUE NOCASE`, `role IN ('admin','agent')`, `active IN (0,1)` | Admin and sales agent accounts with `password_hash` |
| 2 | `sessions` | `token_hash` | `user_id -> users(id) ON DELETE CASCADE` | Hashed opaque bearer tokens and expiry |
| 3 | `password_resets` | `id` | `user_id -> users(id) ON DELETE CASCADE` | Single-use hashed password reset tokens |
| 4 | `properties` | `id` | `price >= 0`, `status IN ('Available','Reserved','Sold')` | Property inventory catalog |
| 5 | `leads` | `id` | `agent_id -> users(id)`, `temperature IN ('Hot','Warm','Cold')`, `score 0..100`, `budget_max > 0` | Leads, requirements, current ML score, and disposition |
| 6 | `followups` | `id` | `lead_id -> leads(id)`, `agent_id -> users(id)`, `status IN ('Pending','Completed')` | Scheduled reminders and `customer_response` |
| 7 | `property_matches` | `id` | `UNIQUE(lead_id, property_id)`, `match_score 0..100`, `match_type IN ('exact','alternative')` | Persisted property matching snapshots |
| 8 | `deals` | `id` | `lead_id UNIQUE -> leads(id)`, `property_id -> properties(id)`, `stage IN ('Negotiation','Booking','Closed Won','Closed Lost')` | Deal/Booking records linked to properties |
| 9 | `notifications` | `id` | `user_id -> users(id)`, `lead_id -> leads(id)` | In-app reminders and event alerts with `read_at` |
| 10 | `activities` | `id` | `lead_id -> leads(id)`, `agent_id -> users(id) ON DELETE SET NULL` | Time-ordered CRM audit log |
| 11 | `installment_plans` | `id` | `lead_id UNIQUE -> leads(id)`, `frequency IN ('Monthly','Quarterly')`, `down_payment < total_amount` | Payment plans (max 1 per lead), optional `property_id`/`deal_id` |
| 12 | `installments` | `id` | `UNIQUE(plan_id, number)`, `paid_amount <= amount`, `status IN ('Pending','Partial','Paid')` | Individual scheduled installments (`0` = down payment) |
| 13 | `payments` | `id` | `receipt_no UNIQUE`, FKs to `installments`, `installment_plans`, `leads`, optional `properties`/`deals` | Recorded payment transactions |
| 14 | `payment_idempotency` | `(user_id, idempotency_key)` | `user_id -> users(id) ON DELETE CASCADE` | Stored request hashes & cached JSON responses for safe retries |
| 15 | `auth_rate_limits` | `key_hash` | `request_count >= 1` | SQLite-backed fixed-window rate-limit counters |
| 16 | `schema_migrations` | version | Created in `initialize_database()` | Tracks applied incremental database migrations |
| 17 | `pipeline_stages` | `id` | `name UNIQUE NOCASE`, `position`, `is_won/is_lost/is_active IN (0,1)` | Admin-configurable pipeline; seeded with the 8 default stages; rename migrates `leads.status` |
| 18 | `contact_consents` | `id` | `lead_id -> leads(id) ON DELETE CASCADE`, `channel IN ('WhatsApp','SMS','Email','Call')`, `status IN ('Granted','Denied','OptedOut','Unknown')`, `recorded_by -> users(id) ON DELETE SET NULL` | Per-channel consent history; recording `OptedOut`/`Denied` sets the lead's `do_not_contact` flag and a fresh `Granted` clears it |
| 19 | `communications` | `id` | `lead_id -> leads(id) ON DELETE CASCADE`, `agent_id -> users(id) ON DELETE SET NULL`, `channel IN ('Call','WhatsApp','SMS','Email','Meeting','Note')`, `direction IN ('Outbound','Inbound','Internal')`, `status IN ('Logged','Draft','Sent','Delivered','Read','Failed','Received')` | Unified timeline: manual logs, drafts, inbound replies (never auto-sent in Phase 1); direction/status consistency enforced in API |
| 20 | `tasks` | `id` | `lead_id -> leads(id) ON DELETE CASCADE`, `agent_id -> users(id) ON DELETE RESTRICT`, `priority IN ('Low','Normal','High','Urgent')`, `status IN ('Pending','InProgress','Completed','Cancelled')` | General tasks (separate from follow-ups) with due dates and escalation; `Overdue` is a derived filter/notification state (open task past `due_at`), not a stored status |
| 21 | `tags` | `id` | `name UNIQUE NOCASE`, `created_by -> users(id) ON DELETE SET NULL` | Shared lead labels |
| 22 | `lead_tags` | `(lead_id, tag_id)` | Composite PK `(lead_id, tag_id)`, both FKs `ON DELETE CASCADE`, `created_at` | Many-to-many tag assignment (no `created_by` column) |
| 23 | `campaigns` | `id` | `status IN ('Active','Paused','Completed')`, `created_by -> users(id) ON DELETE SET NULL` (no `UNIQUE` constraint on `name`) | Campaign attribution target for `leads.campaign_id` |
| 24 | `automation_rules` | `id` | `trigger_type`, `condition_json`/`action_json` JSON text, `is_active IN (0,1)`, `created_by -> users(id) ON DELETE SET NULL` | Stored automation configuration — **never executed in Phase 1** (`executionEnabled: false`) |
| 25 | `automation_runs` | `id` | `rule_id -> automation_rules(id) ON DELETE SET NULL`, `lead_id -> leads(id) ON DELETE CASCADE`, `status IN ('Queued','Executed','Skipped','Failed')` | Execution audit table — ships **empty** until Phases 2–5 run rules |
| 26 | `sla_policies` | `id` | `name UNIQUE NOCASE`, `first_response_hours`/`followup_overdue_hours` `CHECK > 0` (API accepts 1–720), `escalate_to_admin`/`is_active IN (0,1)` | First-response / overdue-task thresholds driving breach + admin-escalation notifications; no constraint enforces a single active row (consumers read the oldest active policy) |

**Database Trigger:** `prevent_lead_delete_with_installment_plan` (`BEFORE DELETE ON leads`) rejects deletion of any lead that has an associated installment plan so financial history is preserved.

**Indexes (19 schema-defined):** the original 10 (`idx_leads_agent_created`, `idx_followups_agent_due`, `idx_property_matches_lead`, `idx_deals_property_stage`, `idx_notifications_user_read`, `idx_activities_lead_at`, `idx_payments_lead_date`, `idx_payments_deal_date`, `idx_payments_property_date`, `idx_auth_rate_limits_window`) plus 9 Phase 1 indexes (`idx_pipeline_stages_position`, `idx_consents_lead`, `idx_communications_lead_occurred`, `idx_tasks_lead`, `idx_tasks_agent_due`, `idx_lead_tags_tag`, `idx_leads_campaign`, `idx_leads_dnc`, `idx_automation_runs_lead`). A seeded demo database additionally creates the redundant `idx_payments_agent_date` index in `backend/seed.py`, so it reports 20 indexes (already noted in `docs/DATABASE_DOCUMENTATION.md`).

**Phase 1 domain rules enforced in the API (not only in DDL):** `leads.status` must be an active `pipeline_stages.name` (renames migrate rows atomically); new leads without an explicit stage — including public inquiries — default to the first ACTIVE stage by position; the pipeline must keep at least one active stage (deactivating or deleting the last active stage → `409`); Deal stages map onto the lead pipeline through `resolve_lead_stage` (exact active name, won/lost fallback, else skip — foreign names such as `Booking` never reach `leads.status`); contact clocks are rebuilt from qualifying history on every communication create/edit/delete (drafts and failed records never move the SLA clock); `OptedOut`/`Denied` consents set `do_not_contact` and a fresh `Granted` clears it; new outbound `Call`/`WhatsApp`/`SMS`/`Email` records (including drafts) are rejected with `403` while `do_not_contact = 1`; marking such an outbound record `Sent`/`Delivered`/`Read` requires the latest per-channel consent to be `Granted`; stage changes stamp `stage_entered_at` (SLA first-response clock); and lead reassignment transfers all tasks, follow-ups, deals, and installment plans.

### 4.7 Interface Design & Screenshots

All captures below are real screenshots from the running EstateIQ application using synthetic demo data (`docs/screenshots/`). Additional implemented screens include `pages/properties.html`, `pages/team.html`, `pages/notifications.html`, `pages/agent-dashboard.html`, `public-inquiry.html`, and the Phase 1 screens `pages/tasks.html` (task center), `pages/campaigns.html` (campaign cards), and `pages/pipeline.html` (admin stage/SLA/tag/automation settings), plus the expanded lead-detail panels (preferences/consent/DNC, tags, communications, tasks, unified timeline).

#### Login Screen
![EstateIQ Sign-In Page](screenshots/login.jpg)

#### Admin Dashboard
![EstateIQ Admin Dashboard](screenshots/dashboard.jpg)

#### Lead Pipeline
![EstateIQ Leads Table](screenshots/leads.jpg)

#### Add / Edit Lead Form with Live AI Score Preview
![EstateIQ Lead Form](screenshots/lead-form.jpg)

#### Lead Profile & Scoring Factors
![EstateIQ Lead Detail](screenshots/lead-detail.jpg)

#### Follow-Up Schedule
![EstateIQ Follow-Ups](screenshots/follow-ups.jpg)

#### Payments & Installments
![EstateIQ Payments and Installments](screenshots/payments.jpg)

#### Analytics & Model Performance
![EstateIQ Analytics](screenshots/analytics.jpg)

---

## Chapter 5: Project Roadmap — Planned Phases 2–5

Phase 1 deliberately built the safety rails — consent history, a hard DNC guard, deterministic audit/notification patterns, and stored-but-inert automation rules — that every later phase plugs into. The four deferred capabilities map to Phases 2–5 in dependency order; **no phase reworks the Phase 1 foundation.**

> **Operational plan:** the engineering-level version of this roadmap (exact integration points, schema deltas, per-phase test suites) lives in [`docs/ROADMAP.md`](ROADMAP.md).

**Phase 1 hooks the later phases build on:**

| Hook (already implemented) | Location | Consumed by |
|---|---|---|
| Consent gate + DNC block (`403` on new outbound records) | `create_communication`, `record_consent` | Phase 2 send gate |
| Communication statuses (`Logged/Draft/Sent/Delivered/Read/Failed/Received`) | `communications` table + `_communication_values` | Phase 2 lifecycle (adding `Queued` needs a CHECK-constraint migration) |
| Inbound records (`direction: Inbound`) | `communications` | Phases 3–4 (AI reads the thread) |
| Stored rules `automation_rules` (trigger/condition/action JSON) + empty `automation_runs` | schema v2 | Phase 5 engine |
| `executionEnabled: false` reporting | `serialize_automation_rule` | Phase 5 flag flip |
| Deterministic notification/audit pattern | `create_notification`, `record_activity`, `sync_due_notifications` | all phases |
| SLA clock fields (`stage_entered_at`, `last_outbound_at`) | `leads` | Phase 5 no-response triggers |
| Migration discipline | `ensure_column` + `schema_migrations` + `backend/test_migration.py` | every schema change |

### 5.1 Phase 2: Real WhatsApp/SMS/Email Sending (manual send first)

- **Channel adapter layer** (`backend/channels/`): one adapter per provider (SMS/WhatsApp, email) behind a common `send(message) → provider_id` interface, plus a **mock adapter** so automated tests never require real credentials. Provider keys live only in environment variables.
- **Send flow:** existing `Draft` records gain a "Send" action (`POST /api/communications/{id}/send`) that **re-checks the Phase 1 consent + DNC gates**, calls the adapter, stores `provider_message_id`, and moves status `Draft → Queued → Sent`, then `Delivered`/`Failed` via signature-verified provider webhooks. The current `communications.status` CHECK constraint does not include `Queued`, so Phase 2 must widen it explicitly.
- **Opt-out processing:** inbound keyword handling (e.g. "STOP") records `OptedOut` consent and sets DNC through the existing `record_consent` logic.
- **Integration:** additive columns on `communications` (`provider`, `provider_message_id`, `queued_at`) plus a transactional table rebuild to widen the `status` CHECK constraint to include `Queued` (SQLite cannot `ALTER` a CHECK constraint, so `ensure_column` alone is insufficient) through the same atomic `SCHEMA_VERSION` migration path; the channel mock adapter keeps automated tests and demos credential-free.

### 5.2 Phase 3: AI-Powered Reply Drafts

- `POST /api/leads/{id}/communications/{id}/suggest-reply` sends the thread history to an LLM provider and returns a suggested reply — **always created as a `Draft`, never auto-sent**; a human reviews, edits, and sends through the Phase 2 flow (whose consent gate applies unchanged).
- "Suggest reply" button in the lead-detail communications panel; every AI draft is traceable via activity/audit records; a template-based fallback keeps demo/test environments functional without an API key.

### 5.3 Phase 4: AI Calling

- **Click-to-call first:** `POST /api/leads/{id}/calls` through a voice adapter; the call result is logged as a `communications` record (`channel: Call`) so it appears on the existing unified timeline with zero new UI concepts.
- **AI-assisted calling next:** scripted outbound voice agent with speech-to-text/text-to-speech; transcripts stored in a new `call_transcripts` table (or `transcript` column) and call outcomes parsed into the existing `outcome` field.
- Consent applies exactly as for messaging (`Call` is already a consent channel); manual call logging remains the fallback and recordings/transcripts get documented retention rules.

### 5.4 Phase 5: Automation Rule Execution (Auto-Send)

Executed **last**, after Phases 2–4 have proven channels, consent, and audit end-to-end.

- **Event-driven evaluation engine** hooked at existing code points: `create_lead`, `update_lead` (stage change), `record_consent` (opt-out), and `sync_due_notifications` (SLA/no-response) evaluate matching `automation_rules`.
- **Actions reuse Phase 1 primitives:** `create_task`, `create_draft` (a `Draft` communication), `set_dnc`, `notify` — and finally `send`, which routes through the Phase 2 adapter behind the same consent gate.
- **Full audit:** every execution writes an `automation_runs` row (rule, lead, status, details); `executionEnabled` flips from the hardcoded `false` to the real per-rule flag in the pipeline-settings UI.
- **Safety controls:** dry-run mode (`POST /automation/rules/{id}/dry-run`), per-rule enable toggles, and an admin kill-switch; rules remain `isActive: false` until an admin opts in.

**Planned schema changes and per-phase verification:**

| Phase | Expected schema change | Backend suite | Frontend suite | Key assertions |
|---|---|---|---|---|
| 2 — Sending | Additive `communications` columns (`provider`, `provider_message_id`, `queued_at`) + widen `status` CHECK to allow `Queued` (table rebuild); `SCHEMA_VERSION 2 → 3` | `backend/test_phase2.py` | `tests/phase2-api.test.cjs` | DNC/consent re-check at the send site (`403`), `Draft → Queued → Sent` state machine, webhook signature rejection, STOP keyword → `OptedOut` + DNC, mock adapter used when no keys |
| 3 — AI replies | Optional `communications.suggested_by_ai` | `backend/test_phase3.py` | `tests/phase3-api.test.cjs` | Suggest-reply requires lead access, template fallback without an API key, audit activity written, **no status change** (AI never writes `Sent`) |
| 4 — AI calling | Additive `communications.transcript`/`recording_url` **or** a `call_transcripts` table | `backend/test_phase4.py` | `tests/phase4-api.test.cjs` | `Call`-channel consent gate, call logged as a `communications` record on the timeline, transcript shape |
| 5 — Automation | Expected none — `automation_runs` already exists; `executionEnabled` flips to the real per-rule flag | `backend/test_phase5.py` | `tests/phase5-api.test.cjs` | Per-trigger evaluation, actions only from Phase 1 primitives, a rule **cannot** send to a DNC/non-consented lead, `automation_runs` audit rows, dry-run writes nothing, kill-switch stops execution |

Regression invariants that must hold through every phase: (1) `backend/test_migration.py` stays green (versioned, atomic, retry-safe, concurrency-safe); (2) the existing 65 backend + 10 frontend tests stay green; (3) demo continuity — the seeded keyless demo keeps working (the frontend is a live-only API adapter backed by the Flask backend; there is no browser mock database).

### 5.5 Cross-Phase Engineering Rules

1. **Migration discipline preserved:** additive columns preferred, first `iso_datetime()` inside the transaction, and any constraint-widening table rebuild (such as adding `Queued` to `communications.status`) runs transactionally under the same versioned path; `backend/test_migration.py` (atomicity/rollback/concurrency) must stay green for every schema change.
2. **Mock adapters at the integration boundary:** every external provider (messaging, voice, LLM) ships with a mock implementation so automated tests and the demo never require real credentials.
3. **Tests both sides:** each phase adds `backend/test_phaseN.py` and a frontend suite, following the Phase 1 pattern (65 backend + 10 frontend tests today).
4. **Docs with the phase:** `docs/API_CONTRACT.md` and `docs/DATABASE_DOCUMENTATION.md` are updated as part of each phase's definition of done.
5. **Roles unchanged:** Admin + Agent only; no new heavyweight infrastructure — provider/LLM integrations are optional env-configured adapters with mock fallbacks.

---

## References

1. González-Flores, L., Rubiano-Moreno, J., & Sosa-Gómez, G. (2025). *The relevance of lead prioritization: a B2B lead scoring model based on machine learning.* Frontiers in Artificial Intelligence, 8, 1554325. https://doi.org/10.3389/frai.2025.1554325
2. HubSpot. *HubSpot CRM.* https://www.hubspot.com/products/crm
3. Salesforce. *Sales Cloud.* https://www.salesforce.com/sales/
4. Zoho Corporation. *Zoho CRM.* https://www.zoho.com/crm/
5. Pallets Projects. *Flask Documentation.* https://flask.palletsprojects.com/
6. SQLite Consortium. *SQLite Documentation.* https://www.sqlite.org/docs.html
7. scikit-learn. *Ensemble methods, Linear models, and Metrics & scoring.* https://scikit-learn.org/stable/documentation.html
8. pandas. *pandas Documentation.* https://pandas.pydata.org/docs/
9. NumPy. *NumPy Documentation.* https://numpy.org/doc/
10. Bootstrap Team. *Bootstrap 5 Documentation.* https://getbootstrap.com/docs/
11. Chart.js. *Chart.js Documentation.* https://www.chartjs.org/docs/
12. Node.js. *Node.js Documentation.* https://nodejs.org/en/docs
13. Twilio. *Twilio Docs — SMS, WhatsApp, and Voice APIs.* https://www.twilio.com/docs *(planned Phases 2 & 4)*
14. OpenAI. *API Documentation — Chat Completions.* https://platform.openai.com/docs *(planned Phase 3)*
