from types import SimpleNamespace

import pytest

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
    assert result["status"] == "failed"
    assert "provider secret" not in result["summary"]
    assert result["deliverables"] == {}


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
    assert result["status"] == "failed"
    assert result["deliverables"] == {}


def test_worker_fails_over_on_transport_error_without_second_claim(tmp_path):
    import json
    task = {**parent_task(), "goal": "Set desktop volume to 25"}
    order = make_order(task, max_attempts=2)
    store = SpecialistWorkOrderStore(str(tmp_path / "agent.sqlite3"))
    store.assign(order, task=task, now=NOW)

    class FailingClient:
        def __init__(self):
            self.chat = SimpleNamespace(completions=SimpleNamespace(
                create=lambda **kwargs: (_ for _ in ()).throw(TimeoutError("primary secret"))
            ))

    payload = {
        "status": "completed",
        "summary": "Fallback provider prepared a proposal.",
        "deliverables": {"implementation notes": "Use the existing adapter.", "test report": "Not run."},
        "proposed_actions": [{"capability": "device.volume.set", "target_platform": "desktop", "arguments": {"volume": 25}}],
    }
    result = run_specialist_work_order(
        store=store, task=task, work_order=order, worker_id="worker-one",
        client=FailingClient(), model="primary",
        fallback_clients=[(FakeClient(json.dumps(payload)), "fallback")], now=NOW,
    )
    assert result["status"] == "completed"
    assert result["attempt"] == 1
    saved = store.list_for_task(task["task_id"], account_id=task["owner_user_id"])[0]
    assert saved["attempts"] == 1
    assert saved["status"] == "completed"


def test_worker_rejects_more_than_one_fallback_before_claiming(tmp_path):
    task = parent_task()
    order = make_order(task, max_attempts=2)
    store = SpecialistWorkOrderStore(str(tmp_path / "agent.sqlite3"))
    store.assign(order, task=task, now=NOW)
    with pytest.raises(WorkOrderValidationError, match="At most one"):
        run_specialist_work_order(
            store=store, task=task, work_order=order, worker_id="worker-one",
            client=FakeClient("{}"), model="primary",
            fallback_clients=[(FakeClient("{}"), "fallback-1"),
                              (FakeClient("{}"), "fallback-2")],
            now=NOW,
        )
    saved = store.list_for_task(task["task_id"], account_id=task["owner_user_id"])[0]
    assert saved["status"] == "assigned"
    assert saved["attempts"] == 0


def test_worker_rejects_invalid_primary_model_before_claiming(tmp_path):
    task = parent_task()
    order = make_order(task, max_attempts=2)
    store = SpecialistWorkOrderStore(str(tmp_path / "agent.sqlite3"))
    store.assign(order, task=task, now=NOW)
    with pytest.raises(WorkOrderValidationError, match="Primary specialist model"):
        run_specialist_work_order(
            store=store, task=task, work_order=order, worker_id="worker-one",
            client=FakeClient("{}"), model=" ", now=NOW,
        )
    saved = store.list_for_task(task["task_id"], account_id=task["owner_user_id"])[0]
    assert saved["status"] == "assigned"
    assert saved["attempts"] == 0


def test_worker_rejects_missing_primary_client_before_claiming(tmp_path):
    task = parent_task()
    order = make_order(task, max_attempts=2)
    store = SpecialistWorkOrderStore(str(tmp_path / "agent.sqlite3"))
    store.assign(order, task=task, now=NOW)
    with pytest.raises(WorkOrderValidationError, match="provider client is required"):
        run_specialist_work_order(
            store=store, task=task, work_order=order, worker_id="worker-one",
            client=None, model="primary", now=NOW,
        )
    saved = store.list_for_task(task["task_id"], account_id=task["owner_user_id"])[0]
    assert saved["status"] == "assigned"
    assert saved["attempts"] == 0
