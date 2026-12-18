import pytest
from types import SimpleNamespace

from specialist_work_orders import SpecialistWorkOrderStore, WorkOrderValidationError
from specialist_worker import run_specialist_work_order

from datetime import datetime, timedelta, timezone

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)


def parent_task():
    return {
        "task_id": "task-123", "owner_user_id": "account-abc",
        "steps": [
            {"capability": "device.volume.set", "target_platform": "desktop"},
            {"capability": "device.app.launch", "target_platform": "desktop"},
        ],
    }


def make_order(task, **overrides):
    from specialist_work_orders import create_work_order
    args = {
        "specialist": "software_engineer",
        "requested_capabilities": ["device.volume.set"],
        "deliverables": ["implementation notes", "test report"],
        "expires_at": (NOW + timedelta(minutes=10)).isoformat(), "now": NOW,
    }
    args.update(overrides)
    return create_work_order(task, **args)


class FakeClient:
    def __init__(self, content):
        self.chat = SimpleNamespace(completions=SimpleNamespace(
            create=lambda **kwargs: SimpleNamespace(choices=[
                SimpleNamespace(message=SimpleNamespace(content=content))
            ])
        ))


def test_worker_claims_generates_validated_result_and_persists(tmp_path):
    import json
    task = parent_task()
    task = {**task, "goal": "Set desktop volume to 25"}
    order = make_order(task, max_attempts=2)
    store = SpecialistWorkOrderStore(str(tmp_path / "agent.sqlite3"))
    store.assign(order, task=task, now=NOW)
    payload = {
        "status": "completed",
        "summary": "Prepared a bounded implementation proposal.",
        "deliverables": {"implementation notes": "Use the existing desktop volume adapter.", "test report": "Tests were not run."},
        "proposed_actions": [{"capability": "device.volume.set", "target_platform": "desktop", "arguments": {"volume": 25}}],
    }
    result = run_specialist_work_order(
        store=store, task=task, work_order=order, worker_id="worker-one",
        client=FakeClient(json.dumps(payload)), model="test-model", now=NOW,
    )
    assert result["status"] == "completed"
    assert result["execution_authority"] == "none"
    assert result["proposed_actions_untrusted"] is True
    assert store.list_for_task(task["task_id"], account_id=task["owner_user_id"])[0]["status"] == "completed"


def test_worker_persists_provider_failure_without_leaking_exception(tmp_path):
    task = parent_task()
    order = make_order(task, max_attempts=2)
    store = SpecialistWorkOrderStore(str(tmp_path / "agent.sqlite3"))
    store.assign(order, task=task, now=NOW)

    class BrokenClient:
        def __init__(self):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.fail))
        @staticmethod
        def fail(**kwargs):
            raise RuntimeError("provider secret-bearing error")

    result = run_specialist_work_order(
        store=store, task=task, work_order=order, worker_id="worker-one",
        client=BrokenClient(), model="test-model", now=NOW,
    )
    assert result["status"] == "retrying"
    assert result["error_code"] == "WORKER_EXECUTION_FAILED"
    stored = store.list_for_task(task["task_id"], account_id=task["owner_user_id"])[0]
    assert stored["status"] == "assigned"
    assert stored["result"] is None


def test_worker_rejects_undeclared_proposal_and_records_failure(tmp_path):
    import json
    task = parent_task()
    order = make_order(task, max_attempts=2)
    store = SpecialistWorkOrderStore(str(tmp_path / "agent.sqlite3"))
    store.assign(order, task=task, now=NOW)
    payload = {
        "status": "completed", "summary": "Done",
        "deliverables": {"unexpected": "not permitted"}, "proposed_actions": [],
    }
    result = run_specialist_work_order(
        store=store, task=task, work_order=order, worker_id="worker-one",
        client=FakeClient(json.dumps(payload)), model="test-model", now=NOW,
    )
    assert result["status"] == "retrying"
    assert result["error_code"] == "INVALID_WORKER_OUTPUT"
    stored = store.list_for_task(task["task_id"], account_id=task["owner_user_id"])[0]
    assert stored["status"] == "assigned"
    assert stored["result"] is None



def test_worker_cancels_claim_when_parent_becomes_terminal_during_generation(tmp_path):
    import json
    import pytest
    from specialist_work_orders import WorkOrderValidationError

    task = {**parent_task(), "goal": "Set desktop volume", "state": "ready"}
    order = make_order(task, max_attempts=2)
    store = SpecialistWorkOrderStore(str(tmp_path / "agent.sqlite3"))
    store.assign(order, task=task, now=NOW)
    latest = {"count": 0}

    def load_parent():
        latest["count"] += 1
        return task if latest["count"] == 1 else {**task, "state": "cancelled"}

    payload = {
        "status": "completed", "summary": "Prepared a proposal.",
        "deliverables": {"test report": "No action executed."}, "proposed_actions": [],
    }
    with pytest.raises(WorkOrderValidationError, match="became terminal"):
        run_specialist_work_order(
            store=store, task=task, work_order=order, worker_id="worker-one",
            client=FakeClient(json.dumps(payload)), model="test-model", now=NOW,
            task_loader=load_parent,
        )
    stored = store.list_for_task(task["task_id"], account_id=task["owner_user_id"])[0]
    assert stored["status"] == "cancelled"
    assert stored["result"] is None


