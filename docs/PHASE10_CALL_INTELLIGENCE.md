# Phase 10 — Call Intelligence

## Scope

Phase 10 develops CHERRY AI's opt-in receptionist and call-summary workflow while preserving caller consent, Android platform boundaries, and account-scoped access.

### 10.1 Consent and live-call bridge
- Require explicit caller DTMF consent marker before starting AI audio.
- Keep the receptionist feature disabled until server configuration is complete.
- Identify CHERRY AI as an AI assistant; do not impersonate the owner.
- Never record audio; persist text-only transcript if owner-configured history is enabled.

### 10.2 Structured call intelligence
- Extract caller name, purpose, urgency, callback intent, and callback time conservatively.
- Only caller-labeled utterances can trigger caller-intent fields; receptionist prompts are excluded.
- Do not claim a callback was delivered or promised.
- Bound transcript and output field sizes; empty transcripts must be marked for manual review.

### 10.3 Account-protected history and follow-up
- Protect history and detail/status endpoints with owner account identity.
- Keep list responses compact and detail transcripts behind authenticated detail access.
- Provide reviewed/callback-done state transitions and local urgency/callback notifications.
- Allow owner-authenticated deletion of a call record; Android requires an explicit confirmation before deletion.

### 10.4 Android call detection
- Android CallScreeningService is metadata-only, opt-in, and does not answer, reject, silence, or record cellular calls.
- AI live audio is provided by the separate Exotel/PSTN route, with caller consent.

### 10.5 Owner-approved follow-up actions
- Save email-send and calendar-event drafts against an owner-visible call record; draft creation never invokes a provider.
- Restrict proposals to the Gmail send and Calendar event-create operations with strict payload validation.
- Bind approval to the exact account, connector, operation, and immutable payload digest. Any changed field requires a new draft and a new approval.
- Require the authenticated configured call-history owner for listing, drafting, approving, and rejecting follow-ups.
- Provide Android owner controls to prepare Gmail and Calendar drafts, inspect the exact payload, and explicitly approve or leave the action pending.
- Use a single-use pending → executing state transition and a stable connector idempotency key. Duplicate approvals cannot dispatch twice.
- If a provider result is uncertain, mark the follow-up `needs_review`; never automatically retry an external write.
- Store only the minimum provider result reference in the follow-up record; the owner can inspect connector receipts for recovery.

### 10.6 Call notifications and task handoff
- Provide actionable Android notifications that open the matching authenticated call record.
- Let the owner create a structured CHERRY AI task handoff from a call, with editable title/details and a suggested next action.
- Keep handoffs in an account-scoped review inbox with pending, reviewed, and dismissed states.
- Creating or reviewing a handoff must never place a call, send a message, create a calendar event, or execute a device command.
- Validate call ownership on create and every subsequent read/update; bound all user-supplied fields.
- Preserve notification privacy by keeping displayed caller details and summaries short; the authenticated screen remains the source of full details.

### 10.7 End-to-end reliability and recovery
- Treat an Exotel caller disconnect as an interrupted call and persist any caller transcript already collected.
- Treat unexpected live-model closure/errors as interrupted, not completed; only the explicit Exotel stop event marks normal completion.
- Do not expose provider exception text, API keys, audio, or transcript content in transport errors.
- Keep uncertain Gmail/Calendar dispatch outcomes in `needs_review`; never automatically replay an external write.
- Refuse a live receptionist stream until `CHERRY_CALL_OWNER_USER_ID` is set, so a completed call cannot disappear without an owner history record.
- Record a generic persist failure on `/call-receptionist/status` without writing transcript text to logs.
- Validate owner isolation, duplicate approval blocking, terminal handoff transitions, bounded media payloads, and partial-record persistence in automated tests.
- Live PSTN/carrier behavior and physical Android notification taps remain deployment/device smoke tests, not claims made by CI.

## Validation notes

Backend unit tests cover structured extraction, owner-scoped history, alerts, demo rehearsal records, and false-positive suppression. CI builds the backend and Android APK and now runs the call-management tests on `main`. Real PSTN, carrier-forwarding, Exotel deployment, and physical Android behavior still require environment credentials and device testing.
