# CHERRY AI specialist work-order workers

The specialist queue is a bounded delegation interface, not a second device executor.
Work orders are persisted in the same SQLite database as the agent task ledger. Every
assignment is bound to one existing account-owned parent task, one allow-listed role,
a subset of the parent's capabilities, declared deliverables, a short expiry, and bounded
attempt/step counts.

## Enable a specialist role

Set a different high-entropy secret for each worker role in the backend deployment:

- `VOSI_SPECIALIST_TOKEN_RESEARCHER`
- `VOSI_SPECIALIST_TOKEN_SOFTWARE_ENGINEER`
- `VOSI_SPECIALIST_TOKEN_PRODUCTIVITY`
- `VOSI_SPECIALIST_TOKEN_DEVICE_OPERATOR`
- `VOSI_SPECIALIST_TOKEN_WRITER`

A role without its secret configured is disabled (HTTP 503). Worker endpoints require
the matching role token as a Bearer token; the general `VOSI_AGENT_TOKEN` is not accepted
for worker claim/result operations. Never reuse a device token or the general API token.

## API lifecycle

1. A trusted CHERRY service creates a work order for an existing account-owned task:
   `POST /agent/tasks/{task_id}/specialist-work-orders`.
2. A worker claims its role's assignment:
   `POST /agent/specialist-work-orders/{work_order_id}/claim`.
   Claim leases are 30–300 seconds. Claims are serialized in SQLite; expired leases may
   be reclaimed only within the order's attempt limit.
3. The worker submits a schema-checked result:
   `POST /agent/specialist-work-orders/{work_order_id}/result`.
4. The trusted service can inspect assignments for the parent task:
   `GET /agent/tasks/{task_id}/specialist-work-orders`.

The assignment endpoint and task listing use the trusted service API token. Claim and
result endpoints use the role-specific specialist token.

## Security boundary

- A worker cannot change the parent task/account binding or add capabilities/platforms.
- A worker cannot submit for another worker's active lease or after lease expiry.
- Result fields, deliverable names, sizes, attempt counts, and proposed actions are bounded.
- Proposed actions are untrusted suggestions only. They are not executed by this queue.
- Any real device/browser action must still be created and processed through the existing
  task runtime, paired-device permissions, approval checks, executor validation, and
  signed execution receipts.
- This queue does not give a worker arbitrary shell, filesystem, browser, or connector access.

The queue is an integration foundation. A production worker scheduler/agent process and
human review of proposed actions remain separate work before describing delegation as
fully autonomous.


## Provider-backed worker primitive

`backend/specialist_worker.py` provides a provider-backed worker function for one durable specialist work order. The caller supplies the live account-owned parent task, stored work-order contract, configured OpenAI-compatible client, and worker identity. The worker revalidates the contract, claims it through the atomic lease queue, requests only declared deliverables, validates the exact JSON response, and persists a bounded result. Provider errors or malformed output are recorded as failure results without exposing provider exception text.

This is a callable worker primitive, not a background scheduler or hosted worker fleet. It does not discover tasks, create work orders, execute tools, approve actions, or bypass AgentRuntime. A supervisor must still supply the live parent task and dispatch work. Proposed actions remain untrusted and require independent parent-runtime revalidation and existing approval/receipt gates.


## Parent-side review packet

The trusted service can request a deterministic aggregation of the account-owned
work-order results with:

`GET /agent/tasks/{task_id}/specialist-review`

The response groups declared deliverables by name, identifies differing outputs
for the same deliverable, summarizes pending/completed/blocked/failed assignments,
and deduplicates identical proposed actions while retaining their specialist
provenance. It does not ask a model to decide whether an action is safe and does
not execute, approve, or convert proposals into runtime steps. The parent task
must make an independent decision; any accepted action must be rebuilt and
revalidated through AgentRuntime and its existing approval and receipt controls.


## Bounded specialist dispatcher

`specialist_dispatcher.dispatch_specialist_work_orders` is the parent-side
dispatch primitive. It reads only work orders belonging to the supplied
`task_id` and `account_id`, dispatches currently assigned orders through an
injected worker runner, and caps concurrent workers at three (configurable down
to one or two). Per-worker exceptions are isolated and only the exception type
is returned; provider error text is not copied into the parent response.

The dispatcher refreshes the account-scoped queue after workers finish and
returns the deterministic parent review packet. Queue claim leases and attempt
limits remain enforced by the existing store and worker. The runner is injected
rather than constructing a provider client here: the application integration
must resolve credentials from server configuration and pass a trusted runner.
This module is not a background scheduler and does not execute proposed actions.


## Authenticated provider-backed dispatch API

The authenticated parent endpoint is
`POST /agent/tasks/{task_id}/specialist-dispatch` with an optional JSON body
`{"max_concurrency": 3}` (allowed range 1–3). It verifies that the task is
account-owned and non-terminal, resolves credentials only from the backend's
existing configured provider chain, dispatches assigned orders, and returns
the refreshed parent review packet. Provider credentials and model identifiers
are not included in the response. If no provider is configured, the endpoint
returns a generic service-unavailable response.