def test_worker_refuses_terminal_parent_before_claim_or_provider_call(tmp_path):
    import pytest
    from specialist_work_orders import WorkOrderValidationError

    task = {**parent_task(), "goal": "Set desktop volume", "state": "ready"}
    order = make_order(task, max_attempts=2)
    store = SpecialistWorkOrderStore(str(tmp_path / "agent.sqlite3"))
    store.assign(order, task=task, now=NOW)

    class NeverCalledClient:
        chat = SimpleNamespace(completions=SimpleNamespace(
            create=lambda **kwargs: (_ for _ in ()).throw(AssertionError("provider must not be called"))
        ))

    with pytest.raises(WorkOrderValidationError, match="became terminal"):
        run_specialist_work_order(
            store=store, task=task, work_order=order, worker_id="worker-one",
            client=NeverCalledClient(), model="test-model", now=NOW,
            task_loader=lambda: {**task, "state": "completed"},
        )
    stored = store.list_for_task(task["task_id"], account_id=task["owner_user_id"])[0]
    assert stored["status"] == "cancelled"
    assert stored["attempts"] == 0


def test_provider_failure_retries_once_then_succeeds_within_attempt_budget(tmp_path):
    import json
    task = {**parent_task(), "goal": "Prepare implementation notes"}
    order = make_order(task, max_attempts=2)
    store = SpecialistWorkOrderStore(str(tmp_path / "agent.sqlite3"))

    store.assign(order, task=task, now=NOW)

    class BrokenClient:
        chat = SimpleNamespace(completions=SimpleNamespace(
            create=lambda **kwargs: (_ for _ in ()).throw(RuntimeError("private provider details"))
        ))

    first = run_specialist_work_order(
        store=store, task=task, work_order=order, worker_id="worker-one",
        client=BrokenClient(), model="test-model", now=NOW,
    )
    assert first["status"] == "retrying"
    assert first["error_code"] == "WORKER_EXECUTION_FAILED"

    payload = {
        "status": "completed", "summary": "Recovered on the bounded retry.",
        "deliverables": {"test report": "Completed without executing actions."},
        "proposed_actions": [],
    }
    second = run_specialist_work_order(
        store=store, task=task, work_order=order, worker_id="worker-two",
        client=FakeClient(json.dumps(payload)), model="test-model",
        now=NOW + timedelta(seconds=1),
    )
    assert second["status"] == "completed"
    stored = store.list_for_task(task["task_id"], account_id=task["owner_user_id"])[0]
    assert stored["status"] == "completed"
    assert stored["attempts"] == 2


def test_worker_failure_after_final_attempt_is_terminal_and_sanitized(tmp_path):
    task = parent_task()
    order = make_order(task, max_attempts=1)
    store = SpecialistWorkOrderStore(str(tmp_path / "agent.sqlite3"))
    store.assign(order, task=task, now=NOW)

    class BrokenClient:
        chat = SimpleNamespace(completions=SimpleNamespace(
            create=lambda **kwargs: (_ for _ in ()).throw(RuntimeError("token=secret-value"))
        ))

    result = run_specialist_work_order(
        store=store, task=task, work_order=order, worker_id="worker-one",
        client=BrokenClient(), model="test-model", now=NOW,
    )
    assert result["status"] == "failed"
    assert result["error_code"] == "WORKER_EXECUTION_FAILED"
    assert "secret-value" not in str(result)
    stored = store.list_for_task(task["task_id"], account_id=task["owner_user_id"])[0]
    assert stored["status"] == "failed"
    assert stored["result"]["execution_authority"] == "none"


@pytest.mark.parametrize("terminal_state", ["completed", "failed", "cancelled", "skipped"])
def test_worker_never_claims_or_calls_provider_for_any_terminal_parent(tmp_path, terminal_state):
    import pytest
    from specialist_work_orders import WorkOrderValidationError

    task = {**parent_task(), "goal": "Set desktop volume", "state": "ready"}
    order = make_order(task, max_attempts=2)
    store = SpecialistWorkOrderStore(str(tmp_path / f"{terminal_state}.sqlite3"))
    store.assign(order, task=task, now=NOW)

    class NeverCalledClient:
        chat = SimpleNamespace(completions=SimpleNamespace(
            create=lambda **kwargs: (_ for _ in ()).throw(AssertionError("provider must not be called"))
        ))

    with pytest.raises(WorkOrderValidationError, match="became terminal"):
        run_specialist_work_order(
            store=store, task=task, work_order=order, worker_id="worker-one",
            client=NeverCalledClient(), model="test-model", now=NOW,
            task_loader=lambda: {**task, "state": terminal_state},
        )
    stored = store.list_for_task(task["task_id"], account_id=task["owner_user_id"])[0]
    assert stored["status"] == "cancelled"
    assert stored["attempts"] == 0


