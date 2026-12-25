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

The CRM includes manual logging, drafts, channel consent, tasks, campaigns, tags, configurable stages, SLA policies and stored automation rules. Phase 2 adds reviewed sending and delivery callbacks. See [ROADMAP.md](ROADMAP.md) for provider setup.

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

### Communications and reviewed sending

- `GET /leads/{leadId}/communications` — newest-first timeline of communication records.
- `POST /leads/{leadId}/communications` — `{ "channel", "direction", "status", "subject", "body", "outcome", "occurredAt" }`. Channels: `Call`, `WhatsApp`, `SMS`, `Email`, `Meeting`, `Note`. Directions: `Outbound`, `Inbound`, `Internal`. Statuses: `Logged`, `Draft`, `Sent`, `Delivered`, `Read`, `Failed`, `Received`.
- `PATCH /communications/{id}` and `DELETE /communications/{id}` — owner or admin.

Business rules enforced by the API:

1. **DNC block:** if the lead has `doNotContact`, new outbound records on `Call`/`WhatsApp`/`SMS`/`Email` (including `Draft`) are rejected with 403. Inbound and `Note`/`Internal` records remain allowed so history stays complete.
2. **Consent gate:** marking an outbound record on `WhatsApp`/`SMS`/`Email`/`Call` as `Sent`/`Delivered`/`Read` requires the latest recorded consent for that channel to be `Granted`, otherwise 403.
3. Status/direction consistency: only outbound records can be `Draft`/`Sent`/`Delivered`/`Read`; only inbound records can be `Received`.

Contact clocks are rebuilt from history on every create, edit and delete: qualifying OUTBOUND records (`Logged`, `Sent`, `Delivered`, `Read`) plus completed follow-ups stamp `leads.last_outbound_at`, inbound records stamp `last_inbound_at`, and `last_contact_at` is the later of the two. `Draft` and `Failed` records never move any clock (a draft must not suppress the SLA first-response breach), and a NULL clock means no qualifying contact yet.

### Phase 2 provider API

`GET /bootstrap` returns `crm.messaging`, a map of configured channels to provider names. Communication responses include `provider`, `providerMessageId` and `queuedAt`. Provider records are read-only. Manual logging remains available.

`POST /communications/{id}/send` requires an authenticated owner or administrator, an outbound draft with a valid recipient and body, current Granted channel consent and no contact block. The browser sends `{"updatedAt":"…","recipient":"…","provider":"twilio"}` to detect changes since review. The API also accepts an empty body for direct callers. Success returns the updated record. A repeated send or stale review returns 409, missing consent or a contact block returns 403, an unavailable channel returns 503 and provider failure returns 502. The server claims a draft once before contacting the provider.

`POST /webhooks/provider` accepts Twilio form posts verified using `X-Twilio-Signature` and the configured public URL. For a trusted relay, send JSON with `X-EstateIQ-Timestamp` (Unix seconds, within five minutes) and `X-EstateIQ-Signature` (lowercase hex HMAC-SHA256 of timestamp, a literal period and the exact raw request bytes, using `ESTATEIQ_WEBHOOK_SECRET`). Invalid signatures return 403.

- Delivery event example — `{"provider":"smtp","providerMessageId":"<comm_123@example.org>","status":"Delivered"}`. Use `Failed` for a bounce. A callback arriving before acceptance can also supply `communicationId`.
- Inbound example — `{"provider":"smtp","providerMessageId":"<reply@example.org>","channel":"Email","status":"Received","sender":"lead@example.org","body":"UNSUBSCRIBE"}`. The sender must match exactly one lead. A unique provider and message ID identifies each message. Repeated callbacks are idempotent. STOP and UNSUBSCRIBE are case-insensitive after trimming whitespace and record OptedOut in the same transaction.

### Phase 3 reply suggestions

`POST /leads/{leadId}/communications/{id}/suggest-reply` accepts an empty JSON object from the lead owner or administrator. The selected record must be an inbound SMS, WhatsApp message or email with a subject or body. The response contains editable plain text, the source and the original channel.

