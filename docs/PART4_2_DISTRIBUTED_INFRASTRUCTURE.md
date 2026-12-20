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

The next 4.2 integration slice must migrate the mission, package, checkpoint, approval, artifact, verification, audit and quota tables to PostgreSQL with transactional migrations, then wire mission creation through a transactional outbox and make API/worker processes use the same repository. Until that is complete, keep the existing SQLite-backed mission API at one instance. Do not run multiple API replicas against a shared SQLite file.

## Validation

Run locally with PostgreSQL 16:

```powershell
$env:VOSI_TEST_POSTGRES_URL = "postgresql://cherry:cherry-test-only@localhost:5432/cherry_test"
py -3.12 -m pip install -r backend/requirements-lock.txt pytest
py -3.12 -m pytest backend/tests/test_distributed_queue.py -q
```

Hosted CI runs the same integration suite against an ephemeral PostgreSQL 16 service. Physical production scaling, failover, backup/restore and load tests remain deployment verification tasks.
