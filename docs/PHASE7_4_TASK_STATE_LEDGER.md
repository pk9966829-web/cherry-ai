# CHERRY AI Phase 7.4 — Task State, Progress & Durable Ledger

## Scope
Phase 7.4 makes task progress and execution history durable, bounded to retrieve, and tamper-evident. It builds on the dependency-aware step runtime from Phase 7.3.

## Runtime contract
- The SQLite audit ledger is append-only. The runtime no longer prunes older events after an arbitrary 100-event threshold.
- Each event is linked to the previous event for the same task with SHA-256 hashes over canonical event fields. The ledger stores both `prev_hash` and `event_hash`.
- SQLite triggers reject updates to finalized events and reject all event deletion. New events are finalized once after insertion.
- Existing audit rows are migrated and hash-chained in event order before immutability triggers are installed.
- `verify_audit_chain(task_id)` validates the complete history and reports the first invalid event.
- `list_audit_events(task_id, limit, before_event_id, user_id)` returns bounded chronological pages, validates optional account ownership, and provides a stable older-event cursor.
- Paired-device HTTP routes expose account-scoped history at `GET /agent/tasks/{task_id}/events` and integrity status at `GET /agent/tasks/{task_id}/events/verify`; both verify task ownership before returning data.
- Task snapshots embed only the latest 100 audit events and expose the total count and pagination cursor, preventing an unbounded task response while preserving the full history in SQLite.
- Progress includes completed, settled, remaining, and per-state counts for pending, awaiting approval, running, completed, failed, and skipped steps.
- Task lifecycle state transitions are recorded separately from step-level events. Audit metadata remains allow-listed and content-minimized; raw arguments, screen text, and receipts are not copied into audit events.
- Task creation and audit appends use serialized SQLite writes so concurrent writers cannot fork a task's hash chain.

## Integrity and privacy boundaries
- A hash chain is tamper-evident, not a cryptographic signature or remote immutable backup. A privileged attacker able to rewrite the database and recompute every hash could still forge a chain.
- Sensitive task arguments and receipts retain their existing expiry/redaction behavior. The audit ledger intentionally excludes raw sensitive content.
- The event pagination method enforces account ownership when a `user_id` is supplied. API callers must pass the authenticated account ID; the method does not replace route-level authorization.
- Phase 7.4 records lifecycle and progress facts. It does not itself execute device actions or independently verify the final application outcome; Phase 7.7 handles final verification and completion receipts.

## Tests
From `backend`:
```powershell
py -3.12 -m pytest tests/test_phase7_4_task_state_ledger.py tests/test_phase7_3_execution_engine.py -v
py -3.12 -m pytest -v
```

## Acceptance boundary
Automated backend tests validate persistence, migration, pagination, account scoping, progress counts, and tamper detection. Real Android/Windows paired-device workflows and provider-backed acceptance remain separate end-to-end requirements.
