# EstateIQ API contract and backend

The contract below is implemented by the Flask/SQLite service rooted in `backend/app.py` (endpoint groups registered from `backend/auth_routes.py`, `backend/payment_routes.py`, `backend/crm_routes.py`, `backend/property_routes.py`, `backend/team_routes.py`, and `backend/public_routes.py`); seed data and trained-model-only scoring are in `backend/seed.py` and `backend/scoring.py`. The frontend adapter is `assets/js/api.js`; `assets/js/config.js` defaults to `apiBaseUrl: '/api'` so requests go through the included same-origin Node proxy. Do not configure browser-facing preview code to call `localhost` or `127.0.0.1`; those addresses point to the viewer's own machine, not the Arena sandbox. See the root `README.md` for install/run instructions.

## Request and response conventions

- Requests use JSON and `Accept: application/json`; the browser includes credentials and sends `Authorization: Bearer <token>` when the login response supplies a token.
- For local integration, set `apiBaseUrl: '/api'` and run the included Node dev server with `ESTATEIQ_API_TARGET` set to the Flask server origin. The proxy forwards `/api/*` server-side, so the browser stays same-origin and no browser CORS exception is needed. When the client accepts gzip, the proxy compresses JSON/text API responses on the wire; payloads, status codes, headers other than `Content-Encoding`/`Vary`/`Content-Length`, and application behavior are unchanged. In Arena previews, never point browser code at `localhost` or `127.0.0.1`.
- Successful endpoints may return the object/array directly or wrap it as `{ "data": <payload> }`.
- Errors should return a non-2xx status and `{ "message": "Human-readable explanation" }` (or `{ "error": "..." }`).
- Timestamps should be ISO 8601. Date-only fields use `YYYY-MM-DD`.
- Currency values are integer Pakistani rupees (PKR); scores are integers from 0–100.
- Enforce authentication, ownership, role permissions, input validation and safe payment handling on the server. Frontend role checks are for UX only.

## Pagination

The collection endpoints `/users`, `/leads`, `/followups`, `/activities`, `/installments/plans`, `/installments`, and `/payments` accept optional 1-based `page` and `pageSize` query parameters. `pageSize` is limited to 1–5,000. If either pagination parameter is present, the response uses this shape:

```json
{
  "items": [{ "id": "..." }],
  "pagination": {
    "page": 1,
    "pageSize": 25,
    "totalItems": 60,
    "totalPages": 3,
    "hasNext": true,
    "hasPrevious": false
  }
}
```

`GET /leads` additionally returns `temperatureCounts` for the user's visible lead scope. If both pagination parameters are omitted, current clients retain the legacy array response. `GET /activities` also retains its legacy `limit` query (1–1,000) for non-paginated requests.

## Authentication and users

### `POST /auth/login`

Request (`rememberMe` is optional and defaults to `true`):

```json
{ "email": "admin@estateiq.com", "password": "Admin@123", "rememberMe": false }
```

Response:

```json
{
  "user": {
    "id": "u_admin",
    "name": "Bilal Ahmed",
    "email": "admin@estateiq.com",
    "role": "admin",
    "phone": "+92 300 1112233",
    "title": "Managing Director"
  },
  "token": "opaque-session-token",
  "expiresAt": "2026-12-03T08:30:00.000Z"
}
```

A remembered session is capped at seven days. With `rememberMe: false`, the token is capped at 12 hours; the frontend stores that session in tab-scoped storage and also enforces the expiry. `POST /auth/register` creates a remembered session.

Session tokens are accepted only in `Authorization`, `X-EstateIQ-Token`, or HttpOnly session cookie; never in a URL query string. `X-EQ-Session` diagnostics are not a token. The bundled frontend does not append session tokens to URLs. `X-EQ-Session` diagnostic header names don’t contain session secrets. Query logging scrubbing remains defense-in-depth.

Login, registration, password recovery, and public inquiries use configurable per-client fixed-window limits. **Login counts failed credentials; successful login clears that client’s failed-attempt bucket; successful logins aren’t added.** Registration + password recovery + public inquiry attempts count per request. Blocked requests return `429` + `Retry-After`. Defaults: login/register 5 per 15 minutes; forgot/reset/inquiry 10 per 15 minutes. Set `ESTATEIQ_AUTH_RATE_LIMIT_WINDOW_SECONDS`, `ESTATEIQ_LOGIN_RATE_LIMIT_ATTEMPTS`, `ESTATEIQ_REGISTER_RATE_LIMIT_ATTEMPTS`, `ESTATEIQ_FORGOT_RATE_LIMIT_ATTEMPTS`, `ESTATEIQ_RESET_RATE_LIMIT_ATTEMPTS`, `ESTATEIQ_INQUIRY_RATE_LIMIT_ATTEMPTS`, `ESTATEIQ_AUTH_RATE_LIMIT_HASH_SECRET`. `RESET_RATE_LIMIT_ATTEMPTS` is also retained for explicit app configuration.

