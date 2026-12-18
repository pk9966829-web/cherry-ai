"""Opt-in background supervisor for durable specialist work orders.

The supervisor only dispatches bounded specialist proposals. It never executes
proposed actions; parent AgentRuntime approval and execution gates remain required.
"""
from __future__ import annotations

import logging
import math
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections.abc import Mapping
from typing import Any, Callable

from specialist_dispatcher import dispatch_specialist_work_orders

logger = logging.getLogger(__name__)
_TERMINAL_TASK_STATES = {"completed", "failed", "cancelled"}


class SpecialistSupervisor:
    def __init__(
        self, *, store: Any, runtime: Any,
        runner_factory: Callable[..., Any],
        interval_seconds: int = 15,
        scope_limit: int = 50,
        max_concurrency: int = 3,
        backoff_base_seconds: int = 5,
        backoff_max_seconds: int = 300,
    ):
        if not isinstance(interval_seconds, int) or isinstance(interval_seconds, bool) or not 5 <= interval_seconds <= 300:
            raise ValueError("Supervisor interval must be between 5 and 300 seconds.")
        if not isinstance(scope_limit, int) or isinstance(scope_limit, bool) or not 1 <= scope_limit <= 200:
            raise ValueError("Supervisor scope limit must be between 1 and 200.")
        if not isinstance(max_concurrency, int) or isinstance(max_concurrency, bool) or not 1 <= max_concurrency <= 3:
            raise ValueError("Supervisor concurrency must be between 1 and 3.")
        if not isinstance(backoff_base_seconds, int) or isinstance(backoff_base_seconds, bool) or not 1 <= backoff_base_seconds <= 60:
            raise ValueError("Supervisor retry backoff base must be between 1 and 60 seconds.")
        if not isinstance(backoff_max_seconds, int) or isinstance(backoff_max_seconds, bool) or not backoff_base_seconds <= backoff_max_seconds <= 3600:
            raise ValueError("Supervisor retry backoff maximum must be between its base and 3600 seconds.")
        self.store = store
        self.runtime = runtime
        self.runner_factory = runner_factory
        self.interval_seconds = interval_seconds
        self.scope_limit = scope_limit
        self.max_concurrency = max_concurrency
        self.backoff_base_seconds = backoff_base_seconds
        self.backoff_max_seconds = backoff_max_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._run_lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()
        self._backoff_lock = threading.Lock()
        self._scope_failures: dict[tuple[str, str], int] = {}
        self._scope_retry_after: dict[tuple[str, str], float] = {}
        self._worker_prefix = "supervisor-" + uuid.uuid4().hex[:12]

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _scope_is_backed_off(self, key: tuple[str, str]) -> bool:
        with self._backoff_lock:
            retry_after = self._scope_retry_after.get(key, 0.0)
            if retry_after <= time.monotonic():
                self._scope_retry_after.pop(key, None)
                return False
            return True

    def _record_scope_failure(self, key: tuple[str, str]) -> None:
        with self._backoff_lock:
            if key not in self._scope_failures and len(self._scope_failures) >= 1000:
                oldest = next(iter(self._scope_failures))
                self._scope_failures.pop(oldest, None)
                self._scope_retry_after.pop(oldest, None)
            failures = self._scope_failures.get(key, 0) + 1
            self._scope_failures[key] = failures
            delay = min(
                self.backoff_max_seconds,
                self.backoff_base_seconds * (2 ** min(failures - 1, 10)),
            )
            self._scope_retry_after[key] = time.monotonic() + delay

    def _record_scope_success(self, key: tuple[str, str]) -> None:
        with self._backoff_lock:
            self._scope_failures.pop(key, None)
            self._scope_retry_after.pop(key, None)

    def run_once(self) -> dict[str, int]:
        if not self._run_lock.acquire(blocking=False):
            return {"scopes_seen": 0, "dispatched": 0, "skipped": 0, "errors": 0}
        counts = {"scopes_seen": 0, "dispatched": 0, "skipped": 0, "errors": 0}
        try:
            scopes = self.store.list_pending_task_scopes(limit=self.scope_limit)
            if not isinstance(scopes, list):
                raise ValueError("Specialist queue returned an invalid scope list.")
            counts["scopes_seen"] = len(scopes)
            if not scopes:
                return counts

            # Scope scans can proceed concurrently, but this semaphore caps all
            # provider calls across every task to max_concurrency for this process.
            worker_gate = threading.BoundedSemaphore(self.max_concurrency)

            def process_scope(scope: Any) -> dict[str, int]:
                outcome = {"dispatched": 0, "skipped": 0, "errors": 0}
                if not isinstance(scope, Mapping):
                    outcome["errors"] = 1
                    return outcome
                task_id, account_id = scope.get("task_id"), scope.get("account_id")
                if (not isinstance(task_id, str) or not task_id or len(task_id) > 100
                        or not isinstance(account_id, str) or not account_id.strip() or len(account_id) > 128):
                    outcome["errors"] = 1
                    return outcome
                key = (task_id, account_id)
                if self._scope_is_backed_off(key):
                    outcome["skipped"] = 1
                    return outcome
                try:
                    task = self.runtime.get_task(task_id)
                    if (not isinstance(task, Mapping) or task.get("task_id") != task_id
                            or task.get("owner_user_id") != account_id
                            or task.get("state") in _TERMINAL_TASK_STATES):
                        self._record_scope_success(key)
                        outcome["skipped"] = 1
                        return outcome
                    runner, _provider_info = self.runner_factory(store=self.store, task=task)
                    result = dispatch_specialist_work_orders(
                        store=self.store, task=task, account_id=account_id,
                        worker_runner=runner, worker_id_prefix=self._worker_prefix,
                        max_concurrency=self.max_concurrency, worker_gate=worker_gate,
                    )
                    outcome["dispatched"] = int(result.get("dispatched_count", 0))
                    failed_workers = sum(
                        1 for item in result.get("outcomes", [])
                        if isinstance(item, Mapping) and item.get("status") == "dispatcher_error"
                    )
                    if failed_workers:
                        outcome["errors"] = failed_workers
                        self._record_scope_failure(key)
                    else:
                        self._record_scope_success(key)
                except Exception as exc:
                    # Provider messages and credentials are deliberately excluded.
                    self._record_scope_failure(key)
                    outcome["errors"] = 1
                    logger.warning("Specialist supervisor skipped a task after %s", type(exc).__name__)
                return outcome

            with ThreadPoolExecutor(max_workers=min(self.max_concurrency, len(scopes))) as pool:
                futures = [pool.submit(process_scope, scope) for scope in scopes]
                for future in as_completed(futures):
                    result = future.result()
                    for key in ("dispatched", "skipped", "errors"):
                        counts[key] += result[key]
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
        with self._lifecycle_lock:
            if self.running:
                return False
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._loop, name="cherry-specialist-supervisor", daemon=True,
            )
            self._thread.start()
            return True

    def stop(self, timeout: float = 5.0) -> None:
        try:
            valid_timeout = (
                isinstance(timeout, (int, float)) and not isinstance(timeout, bool)
                and math.isfinite(float(timeout)) and 0 <= timeout <= 30
            )
        except (OverflowError, TypeError, ValueError):
            valid_timeout = False
        if not valid_timeout:
            raise ValueError("Supervisor shutdown timeout must be between 0 and 30 seconds.")
        self._stop.set()
        with self._lifecycle_lock:
            thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=timeout)
        with self._lifecycle_lock:
            if thread and not thread.is_alive() and self._thread is thread:
                self._thread = None


