"""Opt-in background supervisor for durable specialist work orders.

The supervisor only dispatches bounded specialist proposals. It never executes
proposed actions; parent AgentRuntime approval and execution gates remain required.
"""
from __future__ import annotations

import logging
import os
import threading
import uuid
from typing import Any, Callable, Mapping

from specialist_dispatcher import dispatch_specialist_work_orders

logger = logging.getLogger(__name__)
_TERMINAL_TASK_STATES = {"completed", "failed", "cancelled", "skipped"}


class SpecialistSupervisor:
    def __init__(
        self, *, store: Any, runtime: Any,
        runner_factory: Callable[..., Any],
        interval_seconds: int = 15,
        scope_limit: int = 50,
        max_concurrency: int = 3,
    ):
        if not isinstance(interval_seconds, int) or isinstance(interval_seconds, bool) or not 5 <= interval_seconds <= 300:
            raise ValueError("Supervisor interval must be between 5 and 300 seconds.")
        if not isinstance(scope_limit, int) or isinstance(scope_limit, bool) or not 1 <= scope_limit <= 200:
            raise ValueError("Supervisor scope limit must be between 1 and 200.")
        if not isinstance(max_concurrency, int) or isinstance(max_concurrency, bool) or not 1 <= max_concurrency <= 3:
            raise ValueError("Supervisor concurrency must be between 1 and 3.")
        self.store = store
        self.runtime = runtime
        self.runner_factory = runner_factory
        self.interval_seconds = interval_seconds
        self.scope_limit = scope_limit
        self.max_concurrency = max_concurrency
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._run_lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()
        self._worker_prefix = "supervisor-" + uuid.uuid4().hex[:12]

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def run_once(self) -> dict[str, int]:
        if not self._run_lock.acquire(blocking=False):
            return {"scopes_seen": 0, "dispatched": 0, "skipped": 0, "errors": 0, "worker_errors": 0, "requeued": 0, "exhausted": 0}
        counts = {"scopes_seen": 0, "dispatched": 0, "skipped": 0, "errors": 0, "worker_errors": 0, "requeued": 0, "exhausted": 0}
        try:
            scopes = self.store.list_pending_task_scopes(limit=self.scope_limit)
            for scope in scopes:
                counts["scopes_seen"] += 1
                try:
                    if not isinstance(scope, Mapping):
                        raise ValueError("Pending specialist scope must be an object.")
                    task_id, account_id = scope.get("task_id"), scope.get("account_id")
                    if (not isinstance(task_id, str) or not task_id.strip()
                            or not isinstance(account_id, str) or not account_id.strip()):
                        raise ValueError("Pending specialist scope is missing its task or account ID.")
                    task = self.runtime.get_task(task_id)
                    if not isinstance(task, Mapping):
                        counts["skipped"] += 1
                        continue
                    if task.get("owner_user_id") != account_id:
                        counts["skipped"] += 1
                        continue
                    if task.get("state") in _TERMINAL_TASK_STATES:
                        cancel = getattr(self.store, "cancel_pending_for_task", None)
                        if callable(cancel):
                            cancel(task_id, account_id=account_id)
                        counts["skipped"] += 1
                        continue
                    runner, _provider_info = self.runner_factory(store=self.store, task=task)
                    if not callable(runner):
                        raise ValueError("Specialist runner factory did not return a callable worker.")
                    result = dispatch_specialist_work_orders(
                        store=self.store, task=task, account_id=account_id,
                        worker_runner=runner, worker_id_prefix=self._worker_prefix,
                        max_concurrency=self.max_concurrency,
                    )
                    counts["dispatched"] += int(result.get("dispatched_count", 0))
                    recovery = result.get("lease_recovery", {})
                    if isinstance(recovery, Mapping):
                        counts["requeued"] += int(recovery.get("requeued", 0))
                        counts["exhausted"] += int(recovery.get("exhausted", 0))
                    outcomes = result.get("outcomes", [])
                    if isinstance(outcomes, list):
                        counts["worker_errors"] += sum(
                            1 for item in outcomes
                            if isinstance(item, Mapping) and item.get("status") == "dispatcher_error"
                        )
                except Exception as exc:
                    counts["errors"] += 1
                    logger.warning("Specialist supervisor skipped a task after %s", type(exc).__name__)
            return counts
        finally:
            self._run_lock.release()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_once()
            except Exception as exc:
                logger.warning("Specialist supervisor poll failed: %s", type(exc).__name__)
            self._stop.wait(self.interval_seconds)

    def start(self) -> bool:
        # Serialize lifecycle transitions: simultaneous startup hooks must not
        # create two polling threads in the same API process.
        with self._lifecycle_lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._stop.clear()
            thread = threading.Thread(
                target=self._loop, name="cherry-specialist-supervisor", daemon=True,
            )
            self._thread = thread
            thread.start()
            return True

    def stop(self, timeout: float = 5.0) -> None:
        with self._lifecycle_lock:
            self._stop.set()
            thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=max(0.0, min(float(timeout), 30.0)))
        with self._lifecycle_lock:
            if self._thread is thread and thread and not thread.is_alive():
                self._thread = None


def build_configured_supervisor(*, store: Any, runtime: Any) -> SpecialistSupervisor | None:
    """Construct only when explicitly enabled; disabled is the safe default."""
    if os.getenv("VOSI_SPECIALIST_SUPERVISOR_ENABLED", "false").strip().lower() not in {"1", "true", "yes", "on"}:
        return None
    try:
        interval = int(os.getenv("VOSI_SPECIALIST_SUPERVISOR_INTERVAL_SECONDS", "15"))
        scope_limit = int(os.getenv("VOSI_SPECIALIST_SUPERVISOR_SCOPE_LIMIT", "50"))
        concurrency = int(os.getenv("VOSI_SPECIALIST_SUPERVISOR_CONCURRENCY", "3"))
    except ValueError as exc:
        raise RuntimeError("Specialist supervisor configuration must use integer values.") from exc
    from specialist_provider import configured_specialist_runner
    return SpecialistSupervisor(
        store=store, runtime=runtime, runner_factory=configured_specialist_runner,
        interval_seconds=interval, scope_limit=scope_limit, max_concurrency=concurrency,
    )
