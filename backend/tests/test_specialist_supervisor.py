from specialist_supervisor import SpecialistSupervisor, build_configured_supervisor


class FakeStore:
    def __init__(self):
        self.scopes = [
            {"task_id": "task-a", "account_id": "account-a"},
            {"task_id": "task-b", "account_id": "account-b"},
            {"task_id": "task-c", "account_id": "account-c"},
        ]

    def list_pending_task_scopes(self, *, limit):
        return self.scopes[:limit]

    def recover_expired_claims(self, task_id, *, account_id):
        return {"requeued": 0, "exhausted": 0}

    def list_for_task(self, task_id, *, account_id):
        if task_id == "task-a":
            return [{"work_order_id": "order-a", "status": "assigned", "specialist": "researcher"}]
        return []

    def get_order(self, work_order_id):
        return {"work_order_id": work_order_id}


class FakeRuntime:
    def get_task(self, task_id):
        return {
            "task_id": task_id,
            "owner_user_id": {"task-a": "account-a", "task-b": "different-owner", "task-c": "account-c"}[task_id],
            "state": "running" if task_id != "task-c" else "completed",
        }


def test_supervisor_dispatches_only_live_account_bound_tasks():
    store = FakeStore()
    calls = []

    def runner_factory(*, store, task):
        def runner(*, task, work_order, worker_id):
            calls.append((task["task_id"], work_order["work_order_id"]))
            return {"status": "completed"}
        return runner, {"provider": "mock"}

    supervisor = SpecialistSupervisor(
        store=store, runtime=FakeRuntime(), runner_factory=runner_factory,
        interval_seconds=5, scope_limit=10, max_concurrency=2,
    )
    result = supervisor.run_once()
    assert result == {"scopes_seen": 3, "dispatched": 1, "skipped": 2, "errors": 0}
    assert calls == [("task-a", "order-a")]


def test_supervisor_is_single_flight_and_validates_bounds():
    import pytest

    with pytest.raises(ValueError):
        SpecialistSupervisor(
            store=FakeStore(), runtime=FakeRuntime(), runner_factory=lambda **kwargs: (lambda **kw: None, {}),
            interval_seconds=1,
        )


def test_supervisor_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("VOSI_SPECIALIST_SUPERVISOR_ENABLED", raising=False)
    assert build_configured_supervisor(store=FakeStore(), runtime=FakeRuntime()) is None


def test_supervisor_run_once_does_not_overlap():
    supervisor = SpecialistSupervisor(
        store=FakeStore(), runtime=FakeRuntime(),
        runner_factory=lambda **kwargs: (lambda **kw: None, {}),
    )
    supervisor._run_lock.acquire()
    try:
        assert supervisor.run_once() == {
            "scopes_seen": 0, "dispatched": 0, "skipped": 0, "errors": 0,
        }
    finally:
        supervisor._run_lock.release()


def test_supervisor_parallelizes_task_scopes_under_one_global_worker_cap():
    import threading
    import time

    class MultiScopeStore:
        def list_pending_task_scopes(self, *, limit):
            return [
                {"task_id": f"task-{i}", "account_id": f"account-{i}"}
                for i in range(4)
            ][:limit]

        def recover_expired_claims(self, task_id, *, account_id):
            return {"requeued": 0, "exhausted": 0}

        def list_for_task(self, task_id, *, account_id):
            return [{
                "work_order_id": f"order-{task_id}",
                "status": "assigned", "specialist": "researcher", "result": None,
            }]

        def get_order(self, work_order_id):
            return {"work_order_id": work_order_id}

    class MultiScopeRuntime:
        def get_task(self, task_id):
            index = task_id.split("-")[-1]
            return {
                "task_id": task_id, "owner_user_id": f"account-{index}",
                "state": "running",
            }

    lock = threading.Lock()
    active = 0
    maximum = 0

    def factory(*, store, task):
        def runner(*, task, work_order, worker_id):
            nonlocal active, maximum
            with lock:
                active += 1
                maximum = max(maximum, active)
            time.sleep(0.03)
            with lock:
                active -= 1
            return {"status": "completed"}
        return runner, {}

    supervisor = SpecialistSupervisor(
        store=MultiScopeStore(), runtime=MultiScopeRuntime(),
        runner_factory=factory, scope_limit=10, max_concurrency=2,
    )
    result = supervisor.run_once()
    assert result == {"scopes_seen": 4, "dispatched": 4, "skipped": 0, "errors": 0}
    assert maximum == 2


def test_supervisor_applies_per_scope_exponential_backoff():
    class OneScopeStore:
        def list_pending_task_scopes(self, *, limit):
            return [{"task_id": "task-a", "account_id": "account-a"}]

        def recover_expired_claims(self, task_id, *, account_id):
            return {"requeued": 0, "exhausted": 0}

        def list_for_task(self, task_id, *, account_id):
            return []

    class OneScopeRuntime:
        def get_task(self, task_id):
            return {
                "task_id": task_id, "owner_user_id": "account-a", "state": "running",
            }

    supervisor = SpecialistSupervisor(
        store=OneScopeStore(), runtime=OneScopeRuntime(),
        runner_factory=lambda **kwargs: (_ for _ in ()).throw(RuntimeError("provider secret")),
        interval_seconds=5, backoff_base_seconds=30, backoff_max_seconds=60,
    )
    first = supervisor.run_once()
    second = supervisor.run_once()
    assert first == {"scopes_seen": 1, "dispatched": 0, "skipped": 0, "errors": 1}
    assert second == {"scopes_seen": 1, "dispatched": 0, "skipped": 1, "errors": 0}


def test_supervisor_rejects_invalid_shutdown_timeout():
    import pytest

    supervisor = SpecialistSupervisor(
        store=FakeStore(), runtime=FakeRuntime(),
        runner_factory=lambda **kwargs: (lambda **kw: None, {}),
    )
    for timeout in (-1, 31, float("nan"), True):
        with pytest.raises(ValueError):
            supervisor.stop(timeout=timeout)


def test_supervisor_counts_worker_errors_and_cools_down_scope():
    class OneScopeStore:
        def list_pending_task_scopes(self, *, limit):
            return [{"task_id": "task-a", "account_id": "account-a"}]

        def recover_expired_claims(self, task_id, *, account_id):
            return {"requeued": 0, "exhausted": 0}

        def list_for_task(self, task_id, *, account_id):
            return [{
                "work_order_id": "order-a", "status": "assigned",
                "specialist": "researcher", "result": None,
            }]

        def get_order(self, work_order_id):
            return {"work_order_id": work_order_id}

    class OneScopeRuntime:
        def get_task(self, task_id):
            return {"task_id": task_id, "owner_user_id": "account-a", "state": "running"}

    supervisor = SpecialistSupervisor(
        store=OneScopeStore(), runtime=OneScopeRuntime(),
        runner_factory=lambda **kwargs: (
            lambda **worker_kwargs: (_ for _ in ()).throw(RuntimeError("provider secret")),
            {},
        ),
        backoff_base_seconds=30,
    )
    first = supervisor.run_once()
    second = supervisor.run_once()
    assert first == {"scopes_seen": 1, "dispatched": 1, "skipped": 0, "errors": 1}
    assert second == {"scopes_seen": 1, "dispatched": 0, "skipped": 1, "errors": 0}
