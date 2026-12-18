from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock
import time

import pytest

from specialist_dispatcher import dispatch_specialist_work_orders


class FakeStore:
    def __init__(self, rows):
        self.rows = rows
        self.orders = {row["work_order_id"]: {"work_order_id": row["work_order_id"]} for row in rows}

    def list_for_task(self, task_id, *, account_id):
        return list(self.rows)

    def get_order(self, work_order_id):
        return self.orders[work_order_id]


def test_dispatcher_runs_assigned_orders_and_preserves_queue_order():
    store = FakeStore([
        {"work_order_id": "a", "specialist": "researcher", "status": "assigned", "result": None},
        {"work_order_id": "b", "specialist": "writer", "status": "assigned", "result": None},
        {"work_order_id": "c", "specialist": "productivity", "status": "completed", "result": None},
    ])
    def runner(*, task, work_order, worker_id):
        return {"work_order_id": work_order["work_order_id"], "worker_id": worker_id}

    result = dispatch_specialist_work_orders(
        store=store, task={"task_id": "task-1", "owner_user_id": "acct-1", "state": "running"}, account_id="acct-1",
        worker_runner=runner, max_concurrency=2,
    )
    assert result["dispatched_count"] == 2
    assert [item["work_order_id"] for item in result["outcomes"]] == ["a", "b"]
    assert result["execution_authority"] == "none"
    assert result["parent_decision_required"] is True


def test_dispatcher_bounds_concurrency_and_isolates_worker_errors():
    rows = [{"work_order_id": str(i), "specialist": "researcher", "status": "assigned", "result": None} for i in range(6)]
    store = FakeStore(rows)
    lock = Lock()
    active = 0
    maximum = 0

    def runner(*, task, work_order, worker_id):
        nonlocal active, maximum
        with lock:
            active += 1
            maximum = max(maximum, active)
        time.sleep(0.02)
        with lock:
            active -= 1
        if work_order["work_order_id"] == "2":
            raise RuntimeError("provider secret must not be copied")
        return {"ok": True}

    result = dispatch_specialist_work_orders(
        store=store, task={"task_id": "task-1", "owner_user_id": "acct-1"}, account_id="acct-1",
        worker_runner=runner, max_concurrency=2,
    )
    assert maximum <= 2
    failed = next(item for item in result["outcomes"] if item["work_order_id"] == "2")
    assert failed["status"] == "dispatcher_error"
    assert failed["error_type"] == "RuntimeError"
    assert "secret" not in str(failed)


@pytest.mark.parametrize("value", [0, 4, True, "2"])
def test_dispatcher_rejects_unsafe_concurrency(value):
    with pytest.raises(ValueError):
        dispatch_specialist_work_orders(
            store=FakeStore([]), task={"task_id": "task-1"}, account_id="acct-1",
            worker_runner=lambda **kwargs: None, max_concurrency=value,
        )


@pytest.mark.parametrize("task", [
    {"task_id": "task-1", "owner_user_id": "acct-2", "state": "running"},
    {"task_id": "task-1", "owner_user_id": "", "state": "running"},
    {"task_id": "task-1", "owner_user_id": "acct-1", "state": "completed"},
    {"task_id": "task-1", "owner_user_id": "acct-1", "state": "failed"},
    {"task_id": "task-1", "owner_user_id": "acct-1", "state": "cancelled"},
    {"task_id": "task-1", "owner_user_id": "acct-1", "state": "skipped"},
])
def test_dispatcher_rejects_unowned_or_terminal_parent_tasks(task):
    store = FakeStore([
        {"work_order_id": "a", "specialist": "researcher", "status": "assigned", "result": None},
    ])
    called = []
    with pytest.raises(ValueError):
        dispatch_specialist_work_orders(
            store=store, task=task, account_id="acct-1",
            worker_runner=lambda **kwargs: called.append(kwargs),
        )
    assert called == []