```json
{"text":"Which day and time would suit you for a viewing?","source":"template","channel":"Email"}
```

The source is `ai` when the provider returns a reply and `template` when the key is absent. A successful request writes one `ai_reply_suggested` activity. The agent can save edited text through the existing communication endpoint with `direction: Outbound` and `status: Draft`. Sending remains a separate action.

Invalid message types return 400, a contact block returns 403, inaccessible or mismatched records return 404, a changed conversation returns 409 and a provider failure returns 503. The API rechecks ownership and the contact block before recording the suggestion.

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

- `GET /automation/rules` (admin), `POST /automation/rules` (admin), `PATCH /automation/rules/{id}` (admin). Rule: `id`, `name`, `triggerType`, `condition` (object), `action` (object, required), `isActive`, timestamps, and `engineEnabled`, `executionEnabled`, `blockedReason`, `lastRun`. The server switch and rule must both be active and the configuration supported.
- `POST /automation/rules/{id}/dry-run` (admin) accepts `{}` for all leads or `{"leadId":"..."}` for one. Returns `matched`, `skipped`, `reasons`, `action` and `executionEnabled`. No actions or audit writes.
- `POST /automation/check-due` (admin) evaluates active timers now. Returns `executed` and `failed` counts, or 409 if disabled. Repeated checks skip previously processed incidents.
- Timer configuration supports `no_response` with condition `{"hours":48}` and action `{"action":"create_followup","type":"Call","dueHours":24}`, or `sla_breach` with `{"action":"notify"}`. Both accept optional stage and minimum-score filters. Wait and deadline values are integer hours from 1 through 8760. SLA previews count incidents, so a lead may have multiple matches.
- `GET /automation/runs` (admin) — audit records (`?leadId=`, `?ruleId=`). Active rule evaluations record Executed, Skipped or Failed.

Starter rules seeded on migration (all inactive): new-lead first-contact task, high-score welcome draft, no-response follow-up, opt-out→DNC.

### SLA policies

- `GET /sla/policies` — `id`, `name`, `firstResponseHours`, `followupOverdueHours`, `escalateToAdmin`, `isActive`, timestamps. One active policy drives notification rules.
- `POST /sla/policies` (admin), `PATCH /sla/policies/{id}` (admin) — unique name; hours 1–720.

SLA evaluation runs during `GET /bootstrap`/`GET /notifications` synchronization: (1) leads with no outbound contact since `stage_entered_at` beyond `firstResponseHours` raise a `sla_first_*` notification for the owner (plus `sla_first_*_a{admin}` escalations when `escalateToAdmin`); (2) tasks overdue beyond `followupOverdueHours` raise `task_escal_*` admin notifications. Notification ids are deterministic, so repeats never duplicate them, and resolved breaches are retired automatically.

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

## Supervised message reviews

- `GET /api/work-queue` returns pending reviews for visible, open leads without a contact block.
- `GET /api/leads/{id}/intelligence` includes reviewed messages and their source text.
- `POST /api/leads/{id}/intelligence/{messageId}` accepts `{"revision":1,"decision":"approved"}` or `dismissed`. Approval creates an assigned internal task. The response includes the decision and taskId. Stale or repeated decisions return 409. Closed and blocked leads return 403.

- `GET /api/work-queue/metrics` returns approved and dismissed totals within the current ownership scope. `GET /api/work-queue/runs` returns the last 100 processing attempts for admins.
- `GET /api/leads/{id}/facts` lists active and prior confirmed details. `POST` accepts field, value, previous (current fact ID), and optional source and revision. An empty value retires the current detail.
- `GET /api/leads/{id}/intelligence/properties` returns up to three available listings with price and exact-match status.
- The review endpoint also accepts `decision: snoozed` for 24 hours. Approval accepts action `task`, `escalation`, `draft` with body, or `followup` with a future ISO dueAt. The server derives ownership and the message channel from the current record.

