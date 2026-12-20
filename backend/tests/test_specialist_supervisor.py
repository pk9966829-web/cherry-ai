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
            "state": "running" if task_id != "task-c" else "skipped",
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
    assert result == {
        "scopes_seen": 3, "dispatched": 1, "skipped": 2, "errors": 0,
        "worker_errors": 0, "requeued": 0, "exhausted": 0,
    }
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
            "worker_errors": 0, "requeued": 0, "exhausted": 0,
        }
    finally:
        supervisor._run_lock.release()


def test_new_supervisor_instance_recovers_expired_claim_and_finishes_durable_order(tmp_path):
    """A process restart must resume durable work without reusing old in-memory state."""
    from datetime import datetime, timedelta, timezone
    from specialist_work_orders import SpecialistWorkOrderStore, create_work_order

    now = datetime.now(timezone.utc) - timedelta(seconds=60)
    database = str(tmp_path / "agent.sqlite3")
    task = {
        "task_id": "restart-task", "owner_user_id": "restart-account",
        "state": "running", "goal": "Prepare a safe implementation proposal",
        "steps": [{"capability": "device.volume.set", "target_platform": "desktop"}],
    }
    order = create_work_order(
        task, specialist="software_engineer",
        requested_capabilities=["device.volume.set"],
        deliverables=["test report"],
        expires_at=(now + timedelta(minutes=10)).isoformat(),
        max_attempts=2, now=now,
    )
    first_process_store = SpecialistWorkOrderStore(database)
    first_process_store.assign(order, task=task, now=now)
    first_process_store.claim(
        order["work_order_id"], specialist="software_engineer",
        worker_id="worker-before-restart", task=task, lease_seconds=30, now=now,
    )

    # Simulate a new process: create a fresh store and supervisor over the same DB.
    restarted_store = SpecialistWorkOrderStore(database)
    runtime = type("Runtime", (), {"get_task": lambda self, _task_id: task})()
    calls = []

    def runner_factory(*, store, task):
        def runner(*, task, work_order, worker_id):
            claim = store.claim(
                work_order["work_order_id"], specialist=work_order["specialist"],
                worker_id=worker_id, task=task, lease_seconds=60,
                now=now + timedelta(seconds=31),
            )
            calls.append((worker_id, claim["attempts"]))
            result = {
                "work_order_id": work_order["work_order_id"],
                "task_id": task["task_id"], "account_id": task["owner_user_id"],
                "attempt": claim["attempts"], "status": "completed",
                "summary": "Recovered and completed after restart.",
                "deliverables": {"test report": "Synthetic restart recovery passed."},
                "proposed_actions": [],
            }
            return store.submit_result(
                work_order["work_order_id"], worker_id=worker_id,
                result=result, task=task, now=now + timedelta(seconds=32),
            )
        return runner, {"provider": "fake"}

    restarted_supervisor = SpecialistSupervisor(
        store=restarted_store, runtime=runtime, runner_factory=runner_factory,
        interval_seconds=5, scope_limit=10, max_concurrency=1,
    )
    outcome = restarted_supervisor.run_once()
    saved = restarted_store.list_for_task(
        task["task_id"], account_id=task["owner_user_id"],
    )[0]
    assert outcome["dispatched"] == 1
    assert outcome["errors"] == 0
    assert outcome["skipped"] == 0
    assert calls and calls[0][1] == 2
    assert saved["status"] == "completed"
    assert saved["attempts"] == 2
    assert saved["result"]["execution_authority"] == "none"


def test_supervisor_cancels_persisted_orders_when_parent_is_terminal(tmp_path):
    from datetime import datetime, timedelta, timezone
    from specialist_work_orders import SpecialistWorkOrderStore, create_work_order

    now = datetime.now(timezone.utc) - timedelta(seconds=31)
    database = str(tmp_path / "agent.sqlite3")
    task = {
        "task_id": "terminal-task", "owner_user_id": "terminal-account",
        "state": "running", "steps": [
            {"capability": "device.volume.set", "target_platform": "desktop"},
        ],
    }
    order = create_work_order(
        task, specialist="researcher", requested_capabilities=[],
        deliverables=["test report"],
        expires_at=(now + timedelta(minutes=10)).isoformat(), now=now,
    )
    store = SpecialistWorkOrderStore(database)
    store.assign(order, task=task, now=now)
    terminal_runtime = type("Runtime", (), {
        "get_task": lambda self, _task_id: {**task, "state": "cancelled"},
    })()
    factory_calls = []
    supervisor = SpecialistSupervisor(
        store=store, runtime=terminal_runtime,
        runner_factory=lambda **kwargs: (factory_calls.append(True), None),
        interval_seconds=5, scope_limit=10, max_concurrency=1,
    )
    result = supervisor.run_once()
    saved = store.list_for_task(task["task_id"], account_id=task["owner_user_id"])[0]
    assert result["skipped"] == 1
    assert result["dispatched"] == 0
    assert factory_calls == []
    assert saved["status"] == "cancelled"