Set `ESTATEIQ_TRUSTED_PROXY_COUNT` **only** when the API is behind that number of trusted proxies replacing `X-Forwarded-For`; never trust client-supplied forwarding headers. Bundled local proxy replaces incoming forwarding address with actual `req.socket.remoteAddress`. Without trusted proxy configuration, direct `request.remote_addr` is used. `devCode` is omitted unless `ESTATEIQ_DEMO_RESET=1` is explicitly enabled for synthetic local/demo recovery.

### `POST /auth/register`

Request: `{ "name": "Ayesha Khan", "email": "ayesha@example.com", "phone": "+92 300 0000000", "password": "..." }`.

Public registration should create a restricted `agent` account only. Admin creation/role assignment must be a separate protected operation if needed.

### `GET /auth/me`

Authenticated current-user response with safe serialized fields. Frontend uses it to refresh cached `role`, `name`, `email`, and profile information; backend authorization always re-reads current server-side user data.

### `GET /bootstrap`

One authenticated shell request returning `user` (same safe fields as `/auth/me`), `unreadCount`, `followupCounts` (`today`, `overdue`), `taskCounts` (`today`, `overdue`, `open`), and `crm`. It synchronizes due reminder, overdue-task, and SLA notifications exactly like `GET /notifications`, while follow-up/task counts use the same pending/due-date rules and agent scope as `GET /followups` and `GET /tasks`. The `crm` object carries the admin-configurable `stages` (and `stageNames`), `tags`, active `campaigns`, the active `sla` policy, and `options` enum lists (`preferredChannels`, `preferredLanguages`, `priorities`, `taskTypes`, `taskStatuses`, `communicationChannels`, `communicationDirections`, `communicationStatuses`, `consentChannels`, `consentStatuses`). The frontend shell calls it once per page instead of separate `/auth/me`, `/notifications`, and bucket requests; `/auth/me` remains available for explicit refreshes and older clients.

### `POST /auth/forgot`

Request `{ "email": "user@example.com" }`. Rate-limited reset-code issuance. No real email delivery is configured in this prototype. Response includes `ok` + `message`. `devCode`, containing the reset secret, is included **only when `ESTATEIQ_DEMO_RESET=1` explicitly enables synthetic local/demo mode**; it is omitted by default. Production recovery requires secure out-of-band delivery, not returning the code to the caller.

### `POST /auth/reset`

Request `{ "email": "user@example.com", "code": "...", "newPassword": "..." }`. Rate-limited verification; codes are single-use, time-limited, hashed at rest; successful reset revokes sessions. `code` is not returned unless explicitly enabled for local/demo mode above.

### `GET /users`

Returns active users as an array or paginated envelope, with at least `id`, `name`, `email`, `role`, `title`, and `active`.

## Leads and ML predictions

### `GET /leads`

Returns lead records as an array or paginated envelope. Optional filters: `q`, `temperature`, `status`, `source`, `propertyType`, `agentId`, `purpose`, plus Phase 1 filters `campaignId`, `priority` (`Low`/`Normal`/`High`/`Urgent`), `doNotContact` (`true`/`false`), and `tagId`; optional `sort`: `newest`, `score`, `score-asc`, or `budget`. The paginated response includes `temperatureCounts` for the user's full visible scope. The lead pipeline UI requests server-filtered pages and exports up to 5,000 matching rows.

### `POST /leads`, `GET /leads/{id}`, `PATCH /leads/{id}`, `DELETE /leads/{id}`

The lead shape used by the UI:

```json
{
  "id": "lead_1001",
  "name": "Ahmed Raza",
  "email": "ahmed@example.com",
  "phone": "+92 300 0000000",
  "source": "Referral",
  "propertyType": "House",
  "propertyTitle": "10 Marla House – Chakwal City",
  "location": "Chakwal City",
  "budgetMin": 18000000,
  "budgetMax": 25000000,
  "purpose": "Buy",
  "timeline": "1-3 Months",
  "status": "Qualified",
  "temperature": "Warm",
  "score": 56,
  "probability": 0.56,
  "factors": [{ "label": "Timeline", "value": "1-3 Months", "impact": 0.75 }],
  "modelVersion": "rf-v1.0",
  "agentId": "u_ayesha",
  "notes": "Client prefers a corner plot.",
  "createdAt": "2026-12-02T08:30:00.000Z",
  "updatedAt": "2026-12-02T08:30:00.000Z",
  "lastContactAt": null,
  "followupsDone": 0,
  "preferredChannel": "WhatsApp",
  "preferredLanguage": "English/Urdu",
  "doNotContact": false,
  "nextAction": "Send brochure",
  "campaignId": "camp_winter",
  "priority": "High",
  "stageEnteredAt": "2026-12-01T10:00:00.000Z",
  "lastOutboundAt": null,
  "lastInboundAt": null
}
```