## Property sources and site visits

- `GET /api/properties/{id}/excerpts?q=...` searches approved source names and text. Admins can POST source and text or DELETE an excerpt by appending its ID. Intelligence property results include excerpts, listing ID, location and updatedAt.
- `GET /api/leads/{id}/availability?startsAt=...&minutes=60` returns available. Pass exclude with the current visit ID for rescheduling.
- `GET /api/leads/{id}/appointments` lists visits. POST startsAt, minutes and optional propertyId. PATCH an individual visit with revision and a new interval or status Cancelled or Completed. Completion requires outcome. Conflicts and stale revisions return 409.
- `GET /api/agent-blocks` lists personal blocks. POST startsAt and minutes or DELETE by block ID.
- `GET /api/work-queue/evaluation` returns the admin-only labeled regression results. Metrics include acceptanceRate as a percentage or null when there are no decisions.

## Call simulation

- `GET /api/leads/{id}/calls` lists simulations. POST mode simulation, requestId, purpose (Viewing, Qualification or Follow-up), language (English, Urdu or Roman Urdu) and evidence. Repeating the same request returns the original session.
- `POST /api/leads/{id}/calls/{callId}/turn` accepts revision and action. Use answer to confirm identity and permission, then reply with text. Other actions include busy, no_answer, voicemail, wrong_person, stop, decline, human, callback and end. Permission changes terminate the session.
- `POST /api/leads/{id}/calls/{callId}/review` accepts revision, summary and optional createTask. Stale submissions return 409. Follow-up is blocked after a simulated opt-out, refusal, wrong recipient or permission change.

## Twilio Voice

- `GET /api/leads/{id}/voice` returns the signed-in user's number, an availability reason and call history. `POST` accepts requestId, agentPhone and leadPhone. The server verifies both preview values against current records. Only the assigned agent can initiate a call. Repeated requests reuse the original call. An active call blocks concurrent requests for the same lead or agent.
- `POST /api/webhooks/voice/{callId}/{event}` accepts signed Twilio form submissions. Events are answer, confirm, status, child and result. The confirmation step rechecks permission before returning Dial instructions. An ambiguous REST response returns 202 with status Unconfirmed.

## Controlled automatic messaging (Phase 5.3, schema v12)

All endpoints below require an authenticated administrator (`403` for agents). Automatic sending stays off unless `ESTATEIQ_AUTOMATION_ENABLED=1`, `ESTATEIQ_AUTO_MESSAGING_ENABLED=1`, and the DB kill switch is off (`killSwitch: false`). Defaults on startup: `killSwitch: true`, `mode: "approval"`.

- `GET /api/automation/messaging/settings` / `PATCH /api/automation/messaging/settings` — read or update `killSwitch`, `mode` (`approval` or `automatic`), `quietStartHour` (0–23), `quietEndHour` (0–23), `timezone` (IANA), `dailyLimit`, and `perLeadDailyLimit`. Returns server flags, quiet-hours status, today's usage, and `allowedVariables`.
- `GET /api/automation/messaging/templates`, `POST /api/automation/messaging/templates`, `PATCH /api/automation/messaging/templates/{id}`, `DELETE /api/automation/messaging/templates/{id}` — manage outbound templates (`WhatsApp`, `SMS`, `Email`) with strict variable allowlist (`{{name}}`, `{{location}}`, `{{property_type}}`, `{{property_title}}`, `{{budget}}`, `{{agent_name}}`, `{{agent_phone}}`, `{{status}}`). Unknown or malformed placeholders return `400`. Deleting a template referenced by an active rule returns `409`.
- `GET /api/automation/messaging/queue?status=&leadId=&channel=` — list queued, deferred, pending-approval, processing, sent, cancelled, failed and needs-reconciliation items (max 200).
- `POST /api/automation/messaging/queue/process` — trigger one atomic worker pass (reusing Phase 2 `prepare_send` / `set_status` / provider adapters). Returns `409` if the kill switch is active or server flags are off.
- `POST /api/automation/messaging/queue/{id}/approve` — approve a `PendingApproval` item (re-checks kill switch, DNC, closed stage and channel consent; optional `sendNow` defaults to `true`).
- `POST /api/automation/messaging/queue/{id}/cancel` — cancel a `PendingApproval`, `Queued` or `Deferred` item.
- `POST /api/automation/messaging/queue/{id}/reconcile` — resolve a `NeedsReconciliation` item (`resolution`: `auto`, `sent` with optional `providerMessageId`, `failed`, or `requeue` requiring `confirmedNotDelivered: true`). Delayed signed provider webhooks also auto-resolve `NeedsReconciliation` items.
- Automation rules accept `action: { "action": "send_message", "channel": "WhatsApp|SMS|Email", "templateId": "...", "mode": "approval|automatic", "nextAction": { ... } }` on non-opt-out/non-SLA triggers. Global `approval` mode overrides rule-level `automatic`.

