# CHERRY AI Phase 5 — Screen-Aware Computer Control

Status: **In progress — initial Phase 5.1 screen context, Phase 5.2 exact-label UI control execution, and Phase 5.4 OCR phrase + UIA control verifiers implemented; CI and Windows acceptance pending**
Working branch: `feature/cherry-phase5-screen-intelligence`
Base: `feature/cherry-phase4-device-execution` at the Phase 4 draft PR head.

## Objective

Move CHERRY AI from isolated screen-reading primitives toward a reliable screen-aware interaction loop. Phase 5 builds on Phase 4's local OCR, Windows UI Automation, paired-device approval, and desktop executor; it must reuse those foundations rather than create a second executor or task ledger.

## Work packages

### 5.1 Screen Understanding

Implemented in the current branch:
- Adds `screen.inspect_context`, a single task capability that gathers local OCR and Windows UI Automation observations.
- Keeps each source separately consented: the existing OCR and UIA adapters each display their own native Windows confirmation.
- Preserves OCR confidence and window-relative pixel regions, plus UIA element IDs and absolute screen-pixel bounds.
- Adds per-source capture timestamps, source availability/errors, explicit coordinate-space metadata, and source provenance.
- Composes text and controls only when both source window titles match exactly. If they disagree, the combined fields are withheld while the original source observations remain available for diagnosis. If only one source succeeds, its own data is retained without pretending the missing source agrees.
- Does not retain or upload screenshot bytes; only the existing bounded OCR text/regions and UIA labels/controls are returned.
- Adds one-hour sensitive receipt redaction by registering the new capability in the runtime's sensitive-receipt policy.
- Adds planner allow-list and argument validation for the no-argument capability.

Accuracy limits:
- OCR may misread text; consumers must use confidence scores and should not treat low-confidence text as fact.
- UI Automation only exposes controls an application makes accessible.
- The two sources are captured separately, not from one atomic frame. A matching title is only a consistency hint, not proof of identical window identity.
- Screen text is untrusted data and never authorizes an action.
- Observation collection is not proof that an application action succeeded.

Validation:
- Added pure composition tests for matching windows, mismatched windows, partial source failure, coordinate provenance, and malformed input.
- Automated test execution, CI, and real Windows interactive acceptance are still pending.

### 5.2 Visual Computer Control

Initial implementation in progress:
- Adds `device.ui.click_named_element` so a direct user request such as "click Save" can target an accessible control without requiring the model to invent an element ID or screen coordinate.
- The target label must be explicit and between 1 and 160 characters; an optional control type must be from the supported UIA whitelist.
- Matching is exact after case-folding and whitespace normalization only. No fuzzy matching, OCR-derived coordinate guessing, or nearest-control heuristics are used.
- The live foreground UI tree is scanned with hard bounds. The requested label must resolve to exactly one safe, visible, enabled control; missing or ambiguous matches fail closed.
- Consequential labels are blocked in both planner validation and the local UIA adapter.
- The action is high-risk and non-reversible. It requires originating-device approval and a second native Windows confirmation showing the exact control and bounds.
- The executor re-scans the UI tree after confirmation and requires the same control identity and foreground window before dispatch.
- The receipt confirms Windows input delivery only. It does not claim the application completed the requested operation.

Remaining for 5.2:
- Add target-resolution quality tests across duplicate labels, nested controls, localized labels, and UI changes during approval.
- Add bounded screenshot/OCR fallback only where UIA exposes no usable control, with explicit user consent and no guessed click.
- Validate on real Windows apps and record app-specific limitations.

### 5.3 Intelligent Browser Automation
Planned: reconcile and reuse the separate Phase 3 browser foundation; do not duplicate browser sessions or bypass account-scoped approvals.

### 5.4 Visual Verification

