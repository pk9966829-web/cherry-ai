# CHERRY AI Phase 14 — Ecosystem and Expansion

Phase 14 is the final integration phase. It unifies the existing Windows desktop, Android companion, web/browser, voice, personal-memory, connector, and task-automation foundations into one coherent assistant. It must integrate existing capabilities rather than duplicate their identity, permission, task, or receipt systems.

## Phase 14 architecture contract

- **One account identity:** authenticated account identity is the owner boundary for linked devices, memory, connector credentials, task history, and synchronization.
- **One task lifecycle:** planning, decomposition, scheduling, approval, execution, verification, retry/recovery, and reporting must preserve the durable task and step identifiers already provided by the agent runtime.
- **Capability-based execution:** platform adapters may execute only server-registered capabilities granted to the paired device. Native platform permissions remain mandatory.
- **Approval before consequential actions:** high-risk or externally visible actions require an approval bound to the exact task step and arguments. A voice request or connector call cannot bypass approval.
- **Evidence-backed completion:** success is reported only when an executor returns a valid receipt and the required outcome verification succeeds. A planned, dispatched, or accepted task is not a completed task.
- **Account-scoped state:** memory, connector status, device links, and task data must never cross account boundaries.
- **Graceful degradation:** provider, connector, or device unavailability must produce an explicit partial/failure state; the assistant must not invent successful outcomes.
- **Incremental compatibility:** new ecosystem contracts must preserve existing API behavior and installed Android package compatibility.

## 14.1 — Ecosystem architecture and integration manifest

- Define the canonical ecosystem surfaces and their current maturity.
- Publish an authenticated, read-only /ecosystem/manifest endpoint.
- Keep the manifest free of account identifiers, credentials, tokens, and live connection state.
- Document the ownership and trust boundary of each surface.
- Add contract tests for authentication, surface coverage, defensive copies, and secret exclusion.

## 14.2 — Unified identity and account session lifecycle

- Keep the existing identity API and IdentityStore as the sole account/session authority; do not introduce a parallel session database.
- Define the shared client contract: bearer account session for account APIs, device credential only for paired-device APIs, and both credentials where an operation binds a device to an account.
- Verify independent sessions for multiple clients, single-session logout, session expiry, hashed-at-rest tokens, account switching, linked-device ownership, and revocation behavior.
- Keep account credentials separate from device credentials and connector credentials; never copy bearer tokens into logs or the ecosystem manifest.
- Add backend lifecycle regressions before changing client persistence or login UI.

## 14.3 — Cross-device synchronization

- Use the existing opaque encrypted-profile endpoint as the initial account-owned sync primitive; the server stores ciphertext only and uses optimistic revisions.
- Validate two concurrent client sessions: stale writes must receive a conflict, fetch the latest revision, and retry only after reconciliation.
- Verify one account cannot read another account's profile.
- Keep offline queueing, replay-safe task event sync, and deletion propagation as explicit follow-on work; do not claim them implemented by profile revisioning alone.
- Never sync raw credentials, device bearer tokens, screenshots, or unconsented personal data.

## 14.4 — Unified interface and conversation continuity

- Added a shared, side-effect-free task presentation contract for paired-client task updates.
- The /agent/tasks/updates response now includes canonical display_status, status_label, terminal, and verified fields while preserving existing raw state, task ID, progress, step, receipt, and error fields for backward compatibility.
- Canonical states distinguish queued, scheduled, running, pending approval, awaiting verification, partially completed, failed, cancelled, completed-but-unverified, and verified-complete.
- A terminal runtime state is not promoted to verified-complete unless the runtime explicitly sets verified: true; partial failure remains distinct from total failure.
- Added pure-function and authenticated paired-device API contract tests.
- The Android cross-device task dashboard now prefers canonical backend display_status and status_label, with a backward-compatible raw-state fallback; unknown states fail closed to a neutral label.
- Android unit tests cover approval priority, unverified completion, legacy backend compatibility, and unknown-state handling.
- Web/desktop task surfaces and end-to-end conversation transcript continuity remain follow-up work; this subphase is not fully complete until those clients consume the contract.

## 14.5 — Cross-device task execution

- Route steps only to eligible, paired devices with matching platform and granted capabilities.
- Preserve dependency ordering, idempotency, cancellation, stale-claim recovery, and signed receipts.
- Prevent two devices from executing the same non-idempotent step concurrently.
- Added a concurrent two-device claim regression proving one active step claim is exclusive across paired Android devices. Existing runtime dependency, idempotency, cancellation, stale-claim recovery, and signed-receipt enforcement remain the execution authority.

## 14.6 — Unified voice experience

- Connect voice input and output to the same identity, conversation, task, approval, and receipt pipeline.
- Provide clear listening/processing/speaking states and cancellation.
- Require explicit confirmation for consequential voice-originated actions.
- Added an account-scoped voice pipeline regression proving paired-device identity, account-owned history, task context, paired-device context, and persisted transcript all use the same authenticated account boundary.
- Desktop voice already exposes tap-to-talk, listening/processing/speaking feedback, and speech cancellation; full Android voice parity and end-to-end approval interaction remain follow-up acceptance work.

## 14.7 — Unified personal memory