## Multi-step lead nurturing (Phase 5.4, schema v13)

- `GET /api/nurture/sequences` (auth) — list sequences with ordered `steps`, `campaignStatus`, and enrollment counts.
- `POST /api/nurture/sequences`, `PATCH /api/nurture/sequences/{id}`, `DELETE /api/nurture/sequences/{id}` (admin) — create, update (including replacing steps or toggling `Active`/`Paused`/`Archived`), or delete a sequence (`409` if active/paused enrollments exist).
- `POST /api/nurture/sequences/{id}/enroll` (auth — owner or admin) — enroll `{ "leadId": "..." }` once. Blocks DNC (`403`), closed leads (`409`), empty sequences (`400`), and overlapping active/paused enrollments (`409`).
- `GET /api/nurture/enrollments?leadId=&sequenceId=&status=` and `GET /api/nurture/enrollments/{id}` (auth — ownership-scoped for agents) — list or inspect durable enrollment state and step run history.
- `POST /api/nurture/enrollments/{id}/pause`, `/resume`, `/exit` (auth — owner or admin) — manage enrollment lifecycle.
- `POST /api/nurture/process` (admin) — execute one due-step pass across active sequences in active campaigns (paused sequences/campaigns perform no actions). CLI worker: `nurture-worker`.

## AI-assisted workflow builder (Phase 5.5, schema v14)

All endpoints below require an authenticated administrator (`403` for agents).

- `GET /api/workflows`, `POST /api/workflows` — list workflows (with `valid`, `errors`, `contradictions`, and `runCounts`) or create a workflow (`triggerType`, nested AND/OR `condition`, `actions`, `branches`, `delayHours`, `maxExecutions`, `isActive`). Invalid rules, contradictory conditions, circular `trigger_workflow`/branch graphs, or unconfirmed AI drafts cannot be activated (`400`).
- `POST /api/workflows/ai-draft` — parse a natural-language `{ "prompt": "..." }` into an inactive draft (`aiGenerated: true`, `aiConfirmed: false`, `isActive: false`) using deterministic local extraction.
- `GET /api/workflows/{id}`, `PATCH /api/workflows/{id}`, `DELETE /api/workflows/{id}` — read, partially edit (preserving unrelated fields and creating an immutable version snapshot), or delete a workflow.
- `POST /api/workflows/{id}/duplicate` — create an inactive v1 copy (`(copy)` suffix).
- `POST /api/workflows/{id}/confirm-ai` — record administrator confirmation so an AI-generated workflow can be activated.
- `POST /api/workflows/{id}/dry-run` / `POST /api/workflows/{id}/execute` — evaluate or execute against `{}` (all leads) or `{"leadId": "..."}`. Dry-run uses the same evaluator as execution without writing records.
- `GET /api/workflows/{id}/versions` / `POST /api/workflows/{id}/versions/{version}/restore` — inspect immutable snapshots or restore an earlier version (creating a new version number).
- `GET /api/workflows/{id}/runs` / `GET /api/workflow-runs` — audit log of `Executed`, `Skipped`, `Failed`, and `Blocked` workflow runs (depth cap `5` and per-`(workflow_id, lead_id)` `maxExecutions` limit).

