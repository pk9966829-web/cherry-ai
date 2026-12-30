# CHERRY AI — Master Development Phase Roadmap

This is the canonical phase-name reference for the CHERRY AI project. When discussing project progress, plans, or the next phase, use this numbered roadmap unless the user explicitly approves a revision.

The roadmap consolidates the earlier foundation/chat work with the current browser and device-execution architecture. Older draft roadmaps used different numbering; this file is the current reference.

## Phase list

1. **Foundation and Account Connection** — Core project setup, backend/frontend connection, sign-in, account verification, and secure phone/desktop pairing.
2. **AI Brain and Chat** — Reliable AI provider integration, chat experience, conversation context, provider fallback, and shared assistant response pipeline.
3. **Browser Intelligence** — Safe web research, page understanding, isolated browser sessions, contextual approvals, browser task tracking, and chat/voice research integration.
4. **Full Device Execution** — Permissioned Windows execution, application launching, keyboard/mouse interaction, screen-aware app workflows, file operations, browser-to-desktop handoff, and verified execution receipts.
5. **Advanced Voice Intelligence** — Natural speech input/output, low-latency conversation, interruption handling, multilingual interaction, and voice-driven assistant actions.
6. **Personal Memory and Intelligence** — User-controlled long-term memory, preferences, useful history, contextual recall, and privacy-aware personalization.
7. **Autonomous Task Orchestration** — Multi-step planning, task decomposition, scheduling, delegated execution, progress tracking, recovery, and completion verification.
8. **Android and Mobile Control** — Permissioned Android actions, mobile app/device workflows, notifications, and coordinated phone/PC experiences.
9. **Connectors and External Services** — Secure integrations with supported email, calendar, files, productivity tools, and other external services.
10. **Call Intelligence** — Call screening, consent-based AI receptionist, live conversation, call summaries, and follow-up actions.
11. **Vision and Real-Time Awareness** — Screen observation, visual understanding, real-time context, and user-authorized assistance based on what is visible.
12. **Security, Permissions, and Trust** — Account/device isolation, least-privilege capabilities, explicit approvals, audit trails, secret handling, and security hardening across the product.
13. **Production Infrastructure and Reliability** — Deployment readiness, monitoring, backups, performance, resilience, testing, and operational reliability.
14. **CHERRY AI Ecosystem and Expansion** — A cohesive cross-device assistant experience, extensible skills/capabilities, integrations, and future platform expansion.

## Current project position

- **Current active focus: Phase 3 — Browser Intelligence.**
- Phase 3 has a working foundation for bounded research and isolated browser actions, but approval UX, authenticated owner identity/account scoping, unified execution receipts, and complete chat/voice/desktop action dispatch still need to be finished and verified.
- **Phase 4 — Full Device Execution** is in progress, not complete. The paired Windows executor exists, and live drive mode now sends gated steps to that executor, including window, clipboard, dialog, and find-on-page skills. Real click/type/scroll behavior, native consent, and device receipts still need Windows validation.
- **Phase 11 — Vision and Real-Time Awareness** is in progress, not complete. The live loop has consent-gated capture, SSE planner streaming, planner timing, goal tracking, overlay highlights, panel narration, recovery checks, a session timeline, settings, planner memory, suggest-only screen hints, and a 10-scenario CI eval harness. See `docs/SKYDIVE_LIVE_LOOP.md`. Phase 11 stays open until real Windows capture, DPI/multi-monitor alignment, hosted audio input, and spoken barge-in are verified on hardware.
- A phase is not considered complete merely because its code exists or a narrow CI workflow passes. Completion requires the relevant security checks, integration tests, and device/platform validation for that phase.

## Roadmap maintenance rule

Keep the phase numbers and names stable. If scope or sequencing needs to change, update this file deliberately and preserve a clear record of the change. Do not silently renumber phases during ordinary implementation discussions.
