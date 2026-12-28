# Opensky 0.9.18 → CHERRY AI integration audit

**Status:** source audit and integration plan; no third-party runtime code has been copied in this commit.
**Target baseline:** CHERRY AI `main`, tree `f548d492f5ab1c7e36d068eb18637e76e810fe7c` (inspected 2026-12-27).
**Reference source:** user-supplied `opensky-main.zip`, package version 0.9.18, MIT License; upstream `saadkamal/opensky`.
**Branch:** `integration/opensky-capability-adoption`.

## Executive decision

Do not transplant Opensky as a second desktop application and do not replace CHERRY AI's Tauri/Python/Android architecture with Electron. Adapt selected engineering patterns into the existing CHERRY AI contracts.

Opensky is a focused, foreground desktop operator. CHERRY AI is a broader account-bound assistant with a backend task ledger, multi-agent orchestration, browser research, a Windows executor, Tauri desktop shell, and Android companion. The projects overlap heavily in desktop perception and action, but have different product boundaries. CHERRY AI should retain its identity, interface, account model, task/receipt pipeline, paired-device model and existing product capabilities.

## Source facts from the supplied archive

- Package: Opensky 0.9.18; Electron; plain JavaScript; MIT license.
- Product guide describes 14 built-in desktop actions, voice and typed commands, screen observation, clicking/typing, approvals, Stop/takeover, pointing overlays, numbered controls, local workflows, screenshots/recordings, provider choices and local AI.
- Its architecture separates a privileged main process (decision/action) from limited UI windows and preload bridges.
- A monotonically increasing request epoch invalidates old asynchronous work after Stop or a new request.
- Its Windows implementation uses a small native helper for UI Automation and input. Its documented supported platforms include macOS, Windows and selected Linux desktop environments.
- It includes local Whisper speech recognition and optional local vision inference; cloud/live providers have separate data flows.
- The guide explicitly documents unfinished/limited areas. The source must not be represented as universally complete or cross-platform parity.

## CHERRY AI baseline already present

Inspected on CHERRY AI `main`:

- `desktop/executor.py`: paired Windows executor; capability allowlist; no model-generated shell execution; device credentials in Windows Credential Manager; signed P-256 receipts; task claim/result acknowledgement; bounded polling and cancellation checks.
- `desktop/ui_automation.py`: Windows UI Automation semantic element discovery and consent-gated named clicks; safe control types and blocked consequential labels.
- `desktop/screen_vision.py`, `screen_context.py`, `screen_observation_lifecycle.py`, `screen_privacy.py`, `screen_verification.py`: foreground OCR, source provenance, freshness, privacy lifecycle and post-action verification.
- `backend/agent_runtime.py`, `agent_api.py`: account/device-scoped tasks, task state, approvals, device capabilities, execution evidence and specialist orchestration contracts.
- `backend/browser_agent_*.py`: public web research plus a separate browser-action policy/approval design. Browser interaction endpoints currently fail closed with HTTP 410 until account-bound approval and receipt integration is complete.
- `backend/agent_skills.py`: instruction-only SKILL.md discovery. Skills do not grant capabilities or execute bundled scripts.
- `backend/voice_api.py`: authenticated paired-device voice turns; API receives recognized transcript, not raw microphone audio.
- `backend/orchestration/provider_workers.py`: provider-backed specialist worker abstraction.
- `screen ai/src-tauri/src/lib.rs`: Tauri desktop shell and fixed allow-listed native targets.
- Android companion includes task, device-claim, receipt, screen-understanding and paired-account components.

This means many Opensky ideas are not missing wholesale. The integration work should target the gaps and strengthen existing contracts rather than create duplicate subsystems.

## Capability comparison and decisions

