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
2. **Grounding:** OCR/UI Automation observations carry foreground identity, timestamps, bounds and coordinate provenance. Named UIA clicks re-identify the exact live control. Raw mouse coordinates are still not cryptographically or structurally bound to a specific observation and must not be generated from guessed screen positions.
3. **Observe-act-verify:** the durable task runner claims and executes one step at a time. Explicit OCR, control and screen-change verification capabilities exist. However, a mouse/keyboard delivery receipt only proves Windows accepted the input; the planner does not yet force a fresh state verification after every state-changing action.
4. **Interruptibility:** task cancellation and executor stop signaling exist between steps. A unified visible stop control and guaranteed interruption of every in-progress native operation still need end-to-end validation.
5. **Consent and privacy:** OCR/UIA paths have per-operation local Windows consent and sensitive-foreground checks. The new screenshot is user-initiated, and the companion now exposes an authenticated control to clear recent local image files. Whole-display capture still needs a stronger sensitive-content warning. The local screen pipeline keeps a bounded recent-frame window for context.
6. **Recovery:** task checkpoints and bounded recovery foundations exist. Screen-specific recovery must always re-observe and verify before retrying; no blind coordinate retry is acceptable.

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
- [ ] Add automated tests for unsupported platforms, invalid dimensions, oversized output, and capture errors.
- [ ] Run and record a Windows Tauri build plus real-display capture test. These cannot be performed in this GitHub editing session.
- [ ] Add continuous-capture pause/stop controls before enabling repeated native capture.

### C2 — Grounded actions
- [x] Reuse the existing foreground OCR and Windows UI Automation observation adapters.
- [x] Reuse short-lived observation sessions and task-bound screen-change baselines.
- [x] Expose unified screen inspection, exact text/control verification and safe named UI clicks through the paired-device task API.
- [x] Keep exact UIA target re-identification and native Windows consent before UI mutations.
- [ ] Bind raw mouse coordinates to an observation/session ID and reject stale or changed-window coordinates.

### C3 — Closed-loop task runner
- [x] Reuse the durable task ledger, sequential device claims, per-step approval and signed execution receipts.
- [x] Expose independent OCR, exact-control and screen-change verification steps to the task API.
- [x] Clear task-bound observation sessions and screen-change baselines when tasks terminate.
- [ ] Automatically require a fresh verification step after every state-changing UI action where a meaningful criterion is available.
- [ ] Add screen-aware, bounded recovery that always re-observes before retrying.

### C4 — Voice and UI integration
- [x] Reuse the paired-device voice route and existing companion planner.
- [x] Authenticate one-shot screen upload with the paired desktop credential and resolve the owning account server-side.
- [x] Show live task state, current step and pending-approval status in the existing companion UI; allow the originating paired desktop to request task cancellation.
- [ ] Show target application and verification evidence in the companion UI; validate stop behavior against in-flight native actions.
- [ ] Validate the complete flow on a real Windows desktop with multiple apps and display configurations.
- Preserve the existing CHERRY AI product name, visual design, and Android pairing behavior.

## Acceptance tests

- No screenshot is captured before explicit user start; stop prevents subsequent captures.
- Capture metadata matches actual monitor geometry and timestamps are monotonic.
- Oversized screenshots are rejected or safely downscaled before transport.
- An action referencing an old observation is rejected.
- A target-window/focus change cancels the pending action.
- A declined approval sends no input.
- A successful OS input is reported as dispatched, not as task success, until a fresh observation verifies the expected result.
- Cancel prevents all later queued actions.
- Consequential actions require explicit per-action confirmation.
- Logs and receipts contain no screenshot bytes, passwords, or typed secret content.
- Windows build, backend tests, and existing frontend/Android CI remain green.

## Current status

Native one-shot Windows screen capture and its voice-companion UI are implemented on this branch. The user must explicitly press “Observe screen once”; the image is previewed locally and submitted as a single frame to the local backend. The upload now uses the paired desktop credential, and the backend resolves the account from the authenticated device rather than trusting a client-supplied account identifier. No continuous native capture or autonomous screenshot-coordinate clicking is enabled.

The branch now exposes the existing OCR/UIA inspection, verification and safe named-control click capabilities through the paired-device task API, with server-side schema/risk checks. Remaining work is raw-coordinate observation binding, automatic post-action verification, screen-aware recovery, target-application/verification detail in the companion UI, stronger whole-display sensitive-content protection, and real Windows hardware validation. Automated CI and a real Windows Tauri build/capture test must pass before this can be called complete.
