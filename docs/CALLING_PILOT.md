# Phase 4 calling pilot

Phase 4.2 supports agent-first Twilio calls. Phase 4.3 adds staff voice rehearsals under **Lead → AI calls → Voice rehearsal**.

## Browser voice setup

Set the relevant Flask environment variables and restart the API. Use HTTPS or localhost with microphone permission.

| Provider | Server variables |
|---|---|
| Retell AI | `RETELL_API_KEY`, `RETELL_AGENT_ID` |
| ElevenLabs | `ELEVENLABS_API_KEY`, `ELEVENLABS_AGENT_ID` |
| OpenAI Realtime | `OPENAI_REALTIME_API_KEY` |

Use dedicated test agents for Retell and ElevenLabs. Configure them to disclose AI use, ask permission, collect property preferences and defer commitments to a human. Disable external actions and review provider recording and retention settings. OpenAI uses a server-supplied practice prompt. Retell and ElevenLabs load pinned browser SDKs from esm.sh. OpenAI uses WebRTC.

Use a fictional open lead with valid phone and granted Call consent. Choose a configured provider, start, check two-way speech, mute and unmute, then end. Edit the transcript before saving an internal note. Nothing is dialed. EstateIQ sends no lead fields to the provider, but spoken details leave the browser. Sessions may incur charges. Keep credentials off public demo deployments. Validate audio, permissions and transcript accuracy separately with each configured account.

## Phase 4.4 · Twilio AI phone pilot

Install backend/requirements.txt into the API environment. Configure Twilio Voice below and the desired provider credentials above. Restrict testing to consenting staff with verified agent phones. Never enable on a public demo. Restart the backend after changes.

| Variable | Meaning |
|---|---|
| ESTATEIQ_AI_PHONE | Comma-separated enabled providers, e.g. `retell,elevenlabs,openai`. Empty disables dialing. |
| ESTATEIQ_AI_DESTINATIONS | Exact comma-separated staff numbers in E.164, no spaces. Empty blocks all AI destinations. |
| AI_START_UTC / AI_END_UTC | Integer UTC hours, inclusive start and exclusive end. Defaults 4 and 15. |
| AI_DAILY_LIMIT | Global attempts per UTC day, default 10. Five-minute Twilio cap per AI call. Set additional carrier spending controls. |

In **Lead → AI calls → AI phone call**, the assigned agent selects a provider and records the source of AI-specific permission. Review the two numbers before confirming. The lead rings first. Press 1 for AI, 2 for the assigned agent or 9 to opt out and enable Do Not Contact. No choice ends the call. The CRM can transfer, end or opt out during an AI session. Transfer redirects the existing Twilio leg to the assigned phone. This is a blind transfer. Voicemail may answer. A busy or unanswered transfer ends with a message.

### Provider routing and tools