| Opensky capability/pattern | CHERRY AI evidence | Decision |
|---|---|---|
| Foreground screen observation and OCR | `desktop/screen_vision.py`, `screen_context.py` | Already present. Compare image capture quality, multi-monitor/window identity and privacy lifecycle; improve only where tests demonstrate a gap. |
| Semantic control discovery and named click | `desktop/ui_automation.py`, `device.ui.click_named_element` | Already present. Reuse Opensky's strict uniqueness, completed-scan and stale-target invalidation ideas only where CHERRY tests lack them. |
| Observe → act → verify | Screen context and verification modules; signed result receipts | Already present in CHERRY form. Strengthen verification evidence; never treat a dispatched click as success. |
| Approval and risk checks | CHERRY task approval, browser policy and named-click consent | Preserve CHERRY account-bound approval. Do not port Opensky's approval UI as an alternate authority. |
| Stop / takeover / cancellation | Executor stop event and task liveness checks | High-priority audit. Adopt epoch/generation invalidation so stale model/provider/vision work cannot dispatch after Stop or a newer request. Tie it to task cancellation and device claim generation. |
| Voice / local Whisper | `backend/voice_api.py` accepts transcripts; platform clients handle capture/transcription | Candidate gap. Build a pluggable local speech adapter and streaming/turn lifecycle only after inspecting the current desktop voice client and provider settings. Keep raw audio local by default and document opt-in remote audio. |
| Live voice + screen conversation | Existing voice API and screen context, but no proof from this source audit of an Opensky-equivalent desktop live-session transport | Candidate gap. Define consented session lifecycle, bounded frame cadence, stop-on-session-loss, provider isolation and audit receipts. |
| Local vision model / offline mode | OCR is local; provider worker is cloud/provider oriented | Candidate gap. Add optional local vision provider behind existing provider interface; no silent cloud fallback from private/offline mode. |
| Browser research | `backend/browser_agent_api.py` supports read-only search/read/research | Already present. |
| Browser interactive control | Browser action routes explicitly disabled with HTTP 410 | Confirmed implementation gap. High priority: route browser actions through account-bound tasks, contextual approval, exact target binding, fresh DOM re-identification, cancellation and signed receipts. Never bypass the 410 guard until the complete contract and tests land together. |
| Reusable deterministic workflows | Agent skills are instruction-only; task plans and schedules exist | Partial. Add a deterministic workflow format/replay engine only if it uses capability IDs, typed parameters, per-step approval, state assertions and fail-closed cancellation. Skills remain non-executable instructions. |
| Pointing overlays and numbered controls | Screen inspection exists; no confirmed equivalent overlay/numbering feature in inspected paths | Candidate feature. Optional UX improvement, not a prerequisite for core reliability. Use CHERRY UI and keep marks non-interactive. |
| Local command bar, tray presence, global shortcut | Tauri shell exists; full Opensky bar parity not established | Evaluate against existing CHERRY UI requirements; do not copy the Opensky UI. |
| Provider connectors | CHERRY has provider routing and specialist workers | Keep existing provider chain; add local/live providers through adapters with explicit data-flow disclosure. |
| Cross-platform native desktop control | Inspected executor is Windows-specific; Tauri shell exists | Do not claim macOS/Linux parity. First make Windows robust; separately design native adapters if those platforms are product requirements. |

## Recommended implementation sequence

### P0 — Safety and cancellation correctness
1. Add request/task generation (epoch) invalidation across planner, provider calls, screen capture, approval wait and executor dispatch.
2. Ensure Stop, task cancellation, account logout, device revocation and new-request replacement invalidate pending work.
3. Add race tests proving no input or receipt is emitted after invalidation; prove stale approvals cannot be reused.
4. Keep every action inside CHERRY capability allowlists and signed receipt pipeline.

### P1 — Finish browser interaction safely
1. Replace the disabled 410 browser interaction path only through the existing account-bound task ledger.
2. Bind approval to account, origin device, browser session, action, exact target, text value and current page identity.
3. Re-identify the target immediately before action; reject ambiguous, changed, stale or consequential targets.
4. Verify the outcome independently; emit signed receipts; make Stop/cancel interrupt pending actions.
5. Add prompt-injection, cross-account, stale DOM, replay, expiry and approval-bypass tests.

### P2 — Local voice and live session
1. Inspect the actual Tauri voice UI and current Android speech implementation before choosing shared abstractions.
2. Add a local speech engine interface (Whisper or compatible) with bounded audio buffers and explicit start/stop.
3. Keep microphone capture and transcription local by default; never upload raw audio unless the user selects a provider/session that requires it and sees a disclosure.
4. Add live session state machine, consent indicator, frame/audio cadence limits, disconnect cleanup and no-fallback private mode.
5. Test device loss, permission denial, model unavailable, provider timeout and Stop during inference.

### P3 — Optional local vision and deterministic workflows
1. Add local vision behind the provider abstraction with explicit hardware/resource budgets and no hidden network calls.
2. Add deterministic local workflows with typed variables and explicit state assertions; never let user-provided values become commands.
3. Add overlays/numbering only if user testing shows value and the overlay cannot intercept clicks.

### P4 — Cross-platform and distribution
1. Keep Windows native helper signed and least-privileged.
2. Treat macOS Accessibility/Screen Recording and Linux portal/Wayland integrations as separate adapters.
3. Verify dependency licenses, build provenance, signing and update integrity.

## Required test gates

- Cancellation: Stop during planning, model wait, OCR, approval, typing batch, browser action and verification.
- Target integrity: focus/window changes, duplicate labels, stale UI tree, partial scans, off-screen controls and changed page identity.
- Authorization: account A cannot read or execute account B tasks; revoked device and expired approval fail closed.
- Receipts: no success without independent verification; tampering, replay and wrong task/step IDs are rejected.
- Browser: malicious page instructions are untrusted; no form submit/purchase/send/delete; navigation and typing are approved and target-bound.
- Voice/privacy: raw audio not uploaded by default; no recording after Stop; clear indicator and provider disclosure; private mode never falls back to cloud.
- Resource use: bounded CPU/GPU/RAM, capture cadence and queue size; idle state has no continuous expensive screen/model polling.
- Regression: existing CHERRY backend, desktop, Android, pairing, task ledger, account isolation and UI tests pass.

## License and attribution

The supplied Opensky archive includes an MIT license. Any code copied or adapted from it must retain the copyright and permission notice in the relevant distribution/third-party notices. This audit intentionally copies no Opensky implementation code. Verify dependency and embedded binary licenses separately before distribution.

## Scope and honesty

This is not a promise to copy every Opensky feature. Some features are platform-specific, intentionally limited, or unnecessary for CHERRY AI. “Implemented” means code, tests and integration on the actual target branch; “passed” means tests ran against the exact commit. Physical Windows/Android checks remain separate from mocked CI tests.
