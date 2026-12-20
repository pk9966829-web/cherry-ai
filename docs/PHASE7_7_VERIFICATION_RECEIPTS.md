# CHERRY AI Phase 7.7 — Verification, Completion Receipts & Final Integration

## Outcome verification
- Steps may opt into verification_required=true only when an expected_outcome is supplied.
- Executor acceptance and outcome verification remain distinct. A successful action receipt moves a verification-required step to awaiting_verification rather than completed.
- Dependent steps remain blocked until independent evidence is submitted through the verification endpoint.
- Evidence is bounded, requires an allow-listed local screen-verification method, non-empty observable detail, and a timezone-aware observation timestamp no older than five minutes (with a small clock-skew allowance). The submitting paired device must hold the step claim and have the corresponding verification capability. Account-linked executor devices may verify tasks belonging to the same account.
- Verification evidence is recorded in the step receipt and tamper-evident audit ledger.

## Completion receipt
- A task_completed audit event is appended only when the runtime reaches completed state.
- The API task snapshot derives a completion receipt from the durable task/step receipts and task_completed event hash.
- The completion receipt includes per-step execution and verification outcomes and SHA-256 digests, not raw private evidence. Steps not explicitly marked verification_required can complete on a successful executor receipt; their outcome_verified flag remains false rather than overstating what was observed.
- The receipt hash binds the task ID, completion event hash, and step-result digests. Audit-chain verification remains independently available.

## Checkpoint integration
- A completed checkpoint prevents new step claims immediately, while already-running independent work is allowed to settle.
- The task pauses against the actual checkpoint step ID once active work settles; resuming remains restricted to the originating account/device policy in Phase 7.6.

## Final acceptance
Local full-suite validation and Android/Windows paired-device acceptance are intentionally deferred until all Phase 7 branches are complete, then performed together against the stacked PR chain.
