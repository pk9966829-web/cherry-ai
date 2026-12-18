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


## Active provider lease heartbeat

The provider-backed worker renews its active claim while a provider request is in flight. The heartbeat is stopped and joined when generation returns. Renewal is atomic and fenced by the work-order ID, worker ID, and attempt generation; it cannot revive an expired lease, renew a replacement worker's claim, outlive the work-order expiry, or continue after a terminal parent task is detected. If renewal fails, the provider output is not persisted as a successful result. Heartbeat interval configuration is validated before the worker claims the order.


## Expired work-order recovery

The supervisor recovery pass examines both assigned and claimed work. If a work order's own deadline has passed, it is terminalized with a sanitized `WORK_ORDER_EXPIRED` failure receipt even when attempts remain or a claim lease would otherwise still be active. Only unexpired orders with an expired worker lease are eligible for bounded requeue. This prevents expired assignments from remaining in the supervisor's pending polling set indefinitely.


### Lost-claim failure fencing
If provider generation fails after a lease expires, a parent task becomes terminal, or recovery assigns a newer claim generation, the old worker must not release or overwrite the replacement claim. The worker catches the store's active-claim validation failure and returns a sanitized `lease_lost` outcome with `CLAIM_NO_LONGER_ACTIVE` and no execution authority. It does not retry or write a failure receipt against a claim it no longer owns. The durable supervisor/recovery loop remains responsible for the current work-order state.

### Supervisor lifecycle and multi-process dispatch
Within one API process, supervisor start/stop transitions are serialized so concurrent startup hooks cannot create duplicate polling threads. Across API processes, the shared SQLite work-order claim remains the authority that prevents two workers from owning the same order. The multi-supervisor regression test synchronizes queue snapshots before racing the actual database claim; it does not block inside provider execution or depend on thread scheduling order.


### Parent completion and conflicting deliverables
When an agent step result or independent verification moves the parent task into a terminal state, the API immediately invalidates its still-pending specialist assignments and claims; it does not rely solely on the background supervisor polling interval. The invalidation guard covers completed, failed, cancelled, and skipped parent states. Specialist review packets also report `conflicts_require_resolution` when two specialists return different content for the same deliverable. Such packets remain proposal-only and require an explicit parent decision before any result is used.


### Terminal-state and account-scope fences
All four parent terminal states—`completed`, `failed`, `cancelled`, and `skipped`—are treated consistently by automatic assignment, API dispatch, supervisor cleanup, and the parent-side dispatcher. The dispatcher independently verifies that the supplied task owner matches its account scope before it reads or invokes any worker. This is defense in depth for internal callers as well as the authenticated HTTP route.