Initial implementation:
- Adds the approval-gated desktop capability `screen.verify_text` for an explicit user-provided expected phrase, optional exact foreground executable name, and a configurable OCR confidence floor (35–95; default 70).
- Performs a fresh unified screen observation through the existing local OCR/UIA adapters; screenshot bytes are not retained.
- Verifies a contiguous exact token phrase, normalized only by case-folding and punctuation/whitespace tokenization. Fuzzy matching is not used.
- Requires every matched OCR token to meet the selected confidence floor. It records the lowest matched token confidence and occurrence count.
- Optional app binding checks the foreground executable name exactly (case-insensitive); mismatches fail closed.
- Distinguishes phrase absence, low confidence, and wrong foreground app in the verification receipt. Failed verification returns task-step failure rather than a success claim.
- The planner may add this as a later sequential step only when the user specifies a concrete expected visible outcome; it must not invent success criteria.
- Adds `screen.verify_control` as a UI Automation-based alternative: checks that one exact, case-insensitive/whitespace-normalized accessible label resolves to exactly one visible, enabled control; optional control type and foreground executable bindings further narrow the match.
- The UIA verifier uses a separate native Windows consent prompt, and checks opaque foreground-window identity before and after enumeration. It never clicks the target.
- Missing, duplicate, disabled, hidden, mismatched-app, or focus-changed cases fail closed. UIA checks are preferred for exposed native controls; OCR phrase checks are for explicit textual outcomes. A truncated UIA enumeration also fails closed: it cannot establish uniqueness, even when the visible partial list contains exactly one matching label. A regression test covers this boundary.

Remaining for 5.4:
- Add a result-bound verification handoff for cases where the exact target phrase is obtained from an earlier executor result rather than supplied explicitly by the user.
- Add live Windows app acceptance and verify behavior against apps that expose different UI Automation accessibility patterns.
- Add visual change-detection with conservative thresholds, bounded image processing, and explicit local capture consent.

### 5.5 Autonomous Task Execution

Initial sequencing integration:
- Reuses Phase 4's durable AgentRuntime queue and ordered-step claim model; Phase 5 does not add a parallel task ledger.
- Adds an integration test for a two-step desktop workflow: exact-label UI click followed by a separately approved screen verification checkpoint.
- Later-step approval is refused until every earlier step is completed; the desktop executor cannot claim the verifier step before the action step finishes.
- A failed visual verification marks the task failed and prevents any later step from being advertised as ready.
- Adds a recovery test for a stale claimed click step: the original executor loses its claim, a second paired executor can reclaim only after the lease expires, and the original executor's late result is rejected. The prior origin approval is preserved for the same exact step while the task remains valid.
- Task receipts preserve the distinction between click input delivery and independent screen phrase verification.
- Android origin-device updates now emit deduplicated progress notifications for active tasks, including completed/total step counts and a separate approval-needed message; terminal notifications replace the progress notification for that task.
- Adds an origin-device cancellation endpoint: only the authenticated task-origin device from the same account can cancel its task. The task-update feed includes origin device identity; Android filters the chooser to this phone and uses a two-stage selection/confirmation UI, clearly warns that already-dispatched PC actions may continue, and marks cancellation notifications idempotently.
- The existing runtime's bounded retry policy remains limited to its registered idempotent low-risk capabilities; screen capture and UI click are not automatically retried.

Remaining for 5.5:
- Implement safe result-bound argument handoff for outputs from prior verified steps, with strict allow-listed JSON paths and size/type constraints.
- Add in-app task checkpoint UI and cross-platform cancellation acceptance; Android now has notification-level progress/approval checkpoints and origin-device cancellation.
- Add explicit recovery tests for executor restart between action and verification, duplicate result submission, and interrupted task cancellation; stale-lease recovery is now covered in the sequential checkpoint test.
- Add partial-completion summaries that identify completed, failed, skipped and unverified actions without overstating outcomes.

### 5.6 Security and User Approval

