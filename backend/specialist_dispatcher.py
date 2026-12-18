"""Bounded parent-side dispatcher for durable specialist work orders.

The dispatcher only invokes a supplied worker runner for account-scoped,
assigned work. It never executes proposed device or browser actions.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import re
from typing import Any, Callable, Mapping

from specialist_review import build_specialist_review
from specialist_work_orders import SpecialistWorkOrderStore


MAX_SPECIALIST_CONCURRENCY = 3
_WORKER_PREFIX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")


def dispatch_specialist_work_orders(
    *,
    store: SpecialistWorkOrderStore,
    task: Mapping[str, Any],
    account_id: str,
    worker_runner: Callable[..., Any],
    worker_id_prefix: str = "parent-dispatch",
    max_concurrency: int = MAX_SPECIALIST_CONCURRENCY,
    worker_gate: Any | None = None,
) -> dict[str, Any]:
    """Run currently assigned orders concurrently and return a stable parent review.

    worker_runner is called with keyword arguments: task, work_order, worker_id.
    Per-order exceptions are isolated; output order follows queue creation order,
    not thread completion order. Leases and max-attempt policy remain enforced by
    SpecialistWorkOrderStore.claim/submit_result inside the worker implementation.
    """
    if not isinstance(task, Mapping):
        raise ValueError("A parent task object is required.")
    if not isinstance(account_id, str) or not account_id.strip() or len(account_id) > 128:
        raise ValueError("A bounded account scope is required.")
    task_owner = task.get("owner_user_id")
    if not isinstance(task_owner, str) or not task_owner.strip() or task_owner != account_id:
        raise ValueError("Specialist dispatch account must match the parent task owner.")
    if not isinstance(worker_id_prefix, str) or not _WORKER_PREFIX.fullmatch(worker_id_prefix):
        raise ValueError("A bounded worker ID prefix is required.")
    if worker_gate is not None and not (
        callable(getattr(worker_gate, "acquire", None))
        and callable(getattr(worker_gate, "release", None))
    ):
        raise ValueError("The global worker gate is invalid.")
    if (not isinstance(max_concurrency, int) or isinstance(max_concurrency, bool)
            or not 1 <= max_concurrency <= MAX_SPECIALIST_CONCURRENCY):
        raise ValueError("Specialist concurrency must be between 1 and 3.")
    if not callable(worker_runner):
        raise ValueError("A specialist worker runner is required.")

    task_id = task.get("task_id") or task.get("id")
    if not isinstance(task_id, str) or not task_id or len(task_id) > 100:
        raise ValueError("A bounded parent task ID is required.")

    recovery = {"requeued": 0, "exhausted": 0}
    recover = getattr(store, "recover_expired_claims", None)
    if callable(recover):
        recovery_value = recover(task_id, account_id=account_id)
        if not isinstance(recovery_value, Mapping) or any(
            not isinstance(recovery_value.get(key), int)
            or isinstance(recovery_value.get(key), bool)
            or recovery_value[key] < 0
            for key in ("requeued", "exhausted")
        ):
            raise ValueError("Specialist lease recovery returned invalid counters.")
        recovery = {"requeued": recovery_value["requeued"], "exhausted": recovery_value["exhausted"]}
    queued = store.list_for_task(task_id, account_id=account_id)
    if not isinstance(queued, list):
        raise ValueError("Specialist queue returned an invalid work-order list.")
    if any(not isinstance(item, Mapping) for item in queued):
        raise ValueError("Specialist queue contains a malformed work-order row.")
    if any(item.get("status") not in {"assigned", "claimed", "completed", "blocked", "failed"} for item in queued):
        raise ValueError("Specialist queue contains an unsupported work-order state.")
    assigned = [item for item in queued if item.get("status") == "assigned"]
    order_ids = [item.get("work_order_id") for item in assigned]
    if any(not isinstance(value, str) or not value or len(value) > 100 for value in order_ids):
        raise ValueError("Specialist queue contains an invalid work-order ID.")
    if len(order_ids) != len(set(order_ids)):
        raise ValueError("Specialist queue contains duplicate work-order IDs.")
    outcomes: dict[str, dict[str, Any]] = {}

    def run_one(index: int, item: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
        order_id = str(item.get("work_order_id") or "")
        worker_id = f"{worker_id_prefix}-{index + 1}"
        try:
            if worker_gate is not None:
                worker_gate.acquire()
            try:
                value = worker_runner(
                    task=task,
                    work_order=store.get_order(order_id),
                    worker_id=worker_id,
                )
            finally:
                if worker_gate is not None:
                    worker_gate.release()
            return order_id, {"status": "dispatched", "worker_id": worker_id, "result": value}
        except Exception as exc:
            # Keep diagnostics bounded and avoid exposing provider messages/secrets.
            return order_id, {
                "status": "dispatcher_error",
                "worker_id": worker_id,
                "error_type": type(exc).__name__,
            }

    if assigned:
        with ThreadPoolExecutor(max_workers=min(max_concurrency, len(assigned))) as pool:
            futures = [pool.submit(run_one, index, item) for index, item in enumerate(assigned)]
            for future in as_completed(futures):
                order_id, outcome = future.result()
                outcomes[order_id] = outcome

    ordered_outcomes = [
        {"work_order_id": item["work_order_id"], **outcomes[item["work_order_id"]]}
        for item in assigned if item["work_order_id"] in outcomes
    ]
    refreshed = store.list_for_task(task_id, account_id=account_id)
    review = build_specialist_review(refreshed)
    return {
        "task_id": task_id,
        "account_id": account_id,
        "dispatched_count": len(ordered_outcomes),
        "lease_recovery": recovery,
        "outcomes": ordered_outcomes,
        "review": review,
        "execution_authority": "none",
        "proposed_actions_untrusted": True,
        "parent_decision_required": True,
    }