- [Retell](https://docs.retellai.com/api-references/register-phone-call) registers an outbound call and Twilio dials the returned call ID at sip.retellai.com via TLS. Enable custom telephony for the agent.
- [ElevenLabs](https://elevenlabs.io/docs/eleven-agents/phone-numbers/twilio-integration/register-call) returns a Twilio Connect Stream. Configure both audio directions for 8 kHz mu-law.
- For both hosted agents, configure a viewing-time prompt with AI disclosure, no booking promises and no unrelated tools. Create POST tools at `<ESTATEIQ_VOICE_WEBHOOK_URL>/tool/transfer`, `/tool/opt_out` and `/tool/end` under the same base. Bind the X-Session-Ref header server-side to the session_ref dynamic variable. Keep this value out of prompts and logs. Verify tool invocation on spoken human requests, refusal and opt-out before use. Do not enable native arbitrary-number transfer. Registration failures try the assigned agent.
- [OpenAI Realtime](https://developers.openai.com/api/docs/guides/realtime-websocket) uses [Twilio bidirectional Media Streams](https://www.twilio.com/docs/voice/media-streams). Route public WSS upgrades under /api/webhooks/voice/<call_id>/media to a WebSocket-capable Flask server with concurrent workers. The local static dev proxy is insufficient. Preserve X-Twilio-Signature. The relay passes PCMU frames and handles the three actions directly.

No recording or transcript is stored by this phone workflow. Configure provider retention separately. Staff review viewing requests before creating tasks. AI session indicates Twilio routing was requested, not verified speech. Check carrier logs before resolving unconfirmed calls or missing final callbacks. Never redial on ambiguous results. Calls without a known Twilio SID require manual verification.

## Phase 4.5 · Call reviews

Open **Dashboard → Call reviews** or **Lead → AI calls**. Completed phone calls produce a review when the final Twilio status arrives. An opt-out suppresses the review. The inbox respects lead visibility. Previously completed calls are not backfilled.

OpenAI Realtime has a built-in recap function. For Retell and ElevenLabs add a synchronous POST tool named `recap` at `<ESTATEIQ_VOICE_WEBHOOK_URL>/tool/recap`. Bind the same private X-Session-Ref header as for transfer. Send JSON directly or inside `args`.

```json
{"summary":"Requested a Friday afternoon viewing. No booking confirmed.","title":"Check Friday availability","kind":"Site Visit"}
```

Use the following instruction for both hosted agents.

> Silently call recap once the caller states a preference and update it before ending or transferring. Report only stated facts in up to 1,500 characters. Suggest one internal task in up to 200 characters or leave the title empty. Choose Call, Site Visit, General or Escalation. Avoid sensitive information. Never delay an opt-out.

Only active calls accept recap updates. The latest draft replaces earlier notes. If a caller hangs up before the agent submits a recap, or a human handles the entire call, the review shows the carrier outcome without inferring conversation details. Summary text persists in the CRM. No transcript is required.

No-answer, busy, failed and interrupted calls or failed handoffs suggest a high-priority recovery task due in two hours. Other drafts default to 24 hours. Adjust local due time, task type, title and summary before approval. Task creation checks the current number, consent, lead status and contact restrictions. Save summary only to close a review without scheduling work. Neither option sends messages, places calls or confirms bookings.

## Phase 4.6 · Status recovery and staff calls

The standard `python -m backend.app` server starts a reconciliation thread when Twilio is enabled. For a WSGI deployment run one separate process with the same database and environment using `python -m flask --app backend.app:create_app voice-worker`. Every 30 seconds it checks up to 25 unfinished calls at least 30 seconds old. It reads Twilio call resources, verifies account and call IDs and processes terminal states through the same review and history logic as webhooks. It never dials. Use **Check Twilio status** during an active call for a manual check. Checks are throttled. An ambiguous dispatch with no SID remains blocked until a signed callback or operator investigation. Do not guess a match from a phone number.

1. Configure the Phase 4.4 pilot first. Set `ESTATEIQ_VOICE_TEST_NUMBERS` to a comma-separated list containing both consenting staff numbers in E.164. The staff lead must also be in `ESTATEIQ_AI_DESTINATIONS`. Use a dedicated test lead. Test calls count toward limits and write ordinary call history, contact clocks and reviews.
2. Open **Lead → AI calls → Provider health and staff tests → Check providers**. Checks are cached for 30 seconds. They verify an active Twilio account, access to the configured Retell and ElevenLabs agents, and access to the OpenAI model metadata. They do not verify balance, routing, WebSocket connectivity or audio.
3. Select one available provider, record permission, choose **Review staff test** and confirm both numbers. This places a real billable call. Repeat separately for each provider. Press 1 and verify the greeting, intelligible speech in both directions, interruption and a spoken request for a human. Check the assigned phone rings and audio continues after transfer.
4. Record the observed audio result under the latest test for that provider. A carrier completion alone is insufficient. Check the review for a factual recap. Use a separate test to verify no-answer recovery and confirm that consent changes block further dialing.

## Twilio Voice setup

Set these variables in the Flask environment and restart the server.

| Variable | Value |
|---|---|
| `ESTATEIQ_VOICE_MODE` | `twilio` |
| `TWILIO_ACCOUNT_SID` | Account SID |
| `TWILIO_AUTH_TOKEN` | Account auth token for REST and webhook signatures |
| `TWILIO_VOICE_FROM` | Voice-enabled Twilio caller ID in international format |
| `ESTATEIQ_VOICE_WEBHOOK_URL` | Public HTTPS base ending in `/api/webhooks/voice` with no query or fragment |

The server supplies the full callback URLs per call. Forward POST forms and the X-Twilio-Signature header without rewriting the public URL. The Voice setting is independent of messaging mode. Leave it unset on demo databases. For a staff pilot use a dedicated test lead with a verified staff number and recorded Call consent. Confirm that Twilio permits the destination and that the initiating agent has a working phone number. Charges can apply to both legs.

Open Communications, select Call lead, review the numbers and select Call my phone. Answer and press 1. A missed confirmation terminates the call. The assigned agent can see progress in Communications. History records the result. The bridge uses [Calls](https://www.twilio.com/docs/voice/api/call-resource), [Gather](https://www.twilio.com/docs/voice/twiml/gather), [Dial](https://www.twilio.com/docs/voice/twiml/dial) and [signed callbacks](https://www.twilio.com/docs/usage/security).

An unconfirmed submission remains locked until a signed event arrives. Check the Twilio Console for the agent leg before manually resolving an unresolved attempt. Automatic retries are disabled. No call recording is requested.

## Choose the phone route first

EstateIQ normalizes domestic numbers to +92. For a Pakistan deployment, ask a licensed local business carrier for a quote and written confirmation of permitted automated outbound use, displayed number, callback routing, concurrent calls, SIP connectivity to the chosen service and transfer support. Confirm applicable consent, suppression lists, calling hours, data processing and retention requirements before contacting customers.

For an internal pilot, use [Twilio Calls](https://www.twilio.com/docs/voice/api/call-resource) to dial a verified staff destination and [Dial SIP](https://www.twilio.com/docs/voice/twiml/sip) to connect the answered leg to [OpenAI Realtime](https://developers.openai.com/api/docs/guides/voice-sip). OpenAI receives the SIP call. The carrier originates the phone call. Verify both legs and time to first greeting on real devices before committing.

[Twilio Pakistan pricing](https://www.twilio.com/en-us/voice/pricing/pk) lists USD 0.18 per mobile minute and no local voice numbers. At that rate 100 three-minute calls cost USD 54 for the lead leg alone. Budget separately for SIP, model usage, transfers, additional phone legs, number rental and taxes. Recheck rates before launch.

## Build in order

1. Add a Calls action in lead Communications with manual logging, agent call and AI callback. Start with manual logging and an agent-first bridge. The agent answers and confirms before the carrier dials the lead. Keep real dialing disabled by default.
2. Add POST /api/leads/{id}/calls with mode, purpose and request ID. Resolve numbers server-side. Check lead access, Call consent, do-not-contact, destination, allowed hours and budget. Require separate evidence that the lead requested or accepted an AI callback. Recheck immediately before dialing. Prevent duplicate active calls and reconcile ambiguous provider timeouts before retrying.
3. Create one outbound Call communication and a linked call_sessions row. Keep carrier IDs, model call ID, timestamps, duration, state and failure reason separate from the business outcome. Verify both providers' webhook signatures, correlate with a single-use opaque reference and ignore duplicate or stale events. Reject unsolicited SIP sessions. Reconcile missing final events.
4. For AI callbacks, preview the purpose, language, approved property facts and assigned agent before confirmation. Use a small worker to supervise the Realtime session over WebSocket. Keep audio out of Flask. Pass only approved facts. Allow narrowly scoped actions for opt-out, callback request, human handoff and ending the call. Never let the model choose a phone number or change a deal.
5. Disclose the AI identity and business, confirm the recipient and ask whether to continue before sharing inquiry details. Start with one task, confirming a requested viewing time. Avoid making booking promises. On opt-out, persist Call OptedOut immediately, honor broader contact blocks and end the call. On human request, transfer to the assigned agent using a tested carrier route or offer a callback if unavailable.
6. Show duration, technical status and proposed outcome in History. Let the agent edit the summary and approve follow-up tasks. Keep audio recording off. Store transcripts only where authorized, with restricted access and scheduled deletion including provider copies. Document retention before enabling persistence.

## Pilot checks

- Test with a mock adapter first. Cover permissions, revoked consent, double clicks, invalid signatures, reordered callbacks, failed transfers, voicemail, busy lines and no answer.
- Run staff-only calls in Urdu, English and mixed speech. Check interruptions, locality names, lakh and crore amounts, dates, wrong recipients and opt-outs. Measure answer-to-greeting delay, response delay, transfer success, outcome accuracy and cost per completed callback.
- Block rollout on any unauthorized dial, missed opt-out, unsupported property claim or unapproved booking. Keep automatic campaigns disabled.
