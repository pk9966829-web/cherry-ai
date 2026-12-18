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

1. **Live observation transport:** no reviewed native command currently returns a bounded desktop screenshot to the agent loop. The existing `screenshot` target launches the Windows snipping experience; it is not a machine-readable observation API.
2. **Visual grounding:** coordinates need to be tied to a timestamped screenshot, display geometry, DPI scale, and target window. Stale coordinates must be rejected.
3. **Observe-act-verify orchestration:** actions need to be executed one at a time, followed by a fresh observation and a specific success check. An accepted Windows input event is not proof that an app completed the task.
4. **Interruptibility:** voice stop/cancel must invalidate queued actions and stop the next action before it is dispatched.
5. **Consent and privacy:** capture must be user-initiated or visibly active, show a clear observing indicator, provide pause/stop controls, and avoid silently capturing password managers, payment pages, or other sensitive content.
6. **Recovery:** transient UI changes should trigger a fresh observation and bounded retry, never blind repeated clicks.

## Required architecture

- **Desktop observation adapter (Tauri/Windows):** explicit start/stop capture; bounded image dimensions and payload size; capture timestamp; virtual-screen geometry; monitor/DPI metadata; no background recording by default.
- **Perception layer:** OCR plus visual element detection; return structured elements with bounding boxes, confidence, and observation ID. Never expose raw screenshot content in ordinary logs.
- **Planner:** convert user intent into a short sequence of typed actions and expected outcomes. Reject unsupported or ambiguous actions rather than inventing coordinates.
- **Policy gate:** classify read-only, reversible, and consequential actions. Require explicit confirmation for sending, purchasing, deleting, publishing, installing, account/security changes, and other consequential actions.
- **Executor:** allow-listed native actions only; bind every coordinate action to the latest observation ID and foreground window; enforce timeouts and cancellation.
- **Verifier:** capture a new observation and check the expected state. Record whether verification succeeded, failed, or was unavailable.
- **Audit:** retain minimal task metadata and signed receipts; never store screenshots or typed secrets in receipts.

## Delivery sequence

### C1 — Safe observation
- Add a native Windows screenshot command with explicit invocation, size limits, timestamp and monitor geometry.
- Add tests for unsupported platforms, invalid dimensions, oversized output, and capture errors.
- Add a visible observing state and a reliable stop action before enabling repeated capture.

### C2 — Grounded actions
- Extend mouse actions to accept observation IDs and target-window identity.
- Reject stale observations, changed foreground windows, out-of-bounds coordinates, and ambiguous targets.
- Keep local approval prompts for actions that change app state.

### C3 — Closed-loop task runner
- Execute a single action, capture again, verify the expected outcome, then continue.
- Support cancellation between every action and on focus changes.
- Add bounded retries only after a fresh observation.

### C4 — Voice and UI integration
- Connect the voice companion to start/pause/stop and task status.
- Show the current observation state, target application, pending approval, and verification result.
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

This document records the verified foundation and implementation gates. It does not claim that live screenshot capture, visual grounding, or the closed-loop runner has been implemented. Those are the next code deliverables and must be tested on a real Windows desktop before being marked complete.
