# CHERRY AI Live Computer-Use Engine

## Goal

Deliver a native Windows computer-use loop that can observe the desktop, reason over fresh observations, perform bounded actions, and verify outcomes. This is a CHERRY AI implementation; it does not depend on or claim access to OpenAI's private Skydive systems.

## Existing foundation (verified in the current source)

- Tauri desktop shell and dedicated voice companion window.
- Native Windows allow-listed app launching and known-folder navigation.
- Foreground-window observation and bounded waits for supported apps.
- Mouse click/scroll, text entry, and keyboard shortcuts with local OS approval prompts.
- Paired-device credentials stored through Windows Credential Manager.
- Backend agent task claiming, capability checks, account ownership checks, revocation handling, step verification, and signed execution receipts.
- A transparent screen-guide overlay.

## Critical gaps before calling this end-to-end computer use

1. **Observation paths:** a native one-shot Windows screenshot command now exists and uploads to the existing local screen pipeline. The agent executor separately has consent-gated foreground OCR and UI Automation. These are not yet one unified observation stream.
2. **Grounding:** OCR/UI Automation observations carry foreground identity, timestamps, bounds and coordinate provenance. Raw mouse clicks/scrolls require a direct dependency on a prior `screen.inspect_context` step, absolute-screen coordinate space, and a fresh task-scoped observation session. The executor resolves the latest session, validates the point against observed foreground bounds, re-reads the live foreground identity, and repeats the check after native approval. Named UIA clicks re-identify the exact live control.
3. **Observe-act-verify:** the durable task runner claims and executes one step at a time. A step can declare a strict desktop outcome contract (`text:<phrase>`, `control:<label>`, or `change`). For such steps, the executor captures a same-window baseline when needed, executes once, obtains fresh OCR/UIA evidence, and submits independent verification to the task ledger. If evidence is inconclusive, it takes at most one additional fresh observation without repeating the action. If still inconclusive, the step remains awaiting verification and downstream steps do not run; the origin owner can explicitly confirm the visible result through a separately audited manual-confirmation path. A stop request interrupts the retry.
4. **Interruptibility:** task cancellation and executor stop signaling exist between steps. A unified visible stop control and guaranteed interruption of every in-progress native operation still need end-to-end validation.
5. **Consent and privacy:** OCR/UIA paths have per-operation local Windows consent and sensitive-foreground checks. Whole-primary-display capture is user-initiated and preceded by a warning to hide password managers, payment pages, private messages and other sensitive content. The companion exposes an authenticated control to clear recent local image files. Automatic sensitive-content detection for whole-display capture is not implemented; the local screen pipeline keeps a bounded recent-frame window for context.
6. **Recovery:** task checkpoints exist. Screen verification retries one fresh observation only; it never repeats the native action. Persistent uncertainty requires explicit owner confirmation or task cancellation; no blind coordinate retry is acceptable.


### Windows executor heartbeat integration

- The Windows desktop executor now starts a bounded background lease-renewal loop while a claimed native step is running. Its default interval is at most 60 seconds, safely inside the five-minute server lease.
- The renewal request uses the paired desktop token and exact task/step path. The HTTP session is serialized with a re-entrant lock so concurrent heartbeat and executor requests do not race a shared session.
- A rejected renewal or authentication failure marks the local claim as untrusted. CHERRY AI does not submit a success receipt for that step and does not replay the native action; the external outcome remains unknown and requires owner review.
- Transient network errors and temporary backend responses (HTTP 408, 429, and 5xx) are retried at the next heartbeat interval. The backend remains authoritative and rejects late result submissions if the lease expired or ownership changed.
- Unit coverage checks successful heartbeat renewal, rejected renewal, and suppression of success receipts after lease loss. Physical Windows testing is still required for long-running real applications, network interruptions, sleep/resume, and shutdown during an action.


### Android executor heartbeat integration

- The persistent Android WorkManager executor starts a per-step lease heartbeat immediately after a successful claim and stops it in a guaranteed cleanup path after the local action returns or throws.
- The heartbeat uses the paired device token and exact task/step endpoint, and accepts renewal only when the response confirms the same device ID.
- Transient I/O failures and temporary backend responses (HTTP 408, 429, and 5xx) are retried on the next scheduled interval. Explicit backend rejection or an invalid response marks the claim as lost; the worker sends no result receipt because the native action may already have happened and its external outcome is unknown.
- Unit tests cover repeated renewals, explicit rejection, transient network recovery, and cleanup. The WorkManager worker currently supports only the bounded local alarm and volume capabilities; this does not imply general long-running Android UI automation is implemented.

