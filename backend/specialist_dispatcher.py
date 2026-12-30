"""Bounded parent-side dispatcher for durable specialist work orders.

The dispatcher only invokes a supplied worker runner for account-scoped,
assigned work. It never executes proposed device or browser actions.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Mapping

from specialist_review import build_specialist_review
from specialist_work_orders import SpecialistWorkOrderStore


MAX_SPECIALIST_CONCURRENCY = 3


def _resource_aware_concurrency(requested: int) -> int:
    try:
        from resource_manager import resources

        return max(1, min(requested, resources.effective_workers(requested)))
    except Exception:
        return requested


def dispatch_specialist_work_orders(
    *,
    store: SpecialistWorkOrderStore,
    task: Mapping[str, Any],
    account_id: str,
    worker_runner: Callable[..., Any],
    worker_id_prefix: str = "parent-dispatch",
    max_concurrency: int = MAX_SPECIALIST_CONCURRENCY,
) -> dict[str, Any]:
    """Run currently assigned orders concurrently and return a stable parent review.

    worker_runner is called with keyword arguments: task, work_order, worker_id.
    Per-order exceptions are isolated; output order follows queue creation order,
    not thread completion order. Leases and max-attempt policy remain enforced by
    SpecialistWorkOrderStore.claim/submit_result inside the worker implementation.
    """
    if not isinstance(account_id, str) or not account_id.strip():
        raise ValueError("An account scope is required for specialist dispatch.")
    if not isinstance(worker_id_prefix, str) or not worker_id_prefix.strip():
        raise ValueError("A worker ID prefix is required.")
    if (not isinstance(max_concurrency, int) or isinstance(max_concurrency, bool)
            or not 1 <= max_concurrency <= MAX_SPECIALIST_CONCURRENCY):
        raise ValueError("Specialist concurrency must be between 1 and 3.")
    if not callable(worker_runner):
        raise ValueError("A specialist worker runner is required.")

    task_id = task.get("task_id") or task.get("id")
    if not isinstance(task_id, str) or not task_id:
        raise ValueError("Parent task ID is required.")

    owner_id = task.get("owner_user_id")
    if not isinstance(owner_id, str) or not owner_id.strip() or owner_id != account_id:
        raise ValueError("Parent task must belong to the requested account scope.")
    if task.get("state") in {"completed", "failed", "cancelled", "skipped"}:
        raise ValueError("Terminal parent tasks cannot dispatch specialist work.")

    recovery = {"requeued": 0, "exhausted": 0}
    recover = getattr(store, "recover_expired_claims", None)
    if callable(recover):
        recovery = recover(task_id, account_id=account_id)
    queued = store.list_for_task(task_id, account_id=account_id)
    assigned = [item for item in queued if item.get("status") == "assigned"]
    outcomes: dict[str, dict[str, Any]] = {}

    def run_one(index: int, item: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
        order_id = str(item.get("work_order_id") or "")
        worker_id = f"{worker_id_prefix}-{index + 1}"
        try:
            from resource_manager import resources
            resources.worker_started()
        except Exception:
            resources = None
        try:
            value = worker_runner(
                task=task,
                work_order=store.get_order(order_id),
                worker_id=worker_id,
            )
            return order_id, {"status": "dispatched", "worker_id": worker_id, "result": value}
        except Exception as exc:
            # Keep diagnostics bounded and avoid exposing provider messages/secrets.
            return order_id, {
                "status": "dispatcher_error",
                "worker_id": worker_id,
                "error_type": type(exc).__name__,
            }
        finally:
            if resources is not None:
                resources.worker_finished()

    effective_concurrency = _resource_aware_concurrency(max_concurrency)
    if assigned:
        with ThreadPoolExecutor(max_workers=min(effective_concurrency, len(assigned))) as pool:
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
        "dispatched_count": sum(1 for item in ordered_outcomes if item.get("status") == "dispatched"),
        "worker_error_count": sum(1 for item in ordered_outcomes if item.get("status") == "dispatcher_error"),
        "effective_concurrency": effective_concurrency,
        "lease_recovery": recovery,
        "outcomes": ordered_outcomes,
        "review": review,
        "execution_authority": "none",
        "proposed_actions_untrusted": True,
        "parent_decision_required": True,
    }