The server owns `id`, score/prediction values, `createdAt`, and permission checks. `POST /leads` obtains a score from the trained model artifact and returns the persisted lead with that prediction. If the model is missing or inference fails, scoring returns HTTP 503 and no alternate rules-based score is produced. `PATCH /leads/{id}` refreshes the prediction when profile fields change. Admin reassignment transfers linked follow-ups and installment-plan ownership atomically; the former agent loses access while historical activity actors remain unchanged. `DELETE /leads/{id}` returns `409` when the lead has an installment plan/payment history so collection records cannot be erased. A lead created without an explicit `status` — including every public inquiry — lands on the first ACTIVE pipeline stage by position; no code path defaults to a hardcoded stage name. No model retraining or replacement occurs. No real-world accuracy is claimed; retained metrics are held-out results on synthetic data, not evidence of real-market performance.

### `POST /ml/predict`

Used by the live form preview when `apiBaseUrl` is set. The current frontend sends camelCase feature keys:

```json
{
  "source": "Referral",
  "propertyType": "House",
  "budget": 25000000,
  "purpose": "Buy",
  "timeline": "1-3 Months",
  "hasEmail": 1,
  "hasPhone": 1,
  "followupsDone": 0,
  "daysSinceLastContact": null
}
```

Expected response:

```json
{
  "probability": 0.56,
  "score": 56,
  "temperature": "Warm",
  "factors": [],
  "modelVersion": "ml-ensemble-v1.0"
}
```

The probability and 0–100 score come from the trained model artifact. `factors` is empty unless model-faithful explanations are implemented. Temperature is a UI band derived from the model score (Hot ≥ 70, Warm ≥ 40, otherwise Cold). If the artifact is unavailable or inference fails, this endpoint returns HTTP 503 with `code: "model_unavailable"`; it never substitutes a hand-written score. Mock mode does not generate scores.

## Follow-ups and activities

- `GET /followups` — list reminders; optional filters: `status`, `leadId`, `agentId`, `bucket` (`overdue`, `today`, `upcoming`, `completed`); supports pagination.
- `POST /followups` — `{ "leadId": "...", "agentId": "...", "type": "Call", "dueAt": "2026-12-03T05:00:00.000Z", "notes": "Confirm site visit" }`. The assigned agent must be the lead's current owner; a transfer updates linked follow-up ownership.
- `PATCH /followups/{id}` — update `type`, `dueAt`, and/or `notes` for an open reminder.
- `PATCH /followups/{id}/complete` — `{ "outcome": "Site visit confirmed", "notes": "Bring floor plan", "customerResponse": "Interested" }`; mark completed, save customer response, and update the lead's last-contact/follow-up features. `customerResponse` may be blank, Interested, Not Interested, Pending Response, Requested Alternatives, Requested Callback, Site Visit Scheduled, No Match, Property Unavailable, or Information Only. The complete response is retained on `followups.customerResponse`. A nonblank response also updates `leads.outcome`; it does not silently change pipeline `leads.status`. Explicit response-to-disposition mapping: Interested→Interested; Not Interested→Not Interested; Pending Response→Pending Response; Requested Alternatives→Pending Response; Requested Callback→Pending Response; Site Visit Scheduled→Interested; No Match→No Match; Property Unavailable→Property Unavailable; Information Only→Information Only. Blank leaves existing disposition unchanged. Rendered completed rows show customer response and lead disposition.
- `GET /activities` — recent CRM events; optional `leadId`, `agentId`, and `limit` query parameters; supports pagination.

A follow-up record uses `id`, `leadId`, `agentId`, `type`, `dueAt`, `status` (`Pending` or `Completed`), `completedAt`, `outcome`, `customerResponse`, `notes`, and `createdAt`.

## Phase 1 CRM foundation (schema version 2)

Phase 1 adds CRM foundation: manual communication logging, message drafts, consent/do-not-contact, general tasks, tags, campaigns, configurable pipeline stages, stored-but-not-executed automation rules, and SLA policies. Phase 1 itself never sends anything — statuses entered by hand are manual markers. Phase 2 (next section) added real provider sending for `Draft` records behind the same consent/DNC gates; AI replies, AI calling, and automation execution belong to Phases 3–5 — the planned endpoints and schema deltas for those phases are documented in `docs/ROADMAP.md`.

### Pipeline settings (admin)