The first configured task-routed provider is used for a dispatch batch. Each
work order is claimed once and receives one persisted result/failure receipt;
provider failover within an already claimed order is intentionally not attempted
because it would risk double submission. Existing specialist role tokens remain
for independent remote workers; this parent endpoint uses the general agent API
authorization and never executes proposed actions.


## Expired-lease recovery

Before dispatch, the parent dispatcher now recovers expired claims within the
account/task scope. If the work order still has attempts available, it is
returned to the assigned queue and can be picked up again. If the attempt budget
has been exhausted, it is terminalized as a failed result with the same
non-executable/untrusted-proposal safety metadata used by normal worker results.
A stale worker cannot submit after its lease expires, and recovery never changes
another account's work orders.


## Optional background supervisor

The API process can poll the durable specialist queue and dispatch eligible work
without a manual call to `POST /agent/tasks/{task_id}/specialist-dispatch`.
It is opt-in and remains disabled by default:

```env
VOSI_SPECIALIST_SUPERVISOR_ENABLED=false
VOSI_SPECIALIST_SUPERVISOR_INTERVAL_SECONDS=15
VOSI_SPECIALIST_SUPERVISOR_SCOPE_LIMIT=50
VOSI_SPECIALIST_SUPERVISOR_CONCURRENCY=3
```

Set `VOSI_SPECIALIST_SUPERVISOR_ENABLED=true` only after configuring a supported
provider. The supervisor checks at most 50 pending account/task scopes per poll
(by default), skips tasks whose live owner does not match the queue account or
whose task is terminal, and dispatches no more than three specialists at once.
The interval is bounded to 5–300 seconds. Startup and shutdown are tied to the
FastAPI process lifecycle. Multiple API processes may poll the same queue; the
SQLite work-order claim transaction remains the authority for one active worker
per order. Provider/model output remains untrusted proposal data and never gains
execution authority. This supervisor does not schedule new parent tasks or
invent work orders; it only processes work orders already assigned by the parent.

## Automatic specialist assignment

Natural-language task planning now calls `backend/specialist_assignment.py`
after AgentRuntime has accepted and persisted the parent task. A deterministic,
allow-listed keyword policy may assign up to three relevant roles (software
engineer, researcher, writer, productivity, and/or device operator). The policy
does not consume model-generated role suggestions, and it creates no work for
unowned or terminal tasks.

Assignments are idempotent per task and role, expire after 15 minutes, and are
limited to two proposed steps and one attempt. Requested capabilities are the
intersection of a role's narrow capability set and the already validated
parent-task capabilities; a specialist never receives a capability that the
parent task does not already contain. Roles with no matching parent capability
may still prepare analysis or written deliverables with an empty capability
grant. The worker queue and optional background supervisor then process these
assignments. All output remains untrusted and requires parent review; no
specialist result can directly execute a device action.

The `POST /agent/tasks/plan` response includes a
`specialist_work_orders` array describing any assignments created. Existing
clients can continue to use the `task` field unchanged. This is conservative
routing rather than a general-purpose autonomous planner; ambiguous requests
may receive no specialist assignment.

## Parent-task follow-up orchestration

The authenticated endpoint
`GET /agent/tasks/{task_id}/specialist-next-steps` returns the current
specialist review plus a deterministic parent follow-up recommendation. It
waits while assigned/claimed work remains, identifies conflicting deliverables,
and can suggest up to two unused specialist roles for independent conflict
review. Failed or blocked results are surfaced for a parent decision rather
than silently retried. Terminal parent tasks never receive follow-up
recommendations.

This endpoint is advisory only: it does not create work orders, call a model,
dispatch workers, approve proposed actions, or execute device operations. The
parent task owner must decide whether to create any additional work. This
prevents autonomous retry loops and keeps specialist output behind the existing
AgentRuntime approval and receipt boundaries.

## Interrupted parent-task recovery

The durable AgentRuntime task ledger is the source of truth for mission
recovery. When a device claim expires after a worker crash, the runtime now
retries only the existing allow-listed idempotent capabilities
(`device.volume.set` and `browser.search_products`) and only while their
attempt budget remains. The retry is recorded in the append-only audit chain.
Non-idempotent actions (for example alarm creation, calls, messages, or other
external side effects), and idempotent actions whose retry budget is exhausted,
are failed with an explicit unknown-outcome message instead of being replayed.

If an interrupted action has an unknown external outcome and no other execution
claim remains active, the parent task is failed, unstarted downstream steps are
skipped, and the task response exposes a `recovery` object with
`owner_verification_required`, affected step IDs, and
`automatic_replay: false`. The owner must inspect the real device/app state
before issuing a new task. Late receipts from the invalidated claim are rejected
because the step and parent task are no longer active. This deliberately favors
avoiding duplicate real-world actions over silently resuming an uncertain side
effect.