def test_long_provider_call_renews_claim_before_persisting(tmp_path):
    import json
    import time
    started = datetime.now(timezone.utc)
    task = {**parent_task(), "goal": "Prepare implementation notes"}
    order = make_order(
        task, max_attempts=2,
        expires_at=(started + timedelta(minutes=10)).isoformat(),
        now=started,
    )
    store = SpecialistWorkOrderStore(str(tmp_path / "heartbeat.sqlite3"))
    store.assign(order, task=task, now=started)
    payload = {
        "status": "completed",
        "summary": "Finished after a deliberately delayed provider response.",
        "deliverables": {
            "implementation notes": "Lease heartbeat remained active.",
            "test report": "Synthetic test only.",
        },
        "proposed_actions": [],
    }

    class SlowClient:
        def __init__(self):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.generate))

        @staticmethod
        def generate(**kwargs):
            time.sleep(0.35)
            return SimpleNamespace(choices=[
                SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))
            ])

    result = run_specialist_work_order(
        store=store, task=task, work_order=order, worker_id="heartbeat-worker",
        client=SlowClient(), model="test-model", lease_seconds=30,
        now=started, heartbeat_interval_seconds=0.1,
    )
    assert result["status"] == "completed"
    saved = store.list_for_task(task["task_id"], account_id=task["owner_user_id"])[0]
    assert saved["status"] == "completed"
    assert datetime.fromisoformat(saved["lease_until"]) > started + timedelta(seconds=30)


def test_heartbeat_failure_prevents_accepting_provider_result(tmp_path):
    import json
    import time
    started = datetime.now(timezone.utc)
    task = {**parent_task(), "goal": "Prepare implementation notes"}
    order = make_order(
        task, max_attempts=2,
        expires_at=(started + timedelta(minutes=10)).isoformat(),
        now=started,
    )
    store = SpecialistWorkOrderStore(str(tmp_path / "heartbeat-failure.sqlite3"))
    store.assign(order, task=task, now=started)
    renew_calls = []

    def lost_lease(*args, **kwargs):
        renew_calls.append(True)
        raise WorkOrderValidationError("synthetic lease lost")

    store.renew_claim = lost_lease
    payload = {
        "status": "completed",
        "summary": "This output must not be accepted.",
        "deliverables": {
            "implementation notes": "Untrusted synthetic output.",
            "test report": "Synthetic only.",
        },
        "proposed_actions": [],
    }

    class SlowClient:
        def __init__(self):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.generate))

        @staticmethod
        def generate(**kwargs):
            time.sleep(0.25)
            return SimpleNamespace(choices=[
                SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))
            ])

    result = run_specialist_work_order(
        store=store, task=task, work_order=order, worker_id="heartbeat-failure-worker",
        client=SlowClient(), model="test-model", lease_seconds=30,
        now=started, heartbeat_interval_seconds=0.1,
    )
    assert renew_calls
    assert result["status"] == "retrying"
    saved = store.list_for_task(task["task_id"], account_id=task["owner_user_id"])[0]
    assert saved["status"] == "assigned"
    assert saved["result"] is None
    assert saved["attempts"] == 1


def test_invalid_heartbeat_configuration_does_not_claim_work(tmp_path):
    task = parent_task()
    order = make_order(task, max_attempts=2)
    store = SpecialistWorkOrderStore(str(tmp_path / "heartbeat-invalid.sqlite3"))
    store.assign(order, task=task, now=NOW)

    with pytest.raises(WorkOrderValidationError, match="Heartbeat interval"):
        run_specialist_work_order(
            store=store, task=task, work_order=order, worker_id="worker-one",
            client=FakeClient("{}"), model="test-model", now=NOW,
            heartbeat_interval_seconds=0,
        )
    saved = store.list_for_task(task["task_id"], account_id=task["owner_user_id"])[0]
    assert saved["status"] == "assigned"
    assert saved["attempts"] == 0



def test_worker_reports_lost_claim_without_mutating_replacement_state(tmp_path):
    task = parent_task()
    order = make_order(task, max_attempts=2)
    store = SpecialistWorkOrderStore(str(tmp_path / "lost-claim.sqlite3"))
    store.assign(order, task=task, now=NOW)

    def claim_already_replaced(*args, **kwargs):
        raise WorkOrderValidationError("claim belongs to a newer worker")

    store.fail_claim = claim_already_replaced

    class BrokenClient:
        chat = SimpleNamespace(completions=SimpleNamespace(
            create=lambda **kwargs: (_ for _ in ()).throw(RuntimeError("provider unavailable"))
        ))

    result = run_specialist_work_order(
        store=store, task=task, work_order=order, worker_id="stale-worker",
        client=BrokenClient(), model="test-model", now=NOW,
    )
    assert result == {
        "work_order_id": order["work_order_id"],
        "status": "lease_lost",
        "error_code": "CLAIM_NO_LONGER_ACTIVE",
        "execution_authority": "none",
    }
    saved = store.list_for_task(task["task_id"], account_id=task["owner_user_id"])[0]
    assert saved["status"] == "claimed"
    assert saved["result"] is None
