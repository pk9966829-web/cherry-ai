# Part 4.2 — Distributed Infrastructure & Cloud Engine

## Delivered foundation

- PostgreSQL-backed durable job queue with transactional claims using `FOR UPDATE SKIP LOCKED`.
- Tenant-scoped idempotency keys, queue names, job types, bounded JSON payloads and priority ordering.
- Lease ownership tokens, lease heartbeats, expiry recovery, bounded retries and terminal dead-letter state.
- Worker runtime with explicit handler registration, heartbeat thread, graceful SIGINT/SIGTERM stop and stale-lease result rejection.
- Optional Docker Compose overlay for a separate PostgreSQL control-plane database and horizontally replicated worker processes.
- Dedicated PostgreSQL 16 integration workflow covering idempotency, tenant metrics, heartbeat, stale leases, retry exhaustion and concurrent worker claims.

## Delivery semantics and safety

The queue provides **at-least-once delivery**, not exactly-once execution. A worker can finish an external operation and crash before acknowledgement. Therefore every handler must use the stable `job_id` as an idempotency reference and reconcile ambiguous outcomes before retrying.

A lease token is rotated for every claim. Heartbeat, acknowledgement and failure updates require the current token and an unexpired lease. A stale worker cannot extend a lease or commit a result after another worker has reclaimed the job. Cancellation is deliberately limited to pending, unclaimed jobs; an already leased job is not falsely reported as cancelled while a handler may still be running.

Queue rows are tenant-scoped. Queue statistics require an explicit tenant ID. The worker process does not receive an implicit capability grant: only a deployment-trusted `VOSI_DISTRIBUTED_JOB_HANDLER=module:callable` is loaded. Existing account authentication, capability validation, approval checkpoints and independent verification remain mandatory inside the handler.

Payloads are limited to 64 KiB of strict JSON and should contain identifiers and bounded execution metadata, not credentials, raw screen content or unbounded user documents.

## Enable the infrastructure overlay

1. Add `VOSI_POSTGRES_PASSWORD` and a correctly escaped `VOSI_DISTRIBUTED_DATABASE_URL` to the deployment secret store.
2. Add the pinned runtime dependency from `backend/requirements-lock.txt` to the deployed image (the standard Dockerfile already installs the lock file).
3. Apply the overlay to start PostgreSQL and configure the API:
   `docker compose --env-file .env -f docker-compose.yml -f docker-compose.distributed.yml up -d api proxy`
4. Start workers only after deploying a trusted, tested handler:
   `docker compose --env-file .env -f docker-compose.yml -f docker-compose.distributed.yml --profile distributed-worker up -d`
5. Scale workers independently after measuring provider quotas and database connection capacity, for example with `docker compose --env-file .env -f docker-compose.yml -f docker-compose.distributed.yml --profile distributed-worker up -d --scale distributed-worker=3`. Leave `VOSI_DISTRIBUTED_WORKER_ID` unset when scaling so each container derives a unique identity from its hostname. The worker Compose service does not inherit the API's entire `.env`; explicitly pass only the provider secrets and settings required by the trusted handler, and use a least-privilege PostgreSQL role for queue operations.

## Important current boundary — not yet a multi-replica mission runtime

The existing Part 3 `MissionStore` and account quota transaction path use SQLite/WAL. They remain the source of truth for current missions and are **not safe to share across API replicas or independent hosts**. This queue foundation does not silently redirect mission creation or claim that existing missions now run across multiple replicas.

Mission creation now writes a bounded `mission.created` notification into `p3_outbox_events` inside the same SQLite transaction as the mission, package, approval and audit records. The payload explicitly sets `execution_requested=false`: creating a plan is not permission to execute it. A trusted handler must not start mission execution unless a separate authenticated run request exists and all approval/capability gates pass. The dispatcher publishes the notification to the PostgreSQL queue using the outbox event ID as its idempotency key, then stores the queue receipt in SQLite. Failed publications remain pending with bounded exponential retry scheduling (2 seconds up to 1 hour). If the process crashes after the queue commit but before the receipt, the next attempt resolves to the same queue job rather than creating a duplicate. Run it from the repository root with `$env:PYTHONPATH = "backend"; py -3.12 -m orchestration.outbox_dispatcher` (continuous polling) or add `--once` for a supervised one-shot run. The PostgreSQL migration utility `$env:PYTHONPATH = "backend"; py -3.12 -m orchestration.postgres_migration --sqlite "backend\\vosi_agent.db" --dry-run` copies all `p3_*` mission tables, including outbox records, in one transaction; it preserves primary/foreign/unique constraints and indexes, verifies every row by read-back, and refuses conflicting target records. It opens SQLite read-only and never deletes or rewrites the source. Back up both databases and run a dry-run before the real migration. These are migration and dispatch foundations, **not** a runtime PostgreSQL MissionStore; the API still uses SQLite and must remain single-instance. Remaining work is a native PostgreSQL repository, quota transaction migration, switching API/worker processes to the shared repository, and safe multi-replica coordination. Do not run multiple API replicas against a shared SQLite file.

