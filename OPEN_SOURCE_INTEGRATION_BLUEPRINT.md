# CHERRY AI Open-Source Capability Integration Blueprint

## Objective
Improve CHERRY AI by selectively adapting proven open-source patterns while preserving CHERRY AI's existing backend, account isolation, task ledger, permission policy, Windows executor, Android companion, and signed execution receipts.

This document is an engineering plan, not a claim that the integrations are implemented or validated.

## Source projects to evaluate
- NOVA (vincenzo-afk/NOVA): unified tool dispatch, model orchestration, memory, vision, voice, desktop/ADB control. Inspect license before reuse.
- Aemyos (YSah44/desktop-agent-ai): Windows UI Automation, OCR and browser bridge. Do not adopt its documented token-skipping browser bridge.
- IRIS (vincenzo-afk/IRIS): observe/plan/act/verify loop and screen automation. Coordinate-based actions need CHERRY permission and verification wrappers.
- PersonalJarvis (tbckdev/PersonalJarvis): persistent specialist agents, schedules, provider abstraction, multi-agent workflow. Evaluate module-by-module, not wholesale.
- JARVIS (bertrandmbanwi/Jarvis): MCP and voice/tool patterns; Mac-specific execution is not a Windows adapter.
- Leon (leon-ai/leon): isolated tool workers, progressive context, memory and skill architecture. Check branch maturity.
- Droy (moonoops/Droy): Android runtime, agent memory and task UX. AGPL-3.0 requires legal review before code reuse.
- Orbit Assistant (lpnovi/Orbit-Assistant): Android system-assistant UX, contextual screen features and routines.
- MagicPhone (fazakis/magicphone): Android task runner, deterministic practice mode, permissions and acceptance-test structure.
- Mika (xiaoyc/mika; compare upstream wangzan101/Mika): background Android execution and task skills; validate fork divergence and device constraints.
- PhoneUse (nidhoggfgg/PhoneUse): Android accessibility/UI-tree protocol, MCP, device routing and security transport.
- Pony (oroplex/pony): relay, one-time pairing, phone harness and device/brain separation.


## License review gate (2026-12-16)

Repository metadata was checked for the named upstream candidates. Public availability is not a reuse license; verify the exact upstream LICENSE, file headers, dependencies, and required notices again before copying any implementation.

| Project | Reported license | Decision |
|---|---|---|
| NOVA (vincenzo-afk/NOVA) | No license detected | Architecture study only; do not copy code. |
| Aemyos / desktop-agent-ai (YSah44/desktop-agent-ai) | MIT | Eligible for selective Windows adapter reuse with MIT notice and compatibility review. |
| IRIS (vincenzo-afk/IRIS) | No license detected | Architecture study only; do not copy code. |
| PersonalJarvis (tbckdev/PersonalJarvis) | Apache-2.0 | Eligible for selective provider, specialist workflow and scheduling reuse with Apache notices/patent terms. |
| JARVIS (bertrandmbanwi/Jarvis) | MIT | Eligible for selective MCP/voice pattern reuse; its macOS-specific executor is not a Windows implementation. |
| Leon (leon-ai/leon) | MIT | Eligible for selective skill-worker patterns; check current branch maturity. |
| Droy (moonoops/Droy) | AGPL-3.0 | Excluded from this integration stage pending explicit copyleft/legal review. |
| Orbit Assistant (lpnovi/Orbit-Assistant) | MPL-2.0 | Eligible only after reviewing file-level copyleft and distribution obligations. |
| MagicPhone (fazakis/magicphone) | MIT (README also references Apache-2.0; verify exact LICENSE and file headers) | Candidate for Accessibility task-runner and deterministic test patterns; resolve license ambiguity before copying files. |
| Mika (xiaoyc/mika) | Apache-2.0 | Eligible for selective Android background-task patterns, subject to Android platform limits. |
| Mika upstream comparison (wangzan101/Mika) | Apache-2.0 | Compare fork divergence; choose one canonical source to avoid duplicate integration. |
| PhoneUse (nidhoggfgg/PhoneUse) | MIT | Eligible for semantic Accessibility tree, pairing and transport patterns with MIT notice. |
| Pony (oroplex/pony) | MIT | Eligible for phone/brain separation and MCP transport patterns after independent threat-model review. |

No third-party code is treated as permission to bypass CHERRY AI's account isolation, capability allowlists, approval gates, native OS consent, or signed execution receipts. External screen/UI content remains untrusted data. Integrations must be tested through CHERRY AI's own contracts before being advertised as supported.

## Integration principles
1. No wholesale repository replacement or bulk copy.
2. Read each project's LICENSE and dependency licenses before code reuse; keep attribution and required notices.
3. Model output is a proposal only; it cannot authorize execution.
4. Every action must be capability-allowlisted, account/device scoped, policy checked and approval gated according to risk.
5. Preserve CHERRY AI receipt signing/verification; external adapters must produce compatible evidence or a clearly marked unverified result.
6. Avoid shell execution of model-generated text. Keep secrets in approved secret stores and never commit credentials.
7. Prefer deterministic tests and mocked device/provider interfaces; physical-device and live-account tests are separately identified.
8. Changes must be incremental, tested, reviewed in PRs, and not merged into main automatically.

## Implementation sequence
### Stage 1 — Baseline and compatibility
- Inventory current CHERRY AI modules, tests, Android APIs, capability registry, approval flow, receipts, and provider routing.
- Create source-to-module mapping and license/notice register.
- Establish regression test baseline and identify missing acceptance tests.

### Stage 2 — Shared agent/tool orchestration
- Evaluate NOVA/PersonalJarvis/Leon patterns for tool registry, specialist agents, memory retrieval, context budget and retry/failure recovery.
- Implement only compatible, isolated abstractions behind CHERRY interfaces.
- Add tests for bounded plans, cycles/dependencies, retries, cancellation, timeouts, and permission denial.

### Stage 3 — Windows perception and execution
- Evaluate Aemyos/IRIS UIA/OCR/observe-act-verify patterns against CHERRY desktop executor.
- Improve semantic UI targeting and fresh-state verification; retain CHERRY native approvals, allowlists, and receipts.
- Test prompt injection from screen contents, ambiguous controls, stale UI, and fail-closed behavior.

### Stage 4 — Android control adapter
- Evaluate PhoneUse/MagicPhone/Mika/Droy/Orbit/Pony protocols and methods.
- Choose a supported adapter strategy for CHERRY Android (Accessibility/UI tree first; screen/coordinates fallback only with appropriate consent).
- Implement account/device binding, permissions, task serialization, timeout, cancellation, observable progress, and verification.
- Maintain CHERRY pairing and account isolation; do not adopt third-party relay or pairing without a threat-model review.

### Stage 5 — Voice, browser, memory, routines and multi-agent workflows
- Integrate suitable provider/voice/browser/MCP patterns using existing CHERRY interfaces.
- Enforce user consent and secret isolation for connected accounts.
- Add task scheduling, specialist-agent boundaries, durable memory controls and workflow tests.

### Stage 6 — Hardening and acceptance
- Unit, integration, regression, static/security checks and license review.
- Test account isolation, cross-device access denial, approval bypass attempts, replayed/expired receipts, prompt injection, secrets, and destructive-action guardrails.
- Report exact pass/fail counts and clearly separate emulator/mocked tests from physical device/live services.

## Acceptance definition
The system is not considered “complete” until each advertised capability has a documented support matrix, successful tests, explicit limitations, permission behavior, failure handling, and verifiable execution evidence. This plan does not authorize merging untested changes or claiming physical-device support without device validation.