- `GET /pipeline/stages` — active stages ordered by `position`; `?includeInactive=1` includes deactivated stages. Each stage: `id`, `name`, `position`, `color`, `isWon`, `isLost`, `isActive`, timestamps.
- `POST /pipeline/stages` (admin) — `{ "name": "...", "position": 4, "color": "#4d8de8", "isWon": false, "isLost": false, "isActive": true }`. Stage names are unique (case-insensitive) and become valid `leads.status` values. `position` is clamped to `total+1` and inserts into the list, shifting later stages down so positions stay unique.
- `PATCH /pipeline/stages/{id}` (admin) — rename/move/re-color/deactivate. Renaming a stage updates `leads.status` for every lead in it. Moving a stage repositions its neighbours so positions stay unique. Deactivation is rejected (409) while leads remain in the stage, and also when it is the last ACTIVE stage — the pipeline always keeps at least one active stage.
- `DELETE /pipeline/stages/{id}` (admin) — rejected (409) while leads remain in the stage, if it is the last stage, or if it is the last ACTIVE stage.
- `POST /pipeline/stages/reorder` (admin) — `{ "order": ["stage_id", ...] }` must contain every stage id exactly once; rewrites `position` 1..n.

### General tasks (separate from follow-ups)

- `GET /tasks` — agent-scoped by default (admins see all); optional filters `leadId`, `agentId` (admin), `status` (`Pending`, `InProgress`, `Completed`, `Cancelled`, `Overdue`), `priority`, `type`, `q`; supports pagination.
- `POST /tasks` — `{ "leadId", "title", "dueAt", "type", "priority", "notes", "status" }`; the task inherits the lead's owner. Creating with `status=Completed` stamps `completedAt` immediately and records a `task_completed` activity. **`dueAt` is required** (`tasks.due_at` is `NOT NULL` — a missing or invalid value returns 400); a partial `PATCH` without `dueAt` keeps the stored value. Types: `Call`, `WhatsApp`, `SMS`, `Email`, `Meeting`, `Site Visit`, `Document`, `Escalation`, `General`.
- `PATCH /tasks/{id}` — update fields; setting `status=Completed` stamps `completedAt`.
- `PATCH /tasks/{id}/complete` — convenience completion.
- `DELETE /tasks/{id}` — owner or admin.