def build_configured_supervisor(*, store: Any, runtime: Any) -> SpecialistSupervisor | None:
    """Construct only when explicitly enabled; disabled is the safe default."""
    if os.getenv("VOSI_SPECIALIST_SUPERVISOR_ENABLED", "false").strip().lower() not in {"1", "true", "yes", "on"}:
        return None
    try:
        interval = int(os.getenv("VOSI_SPECIALIST_SUPERVISOR_INTERVAL_SECONDS", "15"))
        scope_limit = int(os.getenv("VOSI_SPECIALIST_SUPERVISOR_SCOPE_LIMIT", "50"))
        concurrency = int(os.getenv("VOSI_SPECIALIST_SUPERVISOR_CONCURRENCY", "3"))
        backoff_base = int(os.getenv("VOSI_SPECIALIST_SUPERVISOR_BACKOFF_BASE_SECONDS", "5"))
        backoff_max = int(os.getenv("VOSI_SPECIALIST_SUPERVISOR_BACKOFF_MAX_SECONDS", "300"))
    except ValueError as exc:
        raise RuntimeError("Specialist supervisor configuration must use integer values.") from exc
    from specialist_provider import configured_specialist_runner
    return SpecialistSupervisor(
        store=store, runtime=runtime, runner_factory=configured_specialist_runner,
        interval_seconds=interval, scope_limit=scope_limit, max_concurrency=concurrency,
        backoff_base_seconds=backoff_base, backoff_max_seconds=backoff_max,
    )
