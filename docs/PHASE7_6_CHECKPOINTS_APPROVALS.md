# CHERRY AI Phase 7.6 — Checkpoints, Approvals & Safety

## Checkpoint contract
- A task step may opt into checkpoint_after=true. The value is validated as a boolean and persisted with the step.
- When a checkpoint step completes with a successful execution receipt and later work remains, the runtime atomically pauses the task and records the checkpoint step ID.
- Device workers cannot claim further steps while the task is paused.
- Continuation requires an explicit authenticated request from the originating paired device, in the same account. The API checks both account ownership and origin-device identity.
- The runtime independently verifies the checkpoint step is completed and its receipt has execution_success=true before resuming.
- Reaching and resuming checkpoints are appended to the tamper-evident task event ledger.
- Tasks without checkpoint metadata retain existing behavior. Existing databases receive additive schema migrations.

## Safety boundaries
- Checkpoints are explicit plan metadata; model-generated text cannot silently override runtime authorization.
- Checkpoint resume does not bypass per-step approval requirements, capability allow-lists, dependency receipt gates, or device/account checks.
- A checkpoint is not an outcome-verification claim. Strong final-state verification remains Phase 7.7.

## Tests
From backend:
```powershell
py -3.12 -m pytest tests/test_phase7_6_checkpoints.py tests/test_phase7_5_retry_recovery.py tests/test_phase7_4_task_state_ledger.py -v
py -3.12 -m pytest -v
```

Local and real paired-device acceptance will be performed after all Phase 7 phases are implemented.