## Validation

Run locally with PostgreSQL 16:

```powershell
$env:VOSI_TEST_POSTGRES_URL = "postgresql://cherry:cherry-test-only@localhost:5432/cherry_test"
py -3.12 -m pip install -r backend/requirements-lock.txt pytest
$env:PYTHONPATH = "backend"
py -3.12 -m pytest backend/tests/test_distributed_queue.py backend/tests/test_postgres_migration.py -q
```

Hosted CI runs the queue and mission-migration integration suites against an ephemeral PostgreSQL 16 service. To migrate a real database, first create and verify backups, then run the command in dry-run mode with the exact source and target DSN; only then omit `--dry-run`. Start the outbox dispatcher only after PostgreSQL is reachable and the trusted `mission.created` worker handler has been deployed. Do not put DSNs or passwords in shell history, issue comments or logs. Physical production scaling, failover, backup/restore and load tests remain deployment verification tasks.


## PostgreSQL quota transaction primitive — incremental migration work

The new orchestration.postgres_mission_quota.enforce_postgres_mission_quota
helper adds the PostgreSQL half of account-scoped admission control. It takes a
transaction-scoped advisory lock derived from the account ID, then evaluates
active-mission, rolling mission-count, token-reservation and cost-reservation
limits against the migrated p3_missions table. The lock is held until the
caller commits or rolls back, so concurrent API transactions for the same
account cannot both pass the same remaining quota. Different accounts do not
share a global lock.

**Integration contract:** call the helper and insert the new p3_missions row in
the same PostgreSQL transaction. Do not call it in a separate transaction and
do not commit between the check and insert. A transaction-level advisory lock
is automatically released on rollback and process disconnect.

This is a tested migration primitive, not yet a replacement MissionStore. The
current API continues to use SQLite until the PostgreSQL repository implements
the complete mission, package, approval, checkpoint, artifact, verification,
resource-lock and audit operations and is explicitly selected by deployment
configuration. Do not enable multiple API replicas based only on this helper.
PostgreSQL integration tests cover tenant isolation, concurrent quota
admission, rolling budget limits and malformed reservations.


## Native PostgreSQL MissionStore — opt-in runtime integration

The follow-up adds `orchestration.postgres_store.PostgresMissionStore`, a drop-in
implementation of the existing Part 3 MissionStore interface. It uses the same
mission, package, approval, checkpoint, artifact, verification, resource-lock,
outbox and hash-chained audit operations, with PostgreSQL transactions and
hybrid mapping/indexed rows. Mission admission calls the PostgreSQL advisory-lock
quota primitive and inserts the mission/packages/approvals/audit/outbox records
in the same transaction. Write transactions take row locks on the mission,
package and approval rows they transition. Mission execution also holds a
session advisory lock keyed by account and mission, preventing two API replicas
from running the same mission concurrently. The orchestrator polls persisted
mission state so cancellation from another API replica is observed.

### Controlled enablement

1. Take and verify a backup of the SQLite mission database.
2. Run the existing migration utility in dry-run mode against the target
   PostgreSQL database, inspect the table/row verification report, and only
   then run the real migration.
3. Set `VOSI_ORCHESTRATION_STORE=postgres` and
   `VOSI_ORCHESTRATION_POSTGRES_DSN` (or reuse
   `VOSI_DISTRIBUTED_DATABASE_URL`) in the backend deployment environment.
4. Restart one API instance and verify `GET /orchestration/health` reports
   `mission_store_backend: postgres`; verify mission listing, creation,
   approvals, artifacts, audit integrity, cancellation and recovery before
   scaling any deployment.