def test_two_supervisor_instances_dispatch_one_provider_call_for_same_order(tmp_path):
    """Separate supervisor instances must rely on the shared DB claim, not local locks."""
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime, timedelta, timezone
    from specialist_work_orders import SpecialistWorkOrderStore, create_work_order

    now = datetime.now(timezone.utc)
    database = str(tmp_path / "multi-supervisor.sqlite3")
    task = {
        "task_id": "multi-supervisor-task", "owner_user_id": "multi-supervisor-account",
        "state": "running", "steps": [
            {"capability": "device.volume.set", "target_platform": "desktop"},
        ],
    }
    order = create_work_order(
        task, specialist="software_engineer", requested_capabilities=[],
        deliverables=["test report"],
        expires_at=(now + timedelta(minutes=10)).isoformat(), now=now,
    )
    setup_store = SpecialistWorkOrderStore(database)
    setup_store.assign(order, task=task, now=now)
    stores = [SpecialistWorkOrderStore(database), SpecialistWorkOrderStore(database)]
    runtime = type("Runtime", (), {"get_task": lambda self, _task_id: task})()
    # Synchronize both dispatchers after they have taken their assigned-order
    # snapshots. Do not block inside the runner: a correct early claim by one
    # supervisor may make the second dispatcher skip the order entirely.
    snapshot_gate = threading.Barrier(2)
    synchronized_stores = []
    for store in stores:
        class SnapshotStore:
            def __init__(self, inner):
                self.inner = inner
                self.waited = False

            def recover_expired_claims(self, *args, **kwargs):
                return self.inner.recover_expired_claims(*args, **kwargs)

            def list_for_task(self, *args, **kwargs):
                rows = self.inner.list_for_task(*args, **kwargs)
                if not self.waited:
                    self.waited = True
                    snapshot_gate.wait(timeout=5)
                return rows

            def __getattr__(self, name):
                return getattr(self.inner, name)
        synchronized_stores.append(SnapshotStore(store))
    provider_calls = []
    provider_lock = threading.Lock()

    def make_supervisor(store):
        def runner_factory(*, store, task):
            def runner(*, task, work_order, worker_id):
                claim = store.claim(
                    work_order["work_order_id"], specialist=work_order["specialist"],
                    worker_id=worker_id, task=task, lease_seconds=60,
                )
                with provider_lock:
                    provider_calls.append(claim["attempts"])
                return {"status": "completed"}
            return runner, {"provider": "synthetic"}

        return SpecialistSupervisor(
            store=store, runtime=runtime, runner_factory=runner_factory,
            interval_seconds=5, scope_limit=10, max_concurrency=1,
        )

    supervisors = [make_supervisor(store) for store in synchronized_stores]
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda supervisor: supervisor.run_once(), supervisors))

    assert len(provider_calls) == 1
    assert provider_calls == [1]
    assert sum(item["dispatched"] for item in outcomes) == 1
    saved = setup_store.list_for_task(task["task_id"], account_id=task["owner_user_id"])[0]
    assert saved["status"] == "claimed"
    assert saved["attempts"] == 1

def test_concurrent_supervisor_start_creates_only_one_polling_thread():
    from concurrent.futures import ThreadPoolExecutor

    supervisor = SpecialistSupervisor(
        store=FakeStore(), runtime=FakeRuntime(),
        runner_factory=lambda **kwargs: (lambda **kw: None, {}),
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _item: supervisor.start(), range(2)))
    try:
        assert sorted(outcomes) == [False, True]
        assert supervisor.running is True
    finally:
        supervisor.stop(timeout=2)
    assert supervisor.running is False


def test_supervisor_rejects_malformed_scope_and_continues_other_scopes():
    store = FakeStore()
    store.scopes = [
        {"task_id": "", "account_id": "account-a"},
        {"task_id": "task-a", "account_id": "account-a"},
    ]
    supervisor = SpecialistSupervisor(
        store=store, runtime=FakeRuntime(),
        runner_factory=lambda **kwargs: (lambda **kw: {"status": "completed"}, {}),
    )
    result = supervisor.run_once()
    assert result["scopes_seen"] == 2
    assert result["errors"] == 1
    assert result["dispatched"] == 1


def test_supervisor_reports_worker_errors_separately():
    store = FakeStore()
    store.scopes = [{"task_id": "task-a", "account_id": "account-a"}]
    def runner_factory(*, store, task):
        def runner(**kwargs):
            raise RuntimeError("provider secret must not appear in diagnostics")
        return runner, {}
    supervisor = SpecialistSupervisor(store=store, runtime=FakeRuntime(), runner_factory=runner_factory)
    result = supervisor.run_once()
    assert result["worker_errors"] == 1
    assert result["errors"] == 0
