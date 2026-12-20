# CHERRY AI Phase 7.3 — Dependency-Aware Execution Engine

## Scope
Persist the Phase 7.2 dependency graph and expected outcomes in the durable task ledger, then schedule only steps that are eligible for the authenticated paired device.

## Runtime contract
- Task creation validates every dependency as a unique reference to an earlier step, with at most five dependencies per step. Unknown, forward, self, duplicate, and cyclic dependencies are rejected.
- SQLite migrations add `dependencies_json` and `expected_outcome` to existing task-step rows. Existing legacy task rows migrate to a sequential predecessor chain, preserving their pre-Phase-7.3 ordering semantics; newly created independent steps use an empty dependency list.
- A step with an explicit empty dependency list is independently runnable. A step with dependencies remains blocked until every predecessor is completed with a successful execution receipt (`execution_success=true`). Older task payloads that omit `depends_on` retain their previous sequential behavior.
- Device polling and the atomic claim operation apply the same dependency and device capability/platform checks. The database write lock prevents two devices from claiming the same step concurrently.
- Independent steps can progress on different paired devices without waiting for unrelated work; one device cannot hold multiple live claims in the same task.
- A failed step skips only its transitive dependency descendants. Independent pending steps remain eligible; the task is terminally failed only after remaining independent work is terminal.
- Approval of a dependent high-risk step is blocked until its dependencies have successful execution receipts.
- Task responses expose `depends_on`, `expected_outcome`, `blocked_by`, and `dependencies_satisfied` for transparent progress reporting.
- The natural-language planner and companion-chat planning path validate the same Phase 7.2 decomposition contract and forward dependency metadata into the runtime.

## Receipt semantics
A successful executor receipt is required to satisfy a dependency. The receipt records `execution_success` separately from `outcome_verified`; Phase 7.3 does not treat a successful input delivery as proof that the requested application state was independently verified. Strong outcome verification remains a separate concern for Phase 7.7.

## Safety boundaries
- The runtime independently validates the graph; it does not trust model-generated dependencies.
- Existing capability allowlists, paired-device checks, account isolation, approval gates, expiry, claim leases, and receipt-size limits remain in force.
- Expected outcomes are descriptive metadata only, never evidence of completion or instructions to the executor.
- No OS/browser action is executed by the planner or runtime itself; registered device adapters continue to perform actions and submit receipts.

## Tests
From `backend`:
```powershell
py -3.12 -m pytest tests/test_phase7_3_execution_engine.py tests/test_phase7_2_task_decomposition.py tests/test_phase7_1_planner_integration.py tests/test_companion_task_planner.py -v
py -3.12 -m pytest -v
```

## Acceptance boundary
Automated backend tests do not prove real Android/Windows device execution. Paired-device acceptance and provider-backed natural-language acceptance remain required before declaring end-to-end autonomous workflows production-ready.