- Use the existing account-scoped memory store and user controls.
- Preserve provenance, consent, retention, correction, and deletion behavior across clients.
- Do not silently promote arbitrary conversation text into persistent memory.
- Added per-memory retention controls (1–365 days) to manual create/correction operations; expiry remains enforced by the existing memory listing/recall path.
- Added an explicit-confirmation account-scoped clear-all endpoint; it deletes only the authenticated account's memory records and reports the number deleted.
- Added regressions for retention expiry metadata, correction refresh, bounded retention, confirmation, and cross-account deletion isolation.

## 14.8 — Connector ecosystem

- Integrate supported connectors through the existing OAuth/token store and connector dispatch APIs.
- Enforce least-privilege scopes, account isolation, disconnect/revocation, and confirmation for consequential writes.
- Never expose connector tokens to clients or logs.
- Added an authenticated /connectors/capabilities contract showing each supported operation as read or write and whether explicit confirmation is required, with account-safe connection status.
- OAuth callback now fails closed unless the provider returns exactly the scopes requested for that connector; missing, unverifiable, or extra scopes are rejected before credentials are saved.
- Added capability-policy and OAuth grant mismatch regressions. No new third-party providers are claimed; the currently implemented Google Gmail, Calendar, and Drive adapters remain the supported catalog.

## 14.9 — Workflow automation

- Compose existing planner, decomposition, durable task runtime, checkpoints, retry/recovery, and receipts.
- Add bounded scheduling and cancellation semantics.
- Keep irreversible actions approval-gated and never retry ambiguous outcomes automatically.
- New and rescheduled tasks are limited to a one-minute minimum lead time and a 30-day maximum horizon.
- Added authenticated scheduled-task listing and origin-device-only rescheduling for tasks that have not started; schedule changes are written to the task audit ledger.
- Existing cancellation semantics remain authoritative, including explicit indeterminate outcomes for actions already running at cancellation time.
- Added regressions for due-time gating, account isolation, reschedule audit events, invalid horizons, started-task protection, and cancellation.

## 14.10 — Autonomous task intelligence

- Improve multi-step goal interpretation, plan validation, tool selection, and recovery.
- Separate model proposals from policy decisions and execution authority.
- Require evidence before declaring a task complete.
- Added deterministic policy assessment after structural decomposition alignment and before runtime task creation. Unknown capabilities, unsupported target platforms, or missing permission policy fail closed; consequential capabilities are identified for approval.
- Assessment is eligibility only and never authorizes execution. Runtime argument validation, device grants, approvals, and dispatch remain the final authority.
- Added deterministic recovery guidance: retryable transient errors receive bounded-backoff advice, while ambiguous dispatched outcomes stop for verification and user confirmation; this helper does not itself retry.

## 14.11 — Verification and user trust

- Provide a consistent task ledger, approval history, evidence summary, and failure explanation.
- Make partial completion and uncertain outcomes explicit.
- Keep receipts tamper-evident and scoped to the originating account/task/device.
- Added authenticated /agent/tasks/{task_id}/trust-summary, scoped to the task owner, summarizing approval/rejection history, execution-success versus independently verified evidence per step, and hash-chain ledger integrity without returning raw receipt contents.

## 14.12 — Performance and reliability

- Bound concurrency, provider calls, payload sizes, retries, and background work.
- Test degraded network/provider/device states and recovery.
- Preserve a responsive local experience when cloud services are unavailable.
- Added a bounded synchronous execution-claim semaphore (configurable capacity constrained to 1–128; bounded wait constrained to 0–2 seconds). Overload returns HTTP 503 with Retry-After instead of allowing unbounded claim work.
- Slot release is guaranteed even when the claim operation raises; tests cover saturation and exception release.
- This is an in-process gate per backend worker. Distributed fleet-wide concurrency, provider request budgets, and physical offline behavior remain separate acceptance work.

## 14.13 — Security and ecosystem audit

- Reviewed documented trust boundaries across identity, paired-device task claim, planner policy, approvals, receipts, audit ledger, voice, connectors, memory, and execution-claim load.
- Added adversarial API regressions proving cross-account task event/trust summary access is denied and a paired device from another account cannot claim a task.
- Existing receipt security tests cover signature tampering, scope mismatch, freshness, and key constraints; runtime consumes receipt IDs transactionally to prevent replay.
- Added `docs/PHASE14_13_SECURITY_AUDIT.md` with control mapping, regression evidence, and residual risk/physical-device requirements.
- Production penetration testing, distributed concurrency quotas, secret-rotation, external DNS/HTTPS, SMTP, backup restoration, and native physical-device checks remain not certified by CI.

## 14.14 — Release and acceptance testing

- Added `docs/PHASE14_14_RELEASE_ACCEPTANCE.md`, a release-candidate checklist covering exact SHA, required CI gates, account/device end-to-end flows, security/receipt checks, and operational acceptance.
- Checklist explicitly distinguishes automated CI evidence from manual production and physical Windows/Android checks; all items remain unchecked until evidence is recorded for the candidate.
- Final release sign-off requires full repository tests, Android unit tests (not merely APK assembly), supported physical-device flows, production DNS/HTTPS, SMTP, and backup restoration evidence. These environment-dependent checks are not asserted complete by this code batch.

## Completion rule

Phase 14 is complete only when each subphase has reviewed implementation, targeted regression tests, full relevant CI, and documented acceptance evidence. No production readiness or real-device success may be claimed without performing that verification. Phase 14 is not merged until the user explicitly requests the merge process.
