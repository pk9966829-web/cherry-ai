# CHERRY AI Phase 14.13 — Ecosystem Security Audit

## Scope and trust boundaries

This review is scoped to the Phase 14 integration branch. It documents security controls and automated evidence; it is not a penetration-test certification.

| Boundary | Security control | Regression evidence |
|---|---|---|
| Account session → account APIs | Identity/session authority, ownership checks | Phase 14.2 session tests and account-isolation tests |
| Paired device → task claim | Paired-device auth, account ownership, platform/capability grants, active claim transaction | Phase 14.5 concurrent claims; Phase 14.13 claim-owner denial |
| Task planner → execution | Decomposition schema and deterministic capability policy assessment; runtime remains authoritative | Phase 14.10 policy tests and planner tests |
| Consequential operation → executor | Explicit approval required by capability policy and task runtime | Existing approval/checkpoint tests |
| Executor → backend receipt | P-256 signature, freshness, exact account/device/task/step/capability/argument context, receipt-ID consumption | receipt_security tests and runtime receipt-replay tests |
| Task ledger → client | Append-only hash chain; owner-scoped paginated events and integrity verification | Phase 7.4 ledger tests and Phase 14.13 API isolation |
| Task outcome → user report | Execution success distinct from independent verification; trust-summary exposes bounded evidence state | Phase 14.11 and task-presentation tests |
| Voice / connector → account state | Account-bound context, least-scope OAuth validation, explicit confirmation for consequential writes | Phase 14.6 voice, Phase 14.8 connector, and adjacent isolation tests |
| Execution claim load → worker | Bounded in-process semaphore, bounded wait, 503 + Retry-After on overload | Phase 14.12 saturation and release tests |

## Adversarial regression checks

- Task event pagination, hash-chain verification, and trust summary reject cross-account reads.
- A paired device from another account cannot claim a task; the step remains pending.
- Signed receipts reject tampering, wrong account/device/task/step/capability/argument digest, invalid keys, and stale expiry.
- Receipt IDs are consumed transactionally to prevent reuse across result submission.
- Unknown capability, unsupported platform, and missing permission policy fail closed during proposal assessment.
- Ambiguous dispatched actions are guided to stop-and-verify rather than replay.
- Connector OAuth grants are rejected when requested scopes are missing, unverifiable, or excessive.
- Memory clear and retrieval are account-scoped; expired memory rows are purged from the owner’s memory store.

## Residual risks / environment-dependent checks

- The claim semaphore is per backend process/worker; it is not a distributed global concurrency quota.
- The current planner policy assessor is a deterministic preflight, not an independent formal policy engine. Runtime and native device checks remain mandatory.
- External provider compromise, OAuth provider behavior, production secret rotation, DNS/HTTPS, SMTP deliverability, backup restoration, and physical Windows/Android native behavior cannot be proven by unit tests.
- A full adversarial penetration test, production configuration review, and real-device permission/approval replay tests remain release activities.

## Security acceptance status

Automated regression checks are wired into the Phase 14 contract workflow. Check the current GitHub Actions run for actual pass/fail evidence. Do not mark production or physical-device checks complete based solely on CI.