### Worker lease renewal for long-running execution

- A paired worker may renew a live task-step lease through the authenticated step lease endpoint while it is still executing a long operation.
- Renewal is scoped to the owning account, the paired device's platform/capabilities, and the exact device holding the active claim. Another device cannot extend or take over that claim.
- An expired lease cannot be revived. Once stale, the existing recovery policy still applies: only explicitly idempotent low-risk work within its attempt budget may be retried; consequential work is marked outcome-unknown and is never blindly replayed.
- Lease refreshes update the claim timestamp atomically without adding noisy heartbeat events to the immutable audit ledger. Backend runtime and API regression tests cover owner/device isolation, renewal success, and stale-lease rejection.
- The Windows desktop executor and Android WorkManager executor now call this endpoint periodically while a claimed native step is active (default interval at most 60 seconds). Both stop renewal when the action finishes; an explicit rejection prevents a success receipt and does not trigger automatic action replay. Transient transport errors are retried while the backend remains authoritative. This client integration is unit-tested but still requires physical Windows/Android validation, especially for process death, sleep/resume, force-stop, and network loss.

### Stale worker claims and unknown external outcomes

A worker lease expiring is not proof that a native action was never dispatched. The runtime therefore permits stale-claim recovery only for explicitly idempotent, low-risk capabilities (device.volume.set and browser.search_products) while their attempt budget remains. If a stale claim belongs to a non-idempotent action, or its retry budget is exhausted, the task is failed with an explicit unknown-outcome record, dependent/unstarted steps are skipped, and the action is not automatically replayed. The device queue does not advertise those stale claims as available. The owner must inspect the real device state before creating a new task. This avoids duplicate clicks, calls, messages, purchases, or other consequential actions after a worker crash.

## Required architecture

- **Desktop observation adapter (Tauri/Windows):** explicit one-shot capture; bounded image dimensions and payload size; capture timestamp; monitor geometry; no background recording by default.
- **Perception layer:** consent-gated local OCR and UI Automation; structured elements with exact labels, bounding boxes, confidence, foreground identity and source timestamps. Never expose raw screenshot content in ordinary logs.
- **Planner:** convert user intent into a short sequence of typed actions and expected outcomes. Reject unsupported or ambiguous actions rather than inventing coordinates.
- **Policy gate:** classify read-only, reversible and consequential actions. Require paired-device approval and native Windows confirmation for UI mutations; block consequential labels and sensitive text entry.
- **Executor:** allow-listed native actions only; re-identify the foreground window and UI element immediately before dispatch; enforce timeouts and cancellation.
- **Verifier:** run explicit fresh OCR/UIA checks and report the evidence level honestly. Input delivery is not task success.
- **Audit:** retain minimal task metadata and signed receipts; never store screenshot bytes, passwords or typed secrets in receipts.

## Delivery sequence

### C1 — Safe observation
- [x] Add a native Windows screenshot command with explicit invocation; it captures one primary-display frame per call and does not start a background recorder.
- [x] Downscale to at most 1600×1000, JPEG quality 65, reject malformed output and images above 4 MB, and return capture timestamp plus image and physical display geometry.
- [x] Add a voice-companion “Observe screen once” control, local preview, explicit capture status, and one-frame upload to the local `/screen` analysis endpoint.
- [x] Add portable Rust tests for valid JPEG metadata, invalid/zero/oversized dimensions, malformed base64, truncated/non-JPEG payloads and encoded transport limits.
- [x] Bound the PowerShell capture helper to 15 seconds and kill/reap it on timeout or process-monitoring failure.
- [x] Enumerate visible top-level desktop windows before whole-display capture and block when any visible window belongs to a known password manager/protected Windows security process or has a high-confidence sensitive title (password, payment, OTP, private/incognito context). This still cannot classify sensitive pixels/content inside arbitrary app windows and is not a full-screen content classifier.
- [x] Reject empty screen uploads and validate JPEG/PNG/WebP file signatures and container markers against the declared MIME type before pipeline processing.
- [ ] Run and record a Windows Tauri build plus real-display capture test. These require a completed Windows CI run and a real interactive desktop session.
- [ ] Add continuous-capture pause/stop controls before enabling repeated native capture.