A safely retried idempotent action emits `step_stale_claim_recovered`; an
unsafe or exhausted interrupted action emits
`step_interrupted_outcome_unknown`. Both events are part of the task's
append-only, hash-chained audit history. Task state, step state, and recovery
guidance survive process restarts in the existing SQLite ledger; no parallel
memory database or frontend redesign is introduced.

The device `/agent/tasks/available` feed applies the same recovery policy and
does not advertise an expired non-idempotent claim (or an idempotent claim
whose attempt budget is exhausted) as runnable work. Task reads expose
`recovery.status`, affected step IDs, and safe retry IDs before a device asks
to claim the step. A stale idempotent retry is still performed only inside the
atomic claim transaction after the paired device presents its current
capability grant.

## Relevant personal-memory retrieval

The account-scoped personal-memory store remains opt-in and is still the source
of truth for saved facts. When consent is enabled, companion requests now pass
stored records through `memory_retrieval.select_relevant_memories` before
building model context. Retrieval uses deterministic lexical overlap and
category hints, preserves recency order for ties, and caps each model request
at 12 memories. If there is no meaningful match, it supplies at most five
recent records rather than all 50.

This is retrieval-only: it does not rewrite, merge, expire, or delete saved
records, and the memory manager continues to list the durable account records.
When memory consent is off, no records are loaded or passed to the model. The
existing account partitioning, sensitive-content filters, expiry deletion,
manual-record protection, and untrusted-data prompt boundary remain in force.
The implementation does not create embeddings, send memory content to an
external vector database, or introduce a second store.

## Account-scoped skill improvement lifecycle

CHERRY AI now has an authenticated proposal/review lifecycle for learning from
repeatable workflows. A paired device can submit a proposed `SKILL.md` together
with evidence, expected benefit, regression risk, and a focused test plan through
`POST /agent/skill-proposals`. Submission is inert: it does not write to the
active skill directory. Owners can list and inspect only proposals belonging to
their linked account, then explicitly approve or reject them through
`POST /agent/skill-proposals/{proposal_id}/review`.

Approval revalidates the SKILL.md parser/size limits and rejects known
approval-bypass, secret-disclosure, arbitrary-command, and exfiltration
instruction patterns. It also compares the current skill file hash with the
baseline captured when the proposal was created, preventing a stale proposal
from overwriting a newer skill version. Approved content is atomically published
to a directory keyed by a one-way hash of the account ID; bundled and global
skills are never modified. Existing skill lookup, catalog, and conversational
skill selection now include only the current account's overlay in addition to
the existing shared skills.

The approved skill remains untrusted instruction-only guidance. Approval does
not grant tools, device permissions, execution authority, or bypass existing
task approvals and receipts. Proposal creation/review requires an authenticated
paired device linked to an account. The API exposes list, detail, create, and
review operations under `/agent/skill-proposals`.


## Unified mission status projection

`GET /agent/tasks/{task_id}/mission-status` combines the durable task step ledger and account-scoped specialist queue into one read-only progress packet. It reports step counts, successful execution receipts, blockers (approval, verification, failed steps, and dependencies), specialist queue counts, and one deterministic next-action hint. It does not approve, resume, dispatch, retry, or execute anything. The underlying AgentRuntime state and verified receipts remain authoritative; a completed task is marked as having a verified completion claim only when every step has a successful execution receipt. The endpoint returns HTTP 409 if stored mission data cannot be safely interpreted.


## Background specialist supervisor and parallel scheduling

The durable specialist supervisor is opt-in and remains disabled unless
`VOSI_SPECIALIST_SUPERVISOR_ENABLED=true` is explicitly configured. It scans a
bounded number of pending account/task scopes on each poll. Scopes are processed
concurrently, while a process-wide semaphore caps simultaneous specialist
provider calls across all parent tasks (maximum three by default). This avoids
multiplying the concurrency setting by the number of tasks being polled.

A provider/setup failure is isolated to its account/task scope and receives an
in-memory exponential cooldown (five seconds up to five minutes by default).
A successful pass clears that scope's cooldown. The cooldown map is bounded;
a process restart resets cooldown state, while work-order leases, attempts, and
results remain durable in SQLite. Invalid or mismatched account/task metadata
is skipped or rejected; no scope can dispatch work for a different task owner.

The supervisor starts and stops with the API process. Shutdown waits for the
configured join timeout (bounded to 30 seconds); provider work may outlive that
wait as a daemon worker thread, but durable claim leases and stale-claim checks
remain authoritative. Specialist outputs are still proposals only. The supervisor
never approves or executes device/browser actions, and parent AgentRuntime
approval, capability validation, and signed execution receipts remain required.

Optional settings are documented in `.env.example`:
`VOSI_SPECIALIST_SUPERVISOR_INTERVAL_SECONDS`,
`VOSI_SPECIALIST_SUPERVISOR_SCOPE_LIMIT`,
`VOSI_SPECIALIST_SUPERVISOR_CONCURRENCY`,
`VOSI_SPECIALIST_SUPERVISOR_BACKOFF_BASE_SECONDS`, and
`VOSI_SPECIALIST_SUPERVISOR_BACKOFF_MAX_SECONDS`.