5. To run the outbox dispatcher against the PostgreSQL repository, set the same
   store variable or pass `--store-backend postgres` and the PostgreSQL DSN.

The default remains SQLite. Selecting PostgreSQL does not automatically copy
or delete data; schema migration is an explicit operator action. If the
PostgreSQL schema is missing or incomplete, startup fails closed rather than
silently creating an empty mission database. The original SQLite database is
left untouched for rollback.

### Remaining production gates

The repository integration and concurrency tests are automated, but this
change alone does not authorize a production multi-replica rollout. A staged
deployment must still verify provider handler idempotency, worker/API shared
configuration, backup restoration, database failover, queue replay, real
approval/denial and cancellation under load, and Windows/Android physical
device workflows. The distributed worker queue remains a separate execution
plane; `mission.created` still has `execution_requested=false` and must never
be interpreted as permission to execute. Do not start multiple API replicas
until those operational drills and the worker execution handoff are complete.


## Authenticated background mission execution handoff

The distributed queue now has a trusted handler at
`orchestration.mission_worker:handle_mission_job`. The handler is deliberately
strict:

- A `mission.created` event with `execution_requested=false` is acknowledged as
  a notification only. It never starts work.
- Only `mission.run_requested` jobs with a valid HMAC-signed authority envelope
  are eligible to execute.
- The signature binds the account, mission, mission version, concurrency
  override and unique request ID. The worker also requires the queue tenant ID
  to match the signed account ID.
- The worker loads the PostgreSQL MissionStore, acquires the cross-process
  mission execution lock, recovers stale running leases after a crashed owner,
  and invokes the existing MissionOrchestrator.
- Existing approval, capability, verification and provider-worker boundaries
  remain in force. Provider workers produce bounded analytical/drafting
  outputs; this queue handler does not grant operating-system or device
  execution authority.

### Enable background execution

After the SQLite-to-PostgreSQL migration is verified and the PostgreSQL
MissionStore is enabled, configure the API and worker with the same secret of
at least 32 random characters:

- `VOSI_ORCHESTRATION_STORE=postgres`
- `VOSI_ORCHESTRATION_ASYNC_EXECUTION=true`
- `VOSI_DISTRIBUTED_DATABASE_URL` pointing to the shared PostgreSQL database
- `VOSI_MISSION_RUN_SIGNING_KEY` set identically on API and worker
- `VOSI_DISTRIBUTED_JOB_HANDLER=orchestration.mission_worker:handle_mission_job`

The distributed Compose overlay supplies the trusted handler by default and
requires the signing key for the worker. Inject the configured provider-chain
credentials into the worker service using the deployment secret manager; do
not copy secrets into queue payloads. Start the worker profile after the
PostgreSQL schema and queue are ready. With async execution enabled, the
authenticated `POST /orchestration/missions/{mission_id}/run` endpoint returns
a queued job receipt instead of running provider work in the API request.

If signing is not configured, the queue is unavailable, or PostgreSQL mode is
not selected, the API refuses the background request. The existing synchronous
SQLite path remains the default when async execution is disabled.


## PostgreSQL backup and restore verification

The operator tool `orchestration.postgres_backup` creates a PostgreSQL custom archive and SHA-256 manifest, verifies the archive with `pg_restore --list`, and restores only into an empty target database. Passwords are removed from subprocess arguments and passed through a short-lived mode-0600 pgpass file. The source database is never modified by backup or restore.

Run from the backend directory with `VOSI_ORCHESTRATION_POSTGRES_DSN` set in the protected environment:

```powershell
$env:PYTHONPATH = "."
python -m orchestration.postgres_backup backup --output "D:/CHERRY-backups/missions.dump"
python -m orchestration.postgres_backup verify --archive "D:/CHERRY-backups/missions.dump"
# Point the DSN at a separate, empty restore database before running restore.
python -m orchestration.postgres_backup restore --archive "D:/CHERRY-backups/missions.dump"
```

The restore command refuses a target containing user tables, validates the restored Part 3 schema, and reports restored mission and audit-event counts. The PostgreSQL 16 integration job performs an isolated backup, archive verification, full restore into a disposable database, mission read-back and audit-chain verification. A successful CI drill is not a substitute for production restore drills, off-site retention, encryption-at-rest, access controls, point-in-time recovery configuration or disaster-recovery sign-off.