### C2 — Grounded actions
- [x] Reuse the existing foreground OCR and Windows UI Automation observation adapters.
- [x] Reuse short-lived observation sessions and task-bound screen-change baselines.
- [x] Expose unified screen inspection, exact text/control verification and safe named UI clicks through the paired-device task API.
- [x] Keep exact UIA target re-identification and native Windows consent before UI mutations.
- [x] Bind raw mouse coordinates to a direct prior screen-inspection dependency, explicit absolute-screen coordinate space, fresh task-scoped observation session and foreground identity; reject expired sessions, wrong-task sessions, out-of-window points and focus changes, including after the native consent prompt.

### C3 — Closed-loop task runner
- [x] Reuse the durable task ledger, sequential device claims, per-step approval and signed execution receipts.
- [x] Expose independent OCR, exact-control and screen-change verification steps to the task API.
- [x] Clear task-bound observation sessions and screen-change baselines when tasks terminate.
- [x] Support explicit per-step fresh post-action verification contracts (`text:<phrase>`, `control:<label>`, `change`) and only advance the task after evidence is accepted by the server task ledger.
- [x] Add one bounded fresh-observation retry after inconclusive post-action evidence; never repeat the action and interrupt the retry on stop.
- [x] Add an explicit origin-owner manual confirmation path for a persistently `awaiting_verification` step. The companion shows the expected outcome and requires a separate user confirmation; the ledger records `owner.manual_confirmation` rather than mislabeling it as machine verification.
- [x] Add deterministic diagnostic codes and recommended recovery steps for focus changes, missing/stale baselines, unavailable OCR/UIA, ambiguous controls and expected results not observed. Guidance explicitly prohibits replaying the native action.
- [ ] Validate the manual recovery and diagnostic guidance on real Windows hardware.

### C4 — Voice and UI integration
- [x] Reuse the paired-device voice route and existing companion planner.
- [x] Authenticate one-shot screen upload with the paired desktop credential and resolve the owning account server-side.
- [x] Show live task state, current step and pending-approval status in the existing companion UI; allow the originating paired desktop to request task cancellation.
- [x] Show task progress, target application, expected outcome and verification evidence; provide an explicit origin-owner confirmation control for persistently inconclusive machine verification.
- [ ] Validate stop behavior against in-flight native actions and the complete flow on a real Windows desktop with multiple apps and display configurations.
- Preserve the existing CHERRY AI product name, visual design, and Android pairing behavior.

## Acceptance tests

- No screenshot is captured before explicit user start; stop prevents subsequent captures.
- Capture metadata matches actual monitor geometry and timestamps are monotonic.
- Oversized screenshots are rejected or safely downscaled before transport.
- An action referencing an old observation is rejected.
- A target-window/focus change cancels the pending action.
- A declined approval sends no input.
- A successful OS input is reported as dispatched, not as task success, until a fresh observation verifies the expected result.
- Persistent machine-verification failure blocks later steps; only the authenticated origin owner/account owner can record a separate manual confirmation.
- Cancel prevents all later queued actions.
- Consequential actions require explicit per-action confirmation.
- Logs and receipts contain no screenshot bytes, passwords, or typed secret content.
- Windows build, backend tests, and existing frontend/Android CI remain green.

## Additional local privacy hardening

- Shared OCR secret detection now also recognizes email addresses and explicit password/passcode/API-key/client-secret assignments. These are high-confidence patterns, not a guarantee that all secrets can be recognized.
- Screen-context composition and freshness validation inspect both raw provenance records and flattened OCR/UI Automation/window metadata. A source containing a detected sensitive value is withheld before it can be used by downstream planning.
- Screen-change verification scans the complete observation, including nested provenance metadata, before creating keyed fingerprints. Sensitive expected text, control labels and application names are rejected by every screen-verification mode, including exact OCR and UI Automation checks.
- These safeguards protect local OCR/UIA-derived context. They do not provide pixel-level classification for arbitrary content in a whole-display screenshot; the native capture preflight still relies on visible-window process names and title heuristics.

### Session-retention privacy boundary

- The task-scoped in-memory observation store independently rechecks OCR text/regions, UI Automation controls, raw source provenance, foreground identity, source statuses and retained timestamps before storing a session.
- A detected sensitive OCR or UI Automation source is withheld independently; sensitive foreground identity or evaluation metadata withholds both sources and clears the identity record.
- Withheld source timestamps are redacted from the retained session, and source/freshness status is marked `withheld_sensitive`.
- This is defense in depth for structured observation metadata. It does not classify arbitrary screenshot pixels and does not replace the native capture warning or the need for Windows hardware validation.

