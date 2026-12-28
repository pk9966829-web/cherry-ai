# Part 4.2 — PostgreSQL MissionStore

## Scope

This module adds a PostgreSQL implementation of the existing Part 3 MissionStore contract. SQLite remains the default and existing local installations are not switched automatically.

The PostgreSQL store persists the same p3_* records as SQLite:
- Missions and work packages
- Approval requests and decisions
- Checkpoints and artifacts
- Verification reports
- Hash-chained mission audit events
- Mission-created outbox events
- Resource locks and worker leases

## Configuration

Install backend requirements, including psycopg 3 and its bounded connection-pool extra. Configure the API process with:

- VOSI_AGENT_STORE_BACKEND=postgres
- VOSI_AGENT_DATABASE_URL — PostgreSQL connection URL from the deployment secret manager
- VOSI_AGENT_PG_POOL_MIN — minimum pool size (default 1)
- VOSI_AGENT_PG_POOL_MAX — maximum pool size per API process (default 10)

The configured pool maximum is bounded to 100 per process. Account quotas and mission locks are enforced inside PostgreSQL transactions, not by process-local Python locks.

## Migration and rollout

1. Take and verify a backup of the SQLite database.
2. Run the existing backend/orchestration/postgres_migration.py migration utility in dry-run mode against the exact source SQLite file and target PostgreSQL database.
3. Review every table's row counts, schema constraints and migration report.
4. Run the migration for real while the mission API is stopped or write-frozen. The migration utility preserves the SQLite source and rejects conflicting target data.
5. Run PostgreSQL integration tests and compare mission/package/approval/audit counts.
6. Configure one API instance with PostgreSQL mode and run health, create/read/update, quota, worker-claim and approval smoke tests.
7. Only after the single-instance checks pass, scale API replicas gradually and monitor pool saturation, lock waits, transaction latency and database CPU.
8. Keep the SQLite backup and a tested rollback plan until the PostgreSQL deployment has passed its observation window.

Do not run the SQLite-to-PostgreSQL migration while mission writes are active unless an external maintenance/write-freeze procedure is in place. This store does not attempt dual writes.

## Concurrency guarantees

- Mission quota admission uses a transaction-scoped account advisory lock and performs the quota check in the same transaction as mission/package/approval/outbox insertion.
- Mission-scoped advisory locks serialize state transitions and audit-chain appends across API processes.
- Resource-lock acquisition and package claims execute transactionally; a mission-scoped lock prevents two replicas from claiming the same package or resource lane simultaneously.
- Queue delivery remains at-least-once. The stable outbox event ID is the queue idempotency key; consumers must remain idempotent.
- The PostgreSQL pool is per process. Operators must budget pool_max × API replicas below the PostgreSQL connection limit and reserve capacity for workers, migrations and administration.

## Safety and limitations

- PostgreSQL mode is opt-in; default SQLite behavior is unchanged.
- No production database is migrated or switched by this change.
- A database connection failure fails requests; there is no automatic fallback to SQLite because silent dual-backend fallback could split mission state.
- Existing external execution approvals, capability checks and verification boundaries remain owned by the orchestration/runtime layers.
- Load, failover, backup/restore, long-running multi-replica soak and production migration drills remain required before claiming production readiness.