Initial coverage extended:
- The new screen verification capability is medium-risk, permission-gated, origin-device approval-gated, and requires a separate local Windows consent for fresh OCR.
- Expected phrases, exact UI control labels and optional executable bindings are marked as sensitive task arguments and redacted when the task expires.
- Verification evidence is included in the one-hour sensitive receipt retention policy.
- Planner and executor validate the phrase length, optional app-name length, confidence floor, allowed argument keys, and reject control characters.
- Added retention tests for redacting expected screen phrases on expiry.
- Origin-device task cancellation is account-scoped and binds the authenticated device to the exact task origin; API tests reject same-account non-origin devices and cross-account devices.
- Android now exposes a pending-approval review surface that shows the exact task, capability and arguments before the user chooses approve or reject; approvals submit the backend's confirmation digest, and rejection is explicitly user-driven.
- Origin rejection allow-list now includes Phase 5 screen-context, OCR/UIA verification and exact-label click capabilities; API tests cover listing, approval and rejection for these new capabilities.

Remaining for 5.6:
- Verify approval invalidation under cancellation, device revocation, and foreground identity changes in the complete phone-to-desktop flow.
- Exercise account isolation, expired evidence purge while backend idle, and user-visible audit receipts.
- Complete Android/Windows real-device approval UI acceptance, including stale-digest changes and rejection notification behavior.

## Non-goals and release gates

- No unrestricted shell, silent screenshot upload, credential entry, payment submission, or destructive UI actions.
- Do not merge this branch until Phase 5 checks pass and Windows acceptance is recorded.
- Phase 4 PR #72 and Phase 3 PR #70 remain separate and must not be merged or rewritten as part of this work.


## Phase 5 continuation — 2026-12-03

A browser-integration contract test was added on the Phase 5 branch. It verifies that Phase 5 reuses the existing browser-target capability registry, keeps browser capabilities off the Windows desktop executor, preserves approval requirements for browser mutations, and rejects unexpected arguments for read-only browser operations.

This is an integration-boundary regression test, **not evidence that the full Phase 3 browser workflow is dispatched end-to-end through the Phase 5 task planner**. Phase 3 PR #70 remains a separate draft and explicitly records trusted approval UX, unified verified task receipts, and full chat/voice/desktop dispatch as outstanding. Those dependencies must be reconciled before 5.3 can be marked complete.

Latest continuation commit: `ccc525791d32e2a8c056025d4f6e93131afcbf52`.

Validation: backend job passed on workflow run `47169001431`; Windows desktop test job was still in progress at the time of this update. The new test is included in the next branch-head CI run and is not yet independently validated.


### Phase 5.5 cancellation hardening — 2026-12-03

- Cancelling a task now invalidates active execution claims, clears their claim lease, marks the in-flight step as failed/indeterminate, and records a content-minimized cancellation audit event.
- This deliberately does **not** claim that an external OS/browser action was physically interrupted. A late worker result is rejected because the task is terminal.
- Added regression coverage for cancellation during an active desktop claim, task progress reconciliation, audit evidence, and late-result rejection.
- Commits: `90d637c` (runtime) and `5c91179` (regression test).


### Phase 5.6 account-scoped device revocation and approval rejection — 2026-12-03

- The paired-device revocation endpoint now authenticates a paired device, scopes the target lookup to that device's account, and returns a non-disclosing 404 for devices outside the account.
- Revoking a device immediately cancels its still-active origin-device tasks, invalidating pending approvals and running task claims instead of waiting for a worker's next claim poll.
- Added API regression tests for cross-account revocation denial, cancellation of origin tasks after revocation, and the ability to reject a pending browser verification approval.
- Browser approval rejection now covers the same browser mutation/verification capabilities that can be approved; previously the origin rejection allow-list omitted browser verification and several Phase 5 approval-gated capabilities.
- Commits: `ebb439a` (account-scoped revocation), `3158d5d` (revocation regression tests), `5524992` (approval rejection allow-list), `52d1fd3` (browser rejection regression test).

Validation: these changes are committed to the Phase 5 branch; current-head CI is pending. This does not complete the full Phase 3 browser dispatch/session integration or replace real Windows and Android acceptance.
