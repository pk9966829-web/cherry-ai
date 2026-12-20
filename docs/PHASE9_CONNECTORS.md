# Phase 9 — Connectors and External Services

Phase 9 is delivered in reviewable slices. Do not merge the phase until slices 9.1–9.7
have passed the agreed validation.

## 9.1 — Connector catalog

- Account-authenticated catalog and connection status for Gmail, Google Calendar, and Drive.
- Public capability and OAuth-scope declarations; no token material in status responses.
- Account-scoped disconnect and defensive copies of catalog metadata.

## 9.2 — OAuth security and encrypted credential storage

- Fernet-encrypted credential payloads in SQLite, keyed by CHERRY AI account and connector.
- Fail-closed `CHERRY_CONNECTORS_ENCRYPTION_KEY` configuration; no silently generated production key.
- OAuth authorization-code flow with PKCE, hashed one-time state, account/connector binding,
  and bounded state lifetime.
- Token refresh persists encrypted credentials. Disconnect revokes with Google before deleting
  the local record; a revocation failure preserves the credential so the user can retry.
- Live OAuth validation still requires deployment secrets and a configured Google Cloud OAuth client.

## 9.3 — Gmail

- `POST /connectors/google_gmail/search`: bounded search returning message metadata/snippets.
- `GET /connectors/google_gmail/messages/{message_id}`: bounded message metadata.
- `POST /connectors/google_gmail/send`: recipient/body validation and explicit confirmation.
- Every operation resolves credentials using the authenticated account and checks the required scope.

## 9.4 — Google Calendar

- `GET /connectors/google_calendar/events`: bounded event listing.
- `POST /connectors/google_calendar/events`: confirmed event creation.
- `PATCH /connectors/google_calendar/events/{event_id}`: confirmed event update.
- Time values must be timezone-aware ISO 8601; event end must follow start.
- Every operation is account-scoped and checks Calendar scope before provider access.

## 9.5 — Google Drive

- `POST /connectors/google_drive/search`: bounded file-name search and metadata.
- `GET /connectors/google_drive/files/{file_id}`: metadata for a selected file.
- Trashed files are excluded; query and ID inputs are validated; results are bounded.
- Uses the Drive metadata-read scope and encrypted account credentials.
- File-content downloads are intentionally deferred; they need separate byte limits, MIME validation,
  and explicit authorization.

## 9.6 — Connector dispatch permissions and receipts

Implemented backend dispatch surface:

- `POST /connectors/dispatch` accepts an allow-listed connector operation, a bounded operation
  payload, and an account-scoped idempotency key.
- Supported read operations: Gmail search/read metadata, Calendar list events, and Drive search/
  metadata read.
- Supported write operations: Gmail send and Calendar create/update. Writes require a SHA-256
  confirmation digest bound to the exact connector, operation, and canonical payload. A generic
  `confirmed: true` supplied by a caller is not accepted as proof of approval.
- Payload fields are allow-listed per operation; credentials and authorization headers cannot be
  smuggled through operation arguments.
- Successful actions create durable SQLite receipts containing account, connector, operation,
  state, and a bounded provider result reference. Message bodies, event descriptions, file contents,
  access tokens, and raw request payloads are not stored in receipts.
- Repeating an identical idempotency key returns the prior receipt without repeating the provider
  action. Reusing a key for a different payload is rejected.
- `GET /connectors/dispatch/receipts` returns only the authenticated account's receipts.
- The existing connector endpoints remain available for compatibility. The dispatch layer is the
  preferred orchestration entry point; frontend/agent-runtime integration and full CI validation
  remain part of the remaining work.

For a write confirmation, compute SHA-256 over UTF-8 JSON with sorted keys and compact separators:
`{"account_id": "...", "connector_id": "...", "operation": "...", "payload": {...}}`. The digest must be calculated
from the exact payload shown to and approved by the user. The server independently recomputes it.

## 9.7 — Final validation (not complete)

- Backend unit/API tests, including account isolation, OAuth state/PKCE, confirmation digest,
  idempotency, and receipt redaction.
- Full backend + desktop test suite and web/Tauri + Android build workflows.
- Provider-mock contract tests and live OAuth smoke tests in a configured secret-safe environment.
- Review the PR diff and merge Phase 9 only after all slices pass.

## Security and deployment notes

- Keep Google OAuth client secrets and `CHERRY_CONNECTORS_ENCRYPTION_KEY` outside source control.
- Back up the encryption key separately from the SQLite database; losing it makes stored tokens
  unrecoverable.
- Do not enable real provider writes until the app presents the exact action payload and obtains
  explicit user confirmation.
