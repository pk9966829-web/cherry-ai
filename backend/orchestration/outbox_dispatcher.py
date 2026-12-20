"""Transactional outbox bridge from the single-instance mission store to PostgreSQL.

Mission creation and its outbox event commit in the same SQLite transaction.
This dispatcher publishes the event to PostgreSQL using a stable idempotency key,
then records the queue receipt back in SQLite. A crash between those operations
is safe: replaying the event returns the same queue job.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import time
from pathlib import Path
from .distributed_queue import PostgresJobQueue
from .store import MissionStore


def dispatch_pending_outbox(
    store: MissionStore,
    queue: PostgresJobQueue,
    *,
    batch_size: int = 100,
) -> dict[str, int]:
    """Publish one bounded batch; safe to retry after dispatcher or host crashes."""
    safe_batch = max(1, min(500, int(batch_size)))
    events = store.list_pending_outbox_events(limit=safe_batch)
    published = 0
    failed = 0
    for event in events:
        try:
            job = queue.enqueue(
                tenant_id=event["account_id"],
                queue_name="missions",
                job_type=event["event_type"],
                payload=event["payload"],
                idempotency_key=event["event_id"],
                priority=5,
                max_attempts=10,
            )
            if not store.mark_outbox_event_published(
                event["event_id"],
                queue_job_id=str(job["job_id"]),
            ):
                raise RuntimeError("outbox publication receipt could not be committed")
            published += 1
        except Exception as exc:
            store.mark_outbox_event_failed(
                event["event_id"],
                error=f"{type(exc).__name__}: {str(exc)[:700]}",
            )
            failed += 1
    return {"examined": len(events), "published": published, "failed": failed}


def main() -> int:
    parser = argparse.ArgumentParser(description="Dispatch CHERRY AI mission outbox events to PostgreSQL.")
    parser.add_argument("--sqlite", default=os.getenv("VOSI_AGENT_DB_PATH", str(Path(__file__).resolve().parents[1] / "vosi_agent.db")))
    parser.add_argument("--postgres-dsn", default=os.getenv("VOSI_DISTRIBUTED_DATABASE_URL", ""))
    parser.add_argument("--batch-size", type=int, default=100)
    parser.add_argument("--poll-seconds", type=float, default=2.0)
    parser.add_argument(
        "--store-backend",
        choices=("sqlite", "postgres"),
        default=os.getenv("VOSI_ORCHESTRATION_STORE", "sqlite").strip().lower(),
        help="Read the transactional outbox from the selected mission repository.",
    )
    parser.add_argument("--once", action="store_true", help="Dispatch one batch and exit.")
    args = parser.parse_args()
    if not args.postgres_dsn:
        parser.error("Set VOSI_DISTRIBUTED_DATABASE_URL or pass --postgres-dsn.")
    if not 0.1 <= args.poll_seconds <= 300:
        parser.error("--poll-seconds must be between 0.1 and 300.")
    if not 1 <= args.batch_size <= 500:
        parser.error("--batch-size must be between 1 and 500.")

    if args.store_backend == "postgres":
        from .postgres_store import PostgresMissionStore
        store = PostgresMissionStore(args.postgres_dsn)
    else:
        store = MissionStore(args.sqlite)
    queue = PostgresJobQueue(args.postgres_dsn)
    queue.initialize()
    stopping = False

    def stop(_signum, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGINT, stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, stop)

    while True:
        result = dispatch_pending_outbox(store, queue, batch_size=args.batch_size)
        print(json.dumps(result, sort_keys=True))
        if args.once or stopping:
            return 0 if result["failed"] == 0 else 1
        if result["examined"] == 0 or result["failed"] > 0:
            time.sleep(args.poll_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
