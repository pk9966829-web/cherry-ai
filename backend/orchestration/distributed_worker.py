"""Run a pluggable CHERRY AI distributed worker against PostgreSQL."""
from __future__ import annotations

import importlib
import logging
import os
import signal
import socket
import threading
import time
from typing import Any, Callable, Mapping

from .distributed_queue import JobLease, LeaseLost, PostgresJobQueue

log = logging.getLogger("cherry.distributed_worker")
_STOP = threading.Event()


def _load_handler(spec: str) -> Callable[[JobLease], Mapping[str, Any] | None]:
    module_name, separator, attribute = spec.partition(":")
    if not separator or not module_name or not attribute:
        raise RuntimeError("VOSI_DISTRIBUTED_JOB_HANDLER must use module.path:callable syntax.")
    handler = getattr(importlib.import_module(module_name), attribute, None)
    if not callable(handler):
        raise RuntimeError("Configured distributed job handler is not callable.")
    return handler


def _heartbeat_loop(queue: PostgresJobQueue, lease: JobLease, lease_seconds: int, done: threading.Event) -> None:
    interval = max(5, lease_seconds // 3)
    while not done.wait(interval):
        try:
            queue.heartbeat(job_id=lease.job_id, lease_token=lease.lease_token, lease_seconds=lease_seconds)
        except LeaseLost:
            log.warning("Lease lost for job %s; handler result will be discarded.", lease.job_id)
            done.set()
            return
        except Exception:
            log.exception("Heartbeat failed for job %s; retrying before lease expiry.", lease.job_id)


def run_worker(
    *,
    queue: PostgresJobQueue,
    handler: Callable[[JobLease], Mapping[str, Any] | None],
    queue_name: str,
    worker_id: str,
    lease_seconds: int = 120,
    poll_seconds: float = 2.0,
    max_jobs: int = 0,
) -> int:
    """Run until stopped or max_jobs have been claimed; returns completed count."""
    completed = 0
    claimed_count = 0
    while not _STOP.is_set() and (max_jobs <= 0 or claimed_count < max_jobs):
        lease = queue.claim(queue_name=queue_name, worker_id=worker_id, lease_seconds=lease_seconds)
        if lease is None:
            _STOP.wait(poll_seconds)
            continue
        claimed_count += 1
        heartbeat_done = threading.Event()
        heartbeat = threading.Thread(
            target=_heartbeat_loop,
            args=(queue, lease, lease_seconds, heartbeat_done),
            name=f"lease-heartbeat-{lease.job_id[:8]}",
            daemon=True,
        )
        heartbeat.start()
        try:
            result = handler(lease)
            if heartbeat_done.is_set():
                raise LeaseLost("Lease heartbeat stopped; refusing to acknowledge a possibly stale result.")
            queue.acknowledge(job_id=lease.job_id, lease_token=lease.lease_token, result=result or {})
            completed += 1
            log.info("Completed job %s (type=%s, attempt=%s).", lease.job_id, lease.job_type, lease.attempt)
        except LeaseLost:
            log.warning("Discarded result for job %s because its lease was lost.", lease.job_id)
        except Exception as exc:
            log.exception("Job %s failed.", lease.job_id)
            try:
                status = queue.fail(job_id=lease.job_id, lease_token=lease.lease_token, error=str(exc))
                log.warning("Job %s moved to %s.", lease.job_id, status)
            except LeaseLost:
                log.warning("Could not record failure for %s because its lease was lost.", lease.job_id)
        finally:
            heartbeat_done.set()
            heartbeat.join(timeout=2)
    return completed


def main() -> None:
    logging.basicConfig(level=os.getenv("VOSI_WORKER_LOG_LEVEL", "INFO").upper())
    handler_spec = os.getenv("VOSI_DISTRIBUTED_JOB_HANDLER", "").strip()
    if not handler_spec:
        raise SystemExit("Set VOSI_DISTRIBUTED_JOB_HANDLER=module.path:callable; no implicit job handlers are enabled.")
    queue = PostgresJobQueue()
    queue.initialize()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: _STOP.set())
    run_worker(
        queue=queue,
        handler=_load_handler(handler_spec),
        queue_name=os.getenv("VOSI_DISTRIBUTED_QUEUE_NAME", "missions"),
        worker_id=os.getenv("VOSI_DISTRIBUTED_WORKER_ID", "").strip() or f"worker-{socket.gethostname()}",
        lease_seconds=int(os.getenv("VOSI_DISTRIBUTED_LEASE_SECONDS", "120")),
        poll_seconds=float(os.getenv("VOSI_DISTRIBUTED_POLL_SECONDS", "2")),
        max_jobs=int(os.getenv("VOSI_DISTRIBUTED_MAX_JOBS", "0")),
    )


if __name__ == "__main__":
    main()