## Autonomous appointment scheduling (Phase 5.6, schema v15)

- `POST /api/leads/{leadId}/scheduling/parse` (auth) — parse natural-language customer text (e.g. `"Tomorrow at 4"`) in the requested IANA `timezone` (`Asia/Karachi` default) into UTC half-open intervals or an explicit `clarificationPrompt`, plus available `suggestedSlots`. Read-only.
- `GET /api/leads/{leadId}/scheduling/slots?date=&timezone=&propertyId=&minutes=&count=` (auth) — return free slots respecting agent appointments, property appointments, `agent_blocks`, and pending `Meeting`/`Site Visit` follow-ups.
- `GET /api/leads/{leadId}/scheduling/requests` / `POST /api/leads/{leadId}/scheduling/requests` (auth) — list or create a scheduling request (`SlotsOffered` or `PendingClarification`). Inbound customer webhooks also create requests automatically without auto-booking.
- `POST /api/leads/{leadId}/scheduling/requests/{reqId}/confirm` (auth) — requires `{ "slotId": "...", "confirmed": true }` and optional `idempotencyKey`. Runs serialized conflict checks, creates one appointment (idempotent on duplicate confirmations), schedules 24h/2h reminders, and syncs the configured `CALENDAR_ADAPTER` (CRM commit is preserved on provider failure).
- `POST /api/leads/{leadId}/scheduling/requests/{reqId}/cancel` (auth) — cancels a pending or confirmed request, releasing the slot and cancelling linked reminders.
- `POST /api/leads/{leadId}/appointments/{visitId}/no-show` (auth) — marks the visit as a no-show, cancels pending reminders, creates a high-priority recovery call task, and logs suggested reschedule slots.
- `GET /api/scheduling/reminders` / `POST /api/scheduling/reminders/process` (admin) — inspect and process due appointment reminders (creates outbound Draft entries while respecting DNC).

## Automatic lead qualification and routing (Phase 5.7, schema v16)

All endpoints below require an authenticated administrator (`403` for agents).

- `GET /api/routing/policy` / `PATCH /api/routing/policy` — configure `autoAssignEnabled`, `highValueThreshold` (PKR), `activeConversationWindowHours`, `requireLanguageMatch`, and `requireLocationMatch`.
- `GET /api/routing/profiles` / `PATCH /api/routing/profiles/{agentId}` — manage agent `isAvailable`, `isSenior`, `maxActiveLeads`, `languages`, `locations`, `minBudget`, and `maxBudget`. Includes current `activeLeads` load.
- `POST /api/routing/evaluate` — read-only qualification (`Premium`, `Qualified`, `Warm`, `Low`) and explainable candidate scoring breakdown.
- `POST /api/routing/intake` — full intake pipeline: duplicate check before assignment (`409 DuplicateBlocked`), qualification, explainable assignment (`201 Assigned`), or fallback to the administrative review queue (`202 ReviewQueue`) so no eligible lead is silently stranded.
- `POST /api/routing/leads/{leadId}/assign` — qualify and route/reassign an existing lead (returns `409 ConversationProtected` if the current active agent has an active conversation unless `force: true`). Transfers tasks, follow-ups, appointments, deals, installment plans, queued messages, nurture enrollments, and pending scheduling requests so the previous agent immediately loses access.
- `GET /api/routing/decisions?leadId=&decision=` — explainable audit log of qualification and assignment outcomes including rejected candidates.
- `GET /api/routing/review-queue?status=` / `POST /api/routing/review-queue/{itemId}/resolve` — inspect and manually assign leads escalated when no suitable agent was available.
- `POST /api/routing/agents/{agentId}/unavailable` — mark an agent unavailable and reassign eligible open leads (escalating unassignable leads to the review queue). Deactivating an agent via `PATCH /api/team/{id}` triggers this automatically.