## Current status

Native one-shot Windows screen capture and its voice-companion UI are implemented on this branch. The user must explicitly press “Observe screen once”, confirm the whole-display warning, and then the image is previewed locally and submitted as a single frame to the local backend. The upload uses the paired desktop credential, and the backend resolves the account from the authenticated device. No continuous native capture is enabled.

The paired-device task API now exposes OCR/UIA inspection, exact text/control/change verification and safe named-control clicks. Raw mouse coordinates are bound to a prior task observation, absolute coordinate space, window identity and observed bounds, with live focus rechecks after local approval. State-changing steps can require fresh post-action evidence and one bounded observation retry; persistent uncertainty blocks later steps until the origin owner explicitly confirms the visible result or cancels. The companion displays progress, expected outcomes, target application and verification evidence, and provides stop and owner-confirmation controls. Remaining work includes deeper whole-screen sensitive-content detection (the current foreground heuristic cannot identify private content behind the active window) and real Windows build/capture/multi-app/focus-change/manual-recovery validation. Automated CI and Windows hardware validation must pass before this can be called complete.


### Companion task visibility and account-scoped recovery

The voice companion now presents a per-step progress list, including step state and the latest verification detail, recommended recovery action, error, or expected outcome. Step labels and details are inserted as text rather than HTML. Account-owner manual confirmation is covered by an isolation regression test: a different account is denied, while another authenticated device within the task-owning account may confirm. Retained observation numeric metadata also rejects overflow-sized integers, booleans, non-finite values and unreasonable freshness ages without raising conversion errors.

### Android companion owner recovery

- The cross-device task dashboard exposes a manual result-confirmation action only when the backend marks the authenticated paired device as eligible and the task is explicitly waiting for verification.
- The owner must pass a second confirmation dialog that explains they must personally inspect the target device. The companion sends the fixed `owner.manual_confirmation` method, the backend-required exact evidence statement, and a UTC observation timestamp.
- The backend remains authoritative: it checks account ownership or origin-device ownership, validates the exact evidence statement, and records the confirmation in the task ledger. A client-side visibility check is not an authorization boundary.
- Android task details also display each step's expected outcome and any recorded verification method/evidence, alongside execution receipt and failure details.
- Regression coverage checks the Android visibility/step-selection rules, the backend's strict manual-confirmation evidence contract, same-account owner access, and origin-device-only access for unowned tasks. CI Android unit tests and physical-device interaction still need to pass before this flow is considered production-validated.


### Android task trust and audit history

- Audit event pagination accepts only page sizes from 1 through 100 and positive event cursors; malformed or unbounded requests are rejected at the HTTP boundary before reaching SQLite.
- The runtime returns stable, non-overlapping chronological cursor pages and verifies the complete hash chain independently of the visible page. Tampering with stored event metadata is detected and identifies the first invalid event.
- The Android task detail view now opens an account-scoped trust summary that reports hash-chain integrity, event count, execution receipts, verified outcomes and approval decisions as separate facts.
- Owners can open a bounded recent event timeline. The client displays only event type, step identifier and timestamp; it does not render raw audit metadata or execution payloads.
- Backend pagination and trust-summary access are covered by account-isolation and unowned-origin-device tests. Android presentation tests ensure an invalid ledger is never described as verified and that event metadata is not surfaced.
- The server remains authoritative for authorization and hash-chain verification. CI and physical Android testing remain required.

### Android companion task stopping and cancellation safety

- The task dashboard exposes **Stop task** only when the backend explicitly marks the authenticated origin device as eligible and the task is non-terminal. The companion asks for a second confirmation before sending the request.
- The stop request uses the origin-device endpoint. The backend checks both account ownership and exact origin-device identity; for unowned tasks, only the originating device is accepted. A different paired device in the same account cannot stop a task it did not originate.
- Cancellation prevents new claims, skips work that has not started, invalidates a running step's claim, and rejects late execution receipts. If an OS action was already dispatched, cancellation cannot guarantee that the external action itself was physically interrupted; the affected step is marked failed with an explicitly unknown outcome instead of being reported as stopped or successful.
- Regression tests cover account/device scope, unowned origin-device scope, companion eligibility, running-claim invalidation, late receipt rejection, and preservation of already-completed tasks.
- Android CI and physical-device validation remain required before this feature is considered production-ready.
