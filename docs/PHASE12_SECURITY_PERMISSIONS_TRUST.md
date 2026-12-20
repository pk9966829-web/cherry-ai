# CHERRY AI Phase 12 — Security, Permissions, and Trust

Phase 12 strengthens account boundaries, device authorization, action consent, cryptographic handling, and auditability. Work is split into reviewable subphases:

## 12.1 — Account isolation and identity-data boundaries
- Ensure identity sessions, encrypted profiles, linked-device listings, and revocation operations are scoped to the authenticated account.
- Preserve independent profile revisions and session revocation between users.
- Add regression tests for cross-account profile separation, revision conflict scoping, session revocation isolation, and unverified-account login denial.

## 12.2 — Device authorization and lifecycle
- Review paired-device registration, token authentication, platform/capability binding, account linking, unlinking, and revocation.
- Ensure revoked or unlinked devices cannot continue requesting or receiving work; fail closed on identity mismatch.
- Add race, replay, and ownership regression tests.

## 12.3 — Granular permissions and approval enforcement
- Review capability grants against risk, platform, task origin, and user approval.
- Keep approvals specific to the intended action/arguments; prevent approval reuse across modified requests.
- Add denial, expiration, replay, and escalation tests.

## 12.4 — Cryptographic and secret-handling hardening
- Review token storage, profile envelope validation, signing-key handling, environment configuration, logging, and error responses.
- Ensure secrets are never returned or written to logs and encryption metadata is bounded and validated.
- Add regression tests for malformed cryptographic inputs and secret leakage boundaries.

## 12.5 — Security audit events and final trust validation
- Add privacy-preserving audit events for security-relevant account, device, approval, and revocation actions.
- Bound retention and prevent credentials, private payloads, or unnecessary personal data from entering audit records.
- Run full repository validation plus targeted threat-model regression and document any platform-specific manual checks.

### 12.5 audit controls and validation notes
- Persist only allow-listed event types, opaque account/device identifiers, outcomes, and timestamps; never accept arbitrary event metadata.
- Apply a 90-day retention window, a 10,000-event storage ceiling, and bounded audit queries.
- Audit account verification/session lifecycle and explicit device pairing/linking/revocation events.
- CI validates audit-store privacy, allow-list enforcement, retention, query bounds, and identity session event emission.
- Manual follow-up: verify Android unlink/revoke behavior and Windows desktop pairing/revocation on physical devices; CI cannot prove those real-device flows.

## Phase 12 completion rule
A subphase is complete only after code review and relevant automated checks pass on the exact latest commit. CI does not substitute for manual device/platform checks where those are explicitly required. Phase 12 remains unmerged until the user requests the merge process.
