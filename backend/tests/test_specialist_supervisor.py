from specialist_supervisor import SpecialistSupervisor, build_configured_supervisor


class FakeStore:
    def __init__(self):
        self.cancelled = []
        self.scopes = [
            {"task_id": "task-a", "account_id": "account-a"},
            {"task_id": "task-b", "account_id": "account-b"},
            {"task_id": "task-c", "account_id": "account-c"},
        ]

    def list_pending_task_scopes(self, *, limit):
        return self.scopes[:limit]

    def recover_expired_claims(self, task_id, *, account_id):
        return {"requeued": 0, "exhausted": 0}

    def cancel_pending_for_task(self, task_id, *, account_id):
        self.cancelled.append((task_id, account_id))
        return 1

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
    assert store.cancelled == [("task-c", "account-c")]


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
