# CHERRY AI Phase 11 — Vision and Real-Time Awareness

Phase 11 adds privacy-aware screen observation and visual context while preserving the Phase 3–8 permission model. This document tracks the working subphase breakdown; the master roadmap's phase numbering and name remain unchanged.

## 11.1 — Sensitive-screen capture guard

- Add a conservative local pre-capture heuristic for known password manager/authenticator apps and sensitive window-title cues (credentials, recovery/verification codes, payment/banking, private keys, sign-in and OS credential dialogs).
- Reject capture before showing the OCR approval dialog when a match is found.
- Fail closed when the application identity or window title is missing.
- Keep matching entirely local; do not send window names or heuristic signals to a service.
- This guard is a defense-in-depth heuristic, not a guarantee that every sensitive screen is recognized. The existing explicit capture approval, foreground identity consistency checks, bounded OCR output, no screenshot retention, and user review remain required.

## 11.2 — Freshness/provenance-aware screen context\n\n- Attach a bounded freshness assessment per source (OCR and UI Automation) using each source's own capture timestamp.\n- Require timezone-aware timestamps and an age from zero to 30 seconds at handoff; future, malformed, missing, or stale timestamps fail closed.\n- Withhold stale source text, OCR regions, UI controls, and raw source payloads instead of leaving stale content available to downstream consumers.\n- Preserve per-source captured-at values, age/status, and a clear `context_usable` marker.\n- Screen content remains untrusted evidence and cannot authorize device actions.\n\n## 11.3 — User-visible observation lifecycle and bounded session state\n\n- Each approved screen inspection emits a lifecycle receipt (`active`, created time, expiry, session ID, and storage disclosure).\n- Retain only bounded OCR text (4,000 chars), regions (30), and controls (60) in a task-bound process-memory session; omit raw source payloads and never retain screenshots.\n- Session lifetime is capped at 30 seconds and at most 8 sessions exist per executor; a new session for a task replaces its previous one.\n- Clear task-bound session data when the task reaches completed, failed, or cancelled state; allow explicit session/task clearing and expiration pruning.\n- Lifecycle metadata is surfaced in the executor's observation result; this does not start continuous capture or bypass per-capture consent.\n\n## Validation requirements

- Unit tests cover known sensitive app identities, sensitive title cues, ordinary productivity windows, and missing identity.
- Run the complete backend/desktop test suite, web/Tauri build, and Android build for the PR's head.
- Validate on Windows with actual password manager/authentication/payment windows and normal productivity windows. Automated tests do not substitute for that manual smoke test.
- Do not infer or authorize device actions from OCR text. Screen observation remains read-only.

## Live loop slice

A consent-gated continuous capture pipeline, local Nemotron planner client, overlapping observe-act loop, streaming transcript, and transparency overlay/panel are documented in `docs/SKYDIVE_LIVE_LOOP.md`. This does not complete Phase 11: real Windows capture, multi-monitor behavior, and drive-mode executor wiring still need device validation.

## Planned next slices (working decomposition)

- 11.2 — Freshness/provenance-aware screen context for conversational requests.
- 11.3 — User-visible real-time observation lifecycle and bounded session state.
- 11.4 — Vision-to-task handoff with explicit approval and post-action verification.
- 11.5 — Cross-platform integration and privacy/security regression validation.