Task shape: `id`, `leadId`, `agentId`, `title`, `type`, `priority`, `status`, `dueAt`, `completedAt`, `notes`, `createdAt`, `updatedAt`. Overdue open tasks generate `task_due_*` notifications, and (with the active SLA policy's `escalateToAdmin`) `task_escal_*` admin escalations.

### Communications (manual logging + drafts)

- `GET /leads/{leadId}/communications` — newest-first timeline of communication records.
- `POST /leads/{leadId}/communications` — `{ "channel", "direction", "status", "subject", "body", "outcome", "occurredAt" }`. Channels: `Call`, `WhatsApp`, `SMS`, `Email`, `Meeting`, `Note`. Directions: `Outbound`, `Inbound`, `Internal`. Statuses: `Logged`, `Draft`, `Queued` (set only by the Phase 2 send flow), `Sent`, `Delivered`, `Read`, `Failed`, `Received`. Every communication payload also carries the Phase 2 delivery fields `provider`, `providerMessageId` and `queuedAt` (empty until a draft is actually sent).
- `PATCH /communications/{id}` and `DELETE /communications/{id}` — owner or admin.

Business rules enforced by the API:

1. **DNC block:** if the lead has `doNotContact`, new outbound records on `Call`/`WhatsApp`/`SMS`/`Email` (including `Draft`) are rejected with 403. Inbound and `Note`/`Internal` records remain allowed so history stays complete.
2. **Consent gate:** marking an outbound record on `WhatsApp`/`SMS`/`Email`/`Call` as `Sent`/`Delivered`/`Read` requires the latest recorded consent for that channel to be `Granted`, otherwise 403.
3. Status/direction consistency: only outbound records can be `Draft`/`Sent`/`Delivered`/`Read`; only inbound records can be `Received`.

Contact clocks are rebuilt from history on every create, edit and delete: qualifying OUTBOUND records (`Logged`, `Sent`, `Delivered`, `Read`) plus completed follow-ups stamp `leads.last_outbound_at`, inbound records stamp `last_inbound_at`, and `last_contact_at` is the later of the two. `Draft` and `Failed` records never move any clock (a draft must not suppress the SLA first-response breach), and a NULL clock means no qualifying contact yet.

### Consent / do-not-contact

- `GET /leads/{leadId}/consents` — consent history, newest first: `id`, `leadId`, `channel`, `status`, `source`, `recordedBy`, `recordedAt`, `notes`.
- `POST /leads/{leadId}/consents` — `{ "channel", "status", "source", "notes" }`. Channels: `WhatsApp`, `SMS`, `Email`, `Call`. Statuses: `Granted`, `Denied`, `OptedOut`, `Unknown`. `OptedOut`/`Denied` sets the lead's `doNotContact` flag; a fresh `Granted` clears it. Every record writes an activity entry.

Lead profile fields added in Phase 1 (on every lead payload): `preferredChannel`, `preferredLanguage`, `doNotContact`, `nextAction`, `campaignId`, `priority`, `stageEnteredAt`, `lastOutboundAt`, `lastInboundAt`. `PATCH /leads/{id}` validates `status` against active pipeline stages, `priority` against the four priorities, and `campaignId` against existing campaigns; a stage change re-stamps `stageEnteredAt`.

### Tags

- `GET /tags` — all tags (`id`, `name`, `color`, `createdBy`, `createdAt`).
- `POST /tags` — create (any authenticated user; unique name, case-insensitive).
- `DELETE /tags/{id}` (admin) — cascades `lead_tags`.
- `GET /leads/{leadId}/tags` — tags attached to a lead.
- `POST /leads/{leadId}/tags` — `{ "tagId" }` attach (idempotent); returns the lead's tags.
- `DELETE /leads/{leadId}/tags/{tagId}` — detach; returns the lead's tags.

### Campaigns

- `GET /campaigns` — optional `status` filter; each campaign includes `leadCount`.
- `POST /campaigns` (admin) — `{ "name", "source", "status", "notes" }`.
- `PATCH /campaigns/{id}` (admin) — update name/status/notes. Assign leads via `PATCH /leads/{id}` with `campaignId`.

### Automation rules & runs (stored, never executed)

- `GET /automation/rules` (admin), `POST /automation/rules` (admin), `PATCH /automation/rules/{id}` (admin). Rule: `id`, `name`, `triggerType`, `condition` (object), `action` (object, required), `isActive`, timestamps, and `executionEnabled` which is always `false` in Phase 1.
- `GET /automation/runs` (admin) — audit records (`?leadId=`, `?ruleId=`); the table exists and stays empty until execution ships in a later phase.

Starter rules seeded on migration (all inactive): new-lead first-contact task, high-score welcome draft, no-response follow-up, opt-out→DNC.

### SLA policies

- `GET /sla/policies` — `id`, `name`, `firstResponseHours`, `followupOverdueHours`, `escalateToAdmin`, `isActive`, timestamps. One active policy drives notification rules.
- `POST /sla/policies` (admin), `PATCH /sla/policies/{id}` (admin) — unique name; hours 1–720.

SLA evaluation runs during `GET /bootstrap`/`GET /notifications` synchronization: (1) leads with no outbound contact since `stage_entered_at` beyond `firstResponseHours` raise a `sla_first_*` notification for the owner (plus `sla_first_*_a{admin}` escalations when `escalateToAdmin`); (2) tasks overdue beyond `followupOverdueHours` raise `task_escal_*` admin notifications. Notification ids are deterministic, so repeats never duplicate them, and resolved breaches are retired automatically.

## Phase 2 — Provider sending (schema version 3)

Phase 2 makes drafts real: an operator sends a reviewed `Draft` through a channel adapter, provider webhooks report delivery and inbound messages, and STOP/UNSUBSCRIBE keywords record an opt-out. Nothing sends automatically — automation execution remains Phase 5.

### `POST /communications/{id}/send` (owner or admin)

Hand an outbound `Draft` on `WhatsApp`/`SMS`/`Email` to the configured provider. Re-checks the Phase 1 gates at the send site, then drives the state machine:

1. **`Draft → Queued`** — gates pass, `queued_at` is stamped and committed (a crash mid-send leaves an honest, visible `Queued` record; edit it back to `Draft` to retry).
2. **Adapter call** (outside the transaction — no network I/O under `BEGIN IMMEDIATE`).
3. **`Queued → Sent`** — stores `provider` + `providerMessageId`, moves `occurredAt` to the real contact moment, writes a `communication_sent` activity and rebuilds the contact clocks. **`Queued → Failed`** on a provider error — the record is persisted with `provider`/`queuedAt`, a `communication_send_failed` activity is written, and the endpoint returns 502.

Errors: `400` (not outbound / not a sendable channel / no phone or email on file), `403` (DNC set, or latest per-channel consent not `Granted`), `404` (not found or not visible), `409` (not a `Draft` — already sent, failed, etc.). `Call` sending is explicitly reserved for Phase 4. Success returns the updated communication (200).

### `POST /webhooks/provider` (public; signature-verified)

No session auth — instead every request must carry `X-EstateIQ-Signature: sha256=<hex>` computed as HMAC-SHA256 over the **raw request body** with the secret from `ESTATEIQ_WEBHOOK_SECRET` (config `PROVIDER_WEBHOOK_SECRET`). Missing secret → `503` (fail closed); bad signature → `401`; unknown `providerMessageId` → `404`; unknown `event` → `400`.

Events:

- `{ "event": "delivered" | "failed", "providerMessageId": "..." }` — moves a `Queued`/`Sent` communication to `Delivered`/`Failed` and writes a `communication_delivered` / `communication_failed` activity. Idempotent: a repeat callback for an already-settled message is a no-op `200`.
- `{ "event": "inbound", "channel": "WhatsApp|SMS|Email|Call", "from": "+92 300 …", "body": "…", "providerMessageId": "…", "subject"?, "provider"?, "occurredAt"?, "leadId"? }` — matches a lead by explicit `leadId`, then email (case-insensitive), then phone (normalized: spaces/dashes/parens/dots/`+` ignored, ≥7 digits). On a match it creates an `Inbound`/`Received` communication (agent `null`), rebuilds the contact clocks and writes a `communication_logged` activity → `201`. No match → `202 { "processed": false }` (the provider is not told whether the lead exists).

**Opt-out keywords:** an inbound body of exactly `STOP` or `UNSUBSCRIBE` (case-insensitive, surrounding punctuation ignored) additionally records an `OptedOut` consent with `source: "Provider webhook"` and flips the lead's `doNotContact` flag — the same semantics as `POST /leads/{id}/consents`, so every subsequent outbound draft/send is blocked with `403`.

### `GET /channels/status` (any authenticated user)

Read-only provider indicator for pipeline settings — never exposes credentials:

```json
{ "channels": { "WhatsApp": { "provider": "mock", "live": false }, "SMS": { "provider": "mock", "live": false },
                "Email": { "provider": "mock", "live": false } }, "webhook": { "configured": true } }
```

`live: false` means the adapter fell back to the deterministic mock (`provider: "mock"`), which is what tests and keyless demos use. Live adapters activate from env-only credentials: `ESTATEIQ_TWILIO_ACCOUNT_SID` / `ESTATEIQ_TWILIO_AUTH_TOKEN` / `ESTATEIQ_TWILIO_FROM` for WhatsApp+SMS, `ESTATEIQ_SMTP_HOST` (plus optional `ESTATEIQ_SMTP_PORT`/`ESTATEIQ_SMTP_USER`/`ESTATEIQ_SMTP_PASSWORD`/`ESTATEIQ_SMTP_FROM`) for Email.

Compliance summary: nothing leaves the building without `Granted` consent and `do_not_contact = 0`, both re-checked inside the send transaction; every send/failure/delivery/inbound is an activity row plus a communication row (audit complete). The mock adapter's provider id is deterministic (`mock-{communicationId}`) so tests can build webhook payloads without credentials.

## Property inventory, matching and Booking

### `GET /properties`, `POST /properties`, `GET /properties/{id}`, `PATCH /properties/{id}`, `DELETE /properties/{id}`

Property fields: `id`, `propertyTitle`, `location`, `propertyType`, `purpose`, `price`, `size`, `sizeUnit`, `bedrooms`, `features`, `status`, `imageUrl`, `createdAt`, `updatedAt`. `status` is `Available`, `Reserved`, or `Sold`. Optional filters: `q`, `status`, `propertyType`, `purpose`. Create/edit/delete is admin-only; delete is rejected for properties linked to a deal or payment. `imageUrl` stores an image link/path; binary image upload is not included. Property type includes `Apartment`, `Flat`, `House`, `Villa`, `Plot`, `Commercial`. `sizeUnit` is `sqft`, `sqm`, `marla`, `kanal`, or `acre` (unit conversion between lead and property sizes is not inferred).

Lead requirements added: `requiredSize`, `requiredBedrooms`, `financingReadiness`, `preferredContactTime`, `outcome`. `outcome` can be `Information Only`, `Pending Response`, `Interested`, `Not Interested`, `No Match`, `Property Unavailable`, or blank. Pipeline `Booking` is also supported.

### `GET /matching-summary`

Dashboard aggregation for up to 50 visible leads. Returns `exact_match`, `alternatives`, `no_match`, `error` counts in **one request + one transaction**. Available inventory is read once + shared; agent scope applies; `property_matches` snapshots are preserved. No model change.

### `GET /leads/{leadId}/matches`, `POST /leads/{leadId}/matches/refresh`

Returns `status` (`exact_match`, `alternatives`, or `no_match`), `items`, `alternatives`, `matches`, `message`. Optional `limit` 1–50. Only `Available` properties are considered. Ranking uses `matchScore` (0–100), separate from AI conversion `score`. Components: location 30 + budget 30 + type 20 + optional size/bedrooms 20, renormalized when size requirements are absent. `matchingReasons`, `unmetRequirements`, `matchType`, `property`, `propertyTitle`, and `propertyId`. Results are persisted in `property_matches`. The existing trained conversion model is unchanged. `Flat` and `Apartment` are distinct matching types; real zero prices are valid; invalid, negative, missing, or non-finite prices cannot earn budget points. A rendered request failure uses client-side `matching.status='error'`, `Matching unavailable`, rather than `no_match`. For conversion scoring only, existing `Flat` leads explicitly map to the trained `Apartment` category; no retraining occurs. Purpose is not currently a matching weight; unit conversion is not inferred.

### `POST /leads/{leadId}/matches/{propertyId}/select`, `POST /deals`

Creates one **Booking** per lead for an available property. `POST /deals` takes `leadId`, `propertyId`, `agreedPrice`, `bookingAmount`, `notes`. The shorter match-select route accepts `agreedPrice`, `bookingAmount`, `notes`. `agreedPrice`, `bookingAmount`, `id`, `stage`, timestamps. Booking advances the lead to the lead-pipeline stage that maps from the Deal stage (exact active stage name; otherwise `Closed Won`/`Closed Lost` fall back to the active won/lost-marked stage; if nothing matches the lead's stage is left untouched), and sets property `Reserved`. Conflicting deals for a lead/property are rejected.

### `GET /deals`, `PATCH /deals/{id}`

Admins see all; agents see their owned deals. Update `stage`, `agreedPrice`, `bookingAmount`, `notes`. `stage` is `Negotiation`, `Booking`, `Closed Won`, or `Closed Lost`. `Closed Won` marks property `Sold`; `Closed Lost` releases property when no other active deal remains. `Negotiation`, `Booking`, `Closed Won`, `Closed Lost`, conflicting property ownership, invalid-stage atomic rollback, and concurrent updates are checked transactionally. Lead `status`, Deal `stage`, and property `status` stay synchronized through the same Deal-stage → lead-pipeline mapping (exact active name, won/lost fallback, else skip the lead write — a renamed pipeline never receives a foreign status value); invalid Lead stages on a Deal are rejected and rolled back. A Deal-only lead can be removed only when no financial plan/payment history exists; removing its last active Deal releases property when no other active Deal remains. Ownership transfers update `deal.agentId`; historical activity remains intact. Deal `agreedPrice`, `bookingAmount`, and notes can be created and edited; `bookingAmount` cannot exceed `agreedPrice`. They are PKR whole-number Deal fields, not automatic payments, and are not automatically converted into payment-plan or installment amounts. `Flat`, `Booking`, property/deal/payment linkage, and relative `imageUrl` / existing image paths remain supported.

## Public inquiries

### `POST /inquiries` (public; no agent registration)

Requires `name`, contact (`phone` or `email`), `location`, `propertyType`, `budgetMax`, `consent`. Optional `budgetMin`, `propertyTitle`, `purpose`, `timeline`, `requiredSize`, `requiredBedrooms`, `financingReadiness`, `preferredContactTime`, `notes`. `source` is `Website`; `outcome=Pending Response`; the lead's `status` defaults to the first ACTIVE pipeline stage by position. Honeypot `websiteUrl` or `companyWebsite`. Rate-limited with `INQUIRY_RATE_LIMIT_ATTEMPTS`. Assigns first active agent (or admin fallback); creates no customer/agent account.

## Team management (admin)

- `GET /team` — list active + inactive users.
- `POST /team` — `name`, `email`, `password`, `role`, `phone`, `title`, `active`. Role `admin` or `agent`.
- `PATCH /team/{id}` — update `name`, `email`, `phone`, `title`, `role`, `active`, `newPassword`. Admin-generated password reset. At least one active admin remains. Deactivation revokes sessions. Duplicate emails rejected. Password hashes, plaintext passwords, and `newPassword` are never returned. Mock applies matching basic validation, duplicate/role/active checks, password reset checks, last-active-admin protection, session revocation, current-role reload, sanitized output, and per-user scope for development tests; it does not encrypt persisted synthetic demo data or replace Live server authorization.

## Notifications

- `GET /notifications` — `items`, `notifications`, `unreadCount`. Due/overdue follow-ups, due/overdue payments, `inquiry`, `deal`, `payment`, `followup`, `custom`. Per-user read state. Retrieving notifications synchronizes active reminders and marks generated reminders `followup_due_*` / `payment_due_*` read once no longer active; completed, paid, rescheduled, or otherwise inactive reminders are not left as stale unread alerts. Mock and Live both implement this cleanup.
- `POST /notifications` — `title`, `body`, `leadId`.
- `PATCH /notifications/{id}/read`
- `POST /notifications/read-all`
- Deal activity types include `deal_created`, `deal_updated`, and `deal_won` where emitted; in-app `deal` notices accompany Booking creation, stage changes, and updates. `payment_received` payment activity is accompanied by a `payment` in-app notice for received payments. Mock `activity`, `notify`, `recordPayment`, `createDeal`, `updateDeal`, `updateLead`, `submitInquiry`, and Live equivalents preserve matching event/notification parity where implemented; no event claims external delivery.
- In-app only; no external email/SMS/WhatsApp provider. Mock and Live expose the same response shapes, but **Mock browser storage is not a security boundary**; Live Flask + SQLite authorization checks are authoritative.

## Installments and payments

- `GET /installments/plans` — list plans with `id`, `leadId`, `agentId`, `propertyTitle`, `totalAmount`, `downPayment`, `installmentsCount`, `frequency`, `startDate`, and `status`; supports pagination.
- `POST /installments/plans` — `{ "leadId": "...", "totalAmount": 25000000, "downPayment": 6000000, "installmentsCount": 12, "frequency": "Monthly", "startDate": "2027-01-15" }`. Create the plan and its pending installment schedule in one transaction; allow only leads in `Qualified`, `Site Visit`, `Negotiation`, `Booking`, or `Closed Won`; reject a duplicate plan for the same lead. If a Deal exists, link `propertyId`, `dealId`, and use the selected property title.
- `GET /installments?planId={id}` — list installment rows with `id`, `planId`, `number` (0 = down payment), `dueDate`, `amount`, `paidAmount`, `status`, and `paidDate`; supports pagination.
- `GET /payments` — list transaction rows with `id`, `installmentId`, `planId`, `leadId`, `propertyId`, `dealId`, `amount`, `date`, `method`, `reference`, and `receiptNo`; supports pagination. The Payments UI retrieves up to 5,000 matching transactions and paginates them locally; CSV export uses the returned history.
- `POST /payments` — `{ "installmentId": "...", "amount": 250000, "method": "Bank Transfer", "reference": "TXN-123456" }`. Require an `Idempotency-Key` header (1–128 letters, numbers, dots, underscores, colons, or hyphens). Validate the outstanding balance and record a unique receipt number server-side; partial payments are supported. A new request returns `201`; a retry with the same key and equivalent payload returns the original response with `200` and `Idempotent-Replay: true`. Reusing a key with different payment details returns `409`.

## Analytics and demo utilities

- `GET /ml/metrics` — returns model algorithm/version, training/test row counts, `accuracy`, `precision`, `recall`, `f1`, `rocAuc`, `trainedAt`, `evaluated`, and optional `featureImportance` array. Metric values are fractions from 0 to 1. The current rule baseline responds with `evaluated: false`, zero row counts, null metrics and no feature-importance ranking; it does **not** claim to be a trained model.
- `POST /demo/reset` — local development only. It requires an authenticated admin and is disabled unless `ESTATEIQ_DEMO_RESET=1` is set. Never enable this in a deployed service.
- `GET /health` is available at `/api/health` and reports service/database status; it does not require authentication.

The dashboard and analytics pages currently aggregate lead data in the browser. A future version can replace those calculations with dedicated summary endpoints without changing the visible page contract.

## Implemented backend security and storage notes

- SQLite persists locally at `backend/instance/estateiq.sqlite3` by default; set `ESTATEIQ_DATABASE` to override the path. The Node dev server serves only the allowlisted root pages plus `assets/` and `pages/`; backend source, databases, hidden files, and repository files return `404`.
- Payment retry keys and their original response are persisted transactionally per authenticated user in `payment_idempotency`; do not remove that store independently of payment records.
- Passwords are stored as salted PBKDF2-HMAC-SHA256 hashes. Login returns a random bearer token; only its SHA-256 hash is stored in the `sessions` table. Remembered sessions are capped at seven days; tab-only sessions are capped at 12 hours.
- Agent requests are scoped to the signed-in agent's records at the API layer. Admin-only assignment and role changes are enforced server-side; public registration always creates an agent.
- Login/registration throttling is SQLite-backed and configurable with `ESTATEIQ_AUTH_RATE_LIMIT_WINDOW_SECONDS`, `ESTATEIQ_LOGIN_RATE_LIMIT_ATTEMPTS`, and `ESTATEIQ_REGISTER_RATE_LIMIT_ATTEMPTS`. Set `ESTATEIQ_AUTH_RATE_LIMIT_HASH_SECRET` to an installation-specific value for client-address pseudonymization. Reverse-proxy deployments need trusted proxy configuration.
- Plan generation and payment recording use SQLite foreign keys and unique receipt numbers. Partial payments are accepted only up to the remaining installment balance.
- Frontend CSV generation is capped at 5,000 data rows per download and tells the user when the result is truncated. Large data workflows should use paginated API calls.
- `backend/requirements.txt` includes `tzdata` for Windows installations where `zoneinfo` cannot find the operating-system timezone database.
- The default development credentials are intentionally seeded for the FYP demo. Change/remove them and use a production WSGI server, HTTPS, secure browser session handling, backups, monitoring, and deployment-specific security controls before public deployment.