## Automation monitoring and recovery (Phase 5.8, schema v17)

All endpoints below require an authenticated administrator (`403` for agents).

- `GET /api/automation/monitoring/summary` — central counts (`pending`, `running`, `completed`, `failed`, `needsReconciliation`), emergency pause controls, daily AI spend vs. budget, provider health, and open alert count.
- `GET /api/automation/monitoring/actions?status=&subsystem=` — unified feed across `auto_messaging`, `workflows`, `nurturing`, `calendar`, and `retry_queue`.
- `GET /api/automation/monitoring/controls` / `PATCH /api/automation/monitoring/controls` — global and per-subsystem emergency pause controls, `dailyAiBudgetUsd`, and `stuckThresholdMinutes`. Setting `globalPause: true` or `autoMessagingPaused: true` also engages the Phase 5.3 outbound `kill_switch`.
- `GET /api/automation/monitoring/providers` / `POST /api/automation/monitoring/providers/event` — provider health monitoring (`Healthy`, `Degraded`, `RateLimited`, `AuthError`, `Down`) with automatic error classification, backoff cooldowns, alerts, and retry queuing (`AuthError` halts auto-retry; ambiguous network errors require reconciliation).
- `GET /api/automation/monitoring/ai-spend?date=` / `POST /api/automation/monitoring/ai-spend` — daily AI usage/spend ledger raising a `Critical` alert when spending meets or exceeds `dailyAiBudgetUsd`.
- `GET /api/automation/monitoring/traces?traceId=&subsystem=` — structured execution trace records.
- `GET /api/automation/monitoring/retries?status=`, `POST /api/automation/monitoring/retries/{id}/retry` (requires `confirmedNotDelivered: true` for ambiguous items, else `409`), and `POST /api/automation/monitoring/retries/{id}/resolve` (`completed`/`cancelled`).
- `GET /api/automation/monitoring/alerts?openOnly=1` / `POST /api/automation/monitoring/alerts/{id}/ack` — inspect and acknowledge alerts.
- `POST /api/automation/monitoring/detect-stuck` — moves stale `Processing` outbound jobs safely to `NeedsReconciliation`, recovers stuck `Running` retry jobs, logs traces, and raises alerts.

### Schema v18 review hardening

- `PATCH /api/automation/messaging/settings` rejects `killSwitch: false` with `409` while global or auto-messaging emergency pause is active, and immediately demotes queued automatic items to `PendingApproval` when switching to `approval` mode.
- `PATCH /api/leads/{id}` cancels pending `WhatsApp`/`SMS` queue items when `phone` changes and pending `Email` items when `email` changes; claim/approve also re-verify the bound `recipient`.
- `PATCH /api/automation/rules/{id}` and `PATCH /api/workflows/{id}` cancel queued messages when deactivated (and `DELETE /api/workflows/{id}` cancels pending workflow messages).
- `POST /api/leads/{leadId}/scheduling/requests/{requestId}/confirm` enforces strict `(lead_id, request_id)` scoping on `idempotencyKey` (`409` on cross-lead/request reuse).
- `POST /api/scheduling/reminders/process` records Draft-backed reminders as `Queued` (with `sentAt: null`) and returns `queued` vs `sent`; `set_status()` transitions reminders to `Sent`/`Failed` on actual provider outcome, and the background worker invokes reminder & delayed workflow action processors.

### Schema v19 delivery and reminder safeguards

- On upgrade, unsent messages without a verified original recipient are cancelled. This includes rows created on or before the v18 migration because that migration may have copied a changed phone number or email. Verify the current contact before creating a replacement.
- In-flight legacy messages remain available for delivery review under `NeedsReconciliation`. Check provider logs and resolve as sent or failed. Requeueing without a verified original recipient returns `409`.
- A signed delivery or failure callback received before a send timeout determines the final queue status. A timeout without confirmation still requires reconciliation.
- Marking an appointment as a no-show cancels pending and queued reminders and removes unsent reminder drafts that have not entered delivery.
