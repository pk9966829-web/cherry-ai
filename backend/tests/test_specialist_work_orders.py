from datetime import datetime, timedelta, timezone

import pytest

from specialist_work_orders import (
    SpecialistWorkOrderStore,
    WorkOrderValidationError,
    create_work_order,
    validate_work_order,
    validate_work_result,
)


NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)


def _parent_task_data():
    return {
        "task_id": "task-123",
        "owner_user_id": "account-abc",
        "steps": [
            {"capability": "device.volume.set", "target_platform": "desktop"},
            {"capability": "device.app.launch", "target_platform": "desktop"},
        ],
    }


@pytest.fixture
def parent_task():
    return _parent_task_data()


def make_order(parent_task, **overrides):
    args = {
        "specialist": "software_engineer",
        "requested_capabilities": ["device.volume.set"],
        "deliverables": ["implementation notes", "test report"],
        "expires_at": (NOW + timedelta(minutes=10)).isoformat(),
        "now": NOW,
    }
    args.update(overrides)
    return create_work_order(parent_task, **args)


def valid_result(order):
    return {
        "work_order_id": order["work_order_id"],
        "task_id": order["task_id"],
        "account_id": order["account_id"],
        "attempt": 1,
        "status": "completed",
        "summary": "Completed the assigned analysis.",
        "deliverables": {"test report": "Tests proposed; not executed."},
        "proposed_actions": [{
            "capability": "device.volume.set",
            "target_platform": "desktop",
            "arguments": {"volume": 25},
        }],
    }


def test_create_and_validate_account_bound_work_order(parent_task):
    order = make_order(parent_task)
    assert validate_work_order(order, task=parent_task, now=NOW) == order
    assert order["account_id"] == parent_task["owner_user_id"]
    assert order["execution_policy"] == "propose-through-agent-runtime-only"


def test_refuses_unbound_parent_task():
    task = {"task_id": "task-123", "owner_user_id": None, "steps": [{"capability": "device.volume.set"}]}
    with pytest.raises(WorkOrderValidationError, match="account-bound"):
        make_order(task)


def test_refuses_unknown_specialist_role(parent_task):
    with pytest.raises(WorkOrderValidationError, match="role"):
        make_order(parent_task, specialist="root_operator")


def test_refuses_capability_escalation(parent_task):
    with pytest.raises(WorkOrderValidationError, match="cannot exceed"):
        make_order(parent_task, requested_capabilities=["device.pc.shutdown"])


@pytest.mark.parametrize("expiry", [
    (NOW - timedelta(seconds=1)).isoformat(),
    (NOW + timedelta(minutes=31)).isoformat(),
    "2026-12-17T12:10:00",
    "not-a-date",
])
def test_rejects_expired_or_unbounded_lease(parent_task, expiry):
    with pytest.raises(WorkOrderValidationError):
        make_order(parent_task, expires_at=expiry)


@pytest.mark.parametrize("field,value", [
    ("max_steps", 0), ("max_steps", 6), ("max_steps", True),
    ("max_attempts", 0), ("max_attempts", 3), ("max_attempts", True),
])
def test_rejects_invalid_execution_limits(parent_task, field, value):
    with pytest.raises(WorkOrderValidationError):
        make_order(parent_task, **{field: value})


def test_rejects_cross_account_or_cross_task_replay(parent_task):
    order = make_order(parent_task)
    other_task = {**parent_task, "owner_user_id": "different-account"}
    with pytest.raises(WorkOrderValidationError, match="does not belong"):
        validate_work_order(order, task=other_task, now=NOW)


def test_rejects_tampered_or_expired_order(parent_task):
    order = make_order(parent_task)
    tampered = {**order, "allowed_capabilities": ["device.pc.shutdown"]}
    with pytest.raises(WorkOrderValidationError, match="exceeds"):
        validate_work_order(tampered, task=parent_task, now=NOW)
    with pytest.raises(WorkOrderValidationError, match="expired"):
        validate_work_order(order, task=parent_task, now=NOW + timedelta(minutes=11))


def test_rejects_unknown_fields(parent_task):
    order = {**make_order(parent_task), "shell_access": True}
    with pytest.raises(WorkOrderValidationError, match="schema"):
        validate_work_order(order, task=parent_task, now=NOW)


def test_valid_result_is_explicitly_non_executable(parent_task):
    order = make_order(parent_task)
    result = validate_work_result(valid_result(order), order=order, task=parent_task, now=NOW)
    assert result["proposed_actions_untrusted"] is True
    assert result["execution_authority"] == "none"
    assert result["requires_parent_runtime_revalidation"] is True


def test_rejects_cross_account_result_replay(parent_task):
    order = make_order(parent_task)
    result = {**valid_result(order), "account_id": "other-account"}
    with pytest.raises(WorkOrderValidationError, match="not bound"):
        validate_work_result(result, order=order, task=parent_task, now=NOW)


def test_rejects_action_outside_work_order_capabilities(parent_task):
    order = make_order(parent_task)
    result = valid_result(order)
    result["proposed_actions"][0]["capability"] = "device.app.launch"
    with pytest.raises(WorkOrderValidationError, match="outside"):
        validate_work_result(result, order=order, task=parent_task, now=NOW)


def test_rejects_action_with_wrong_platform(parent_task):
    order = make_order(parent_task)
    result = valid_result(order)
    result["proposed_actions"][0]["target_platform"] = "browser"
    with pytest.raises(WorkOrderValidationError, match="outside"):
        validate_work_result(result, order=order, task=parent_task, now=NOW)


def test_rejects_too_many_actions_and_attempts(parent_task):
    order = make_order(parent_task, max_steps=1, max_attempts=1)
    result = valid_result(order)
    result["proposed_actions"] *= 2
    with pytest.raises(WorkOrderValidationError, match="too many actions"):
        validate_work_result(result, order=order, task=parent_task, now=NOW)
    result = valid_result(order)
    result["attempt"] = 2
    with pytest.raises(WorkOrderValidationError, match="attempt count"):
        validate_work_result(result, order=order, task=parent_task, now=NOW)


def test_rejects_undeclared_or_oversized_deliverables(parent_task):
    order = make_order(parent_task)
    result = valid_result(order)
    result["deliverables"] = {"secret dump": "unexpected"}
    with pytest.raises(WorkOrderValidationError, match="undeclared"):
        validate_work_result(result, order=order, task=parent_task, now=NOW)
    result = valid_result(order)
    result["summary"] = "x" * 6001
    with pytest.raises(WorkOrderValidationError, match="6000"):
        validate_work_result(result, order=order, task=parent_task, now=NOW)


def test_rejects_malformed_or_non_json_action_arguments(parent_task):
    order = make_order(parent_task)
    result = valid_result(order)
    result["proposed_actions"][0]["arguments"] = {"bad": object()}
    with pytest.raises(WorkOrderValidationError, match="JSON-safe"):
        validate_work_result(result, order=order, task=parent_task, now=NOW)


def test_rejects_result_after_work_order_expiry(parent_task):
    order = make_order(parent_task)
    with pytest.raises(WorkOrderValidationError, match="expired"):
        validate_work_result(
            valid_result(order), order=order, task=parent_task,
            now=NOW + timedelta(minutes=11),
        )


def test_rejects_capability_on_platform_not_granted_by_parent(parent_task):
    order = make_order(parent_task)
    result = valid_result(order)
    # volume.set supports Android generally, but this parent task granted desktop only.
    result["proposed_actions"][0]["target_platform"] = "android"
    with pytest.raises(WorkOrderValidationError, match="outside"):
        validate_work_result(result, order=order, task=parent_task, now=NOW)


def test_durable_queue_assigns_claims_and_persists_results(parent_task, tmp_path):
    from specialist_work_orders import SpecialistWorkOrderStore

    store = SpecialistWorkOrderStore(str(tmp_path / "agent.sqlite3"))
    order = make_order(parent_task, max_attempts=2)
    assigned = store.assign(order, task=parent_task, now=NOW)
    assert assigned["status"] == "assigned"
    assert store.get_order(order["work_order_id"])["task_id"] == parent_task["task_id"]

    claimed = store.claim(
        order["work_order_id"], specialist="software_engineer",
        worker_id="worker-one", task=parent_task, lease_seconds=60, now=NOW,
    )
    assert claimed["status"] == "claimed"
    assert claimed["attempts"] == 1

    result = store.submit_result(
        order["work_order_id"], worker_id="worker-one",
        result=valid_result(order), task=parent_task,
        now=NOW + timedelta(seconds=10),
    )
    assert result["status"] == "completed"
    assert result["result"]["execution_authority"] == "none"
    listed = store.list_for_task(parent_task["task_id"], account_id="account-abc")
    assert listed[0]["status"] == "completed"
    assert listed[0]["result"]["summary"] == "Completed the assigned analysis."
    assert listed[0]["result"]["execution_authority"] == "none"
    assert store.list_for_task(parent_task["task_id"], account_id="other-account") == []


def test_durable_queue_rejects_wrong_role_and_concurrent_claim(parent_task, tmp_path):
    from specialist_work_orders import SpecialistWorkOrderStore

    store = SpecialistWorkOrderStore(str(tmp_path / "agent.sqlite3"))
    order = make_order(parent_task, max_attempts=2)
    store.assign(order, task=parent_task, now=NOW)
    with pytest.raises(WorkOrderValidationError, match="different specialist"):
        store.claim(order["work_order_id"], specialist="researcher", worker_id="worker-one", task=parent_task, now=NOW)
    store.claim(order["work_order_id"], specialist="software_engineer", worker_id="worker-one", task=parent_task, now=NOW)
    with pytest.raises(WorkOrderValidationError, match="active worker"):
        store.claim(order["work_order_id"], specialist="software_engineer", worker_id="worker-two", task=parent_task, now=NOW)


@pytest.mark.parametrize("parent_state", ["completed", "failed", "cancelled", "skipped"])
def test_claim_rechecks_live_parent_and_cancels_terminal_work(parent_task, tmp_path, parent_state):
    import sqlite3
    from specialist_work_orders import SpecialistWorkOrderStore

    database = tmp_path / f"parent-{parent_state}.sqlite3"
    store = SpecialistWorkOrderStore(str(database))
    order = make_order(parent_task, max_attempts=2)
    store.assign(order, task=parent_task, now=NOW)
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE agent_tasks (task_id TEXT PRIMARY KEY, owner_user_id TEXT, state TEXT)")
        db.execute("INSERT INTO agent_tasks VALUES (?, ?, ?)",
                   (parent_task["task_id"], parent_task["owner_user_id"], parent_state))

    with pytest.raises(WorkOrderValidationError, match="live parent task"):
        store.claim(order["work_order_id"], specialist="software_engineer",
                    worker_id="worker-one", task=parent_task, now=NOW)
    saved = store.get_order(order["work_order_id"])
    assert saved["status"] == "cancelled"


def test_claim_allows_matching_live_parent_account(parent_task, tmp_path):
    import sqlite3
    from specialist_work_orders import SpecialistWorkOrderStore

    database = tmp_path / "parent-live.sqlite3"
    store = SpecialistWorkOrderStore(str(database))
    order = make_order(parent_task)
    store.assign(order, task=parent_task, now=NOW)
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE agent_tasks (task_id TEXT PRIMARY KEY, owner_user_id TEXT, state TEXT)")
        db.execute("INSERT INTO agent_tasks VALUES (?, ?, ?)",
                   (parent_task["task_id"], parent_task["owner_user_id"], "running"))

    claimed = store.claim(order["work_order_id"], specialist="software_engineer",
                          worker_id="worker-one", task=parent_task, now=NOW)
    assert claimed["status"] == "claimed"
    assert claimed["attempts"] == 1


@pytest.mark.parametrize("parent_row", [None, ("task-123", "different-account", "running")])
def test_claim_rejects_missing_or_cross_account_live_parent(parent_task, tmp_path, parent_row):
    import sqlite3
    from specialist_work_orders import SpecialistWorkOrderStore

    database = tmp_path / "parent-mismatch.sqlite3"
    store = SpecialistWorkOrderStore(str(database))
    order = make_order(parent_task)
    store.assign(order, task=parent_task, now=NOW)
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE agent_tasks (task_id TEXT PRIMARY KEY, owner_user_id TEXT, state TEXT)")
        if parent_row is not None:
            db.execute("INSERT INTO agent_tasks VALUES (?, ?, ?)", parent_row)

    with pytest.raises(WorkOrderValidationError, match="live parent task"):
        store.claim(order["work_order_id"], specialist="software_engineer",
                    worker_id="worker-one", task=parent_task, now=NOW)
    assert store.get_order(order["work_order_id"])["status"] == "cancelled"


def test_durable_queue_reclaims_expired_lease_with_bounded_attempts(parent_task, tmp_path):
    from specialist_work_orders import SpecialistWorkOrderStore

    store = SpecialistWorkOrderStore(str(tmp_path / "agent.sqlite3"))
    order = make_order(parent_task, max_attempts=2)
    store.assign(order, task=parent_task, now=NOW)
    store.claim(order["work_order_id"], specialist="software_engineer", worker_id="worker-one", task=parent_task, lease_seconds=30, now=NOW)
    reclaimed = store.claim(
        order["work_order_id"], specialist="software_engineer",
        worker_id="worker-two", task=parent_task, lease_seconds=30,
        now=NOW + timedelta(seconds=31),
    )
    assert reclaimed["claimed_by"] == "worker-two"
    assert reclaimed["attempts"] == 2
    with pytest.raises(WorkOrderValidationError, match="exhausted"):
        store.claim(
            order["work_order_id"], specialist="software_engineer",
            worker_id="worker-three", task=parent_task,
            now=NOW + timedelta(seconds=62),
        )


def test_durable_queue_rejects_result_from_non_claiming_worker(parent_task, tmp_path):
    from specialist_work_orders import SpecialistWorkOrderStore

    store = SpecialistWorkOrderStore(str(tmp_path / "agent.sqlite3"))
    order = make_order(parent_task)
    store.assign(order, task=parent_task, now=NOW)
    store.claim(order["work_order_id"], specialist="software_engineer", worker_id="worker-one", task=parent_task, now=NOW)
    with pytest.raises(WorkOrderValidationError, match="Only the active worker"):
        store.submit_result(
            order["work_order_id"], worker_id="worker-two",
            result=valid_result(order), task=parent_task, now=NOW,
        )


def test_durable_queue_rejects_result_after_lease_expiry(parent_task, tmp_path):
    from specialist_work_orders import SpecialistWorkOrderStore

    store = SpecialistWorkOrderStore(str(tmp_path / "agent.sqlite3"))
    order = make_order(parent_task)
    store.assign(order, task=parent_task, now=NOW)
    store.claim(order["work_order_id"], specialist="software_engineer", worker_id="worker-one", task=parent_task, lease_seconds=30, now=NOW)
    with pytest.raises(WorkOrderValidationError, match="lease has expired"):
        store.submit_result(
            order["work_order_id"], worker_id="worker-one",
            result=valid_result(order), task=parent_task,
            now=NOW + timedelta(seconds=31),
        )


def test_authenticated_api_routes_assign_claim_and_submit_work_order(monkeypatch, tmp_path):
    import agent_api
    from specialist_work_orders import SpecialistWorkOrderStore

    task = {
        "task_id": "task-api-1",
        "owner_user_id": "account-api-1",
        "state": "ready",
        "steps": [{"step_id": "step-1", "capability": "device.volume.set", "target_platform": "desktop"}],
    }
    store = SpecialistWorkOrderStore(str(tmp_path / "agent.sqlite3"))
    monkeypatch.setattr(agent_api, "_authorize", lambda _authorization: None)
    monkeypatch.setattr(agent_api, "_authorize_specialist", lambda _specialist, _authorization: None)
    monkeypatch.setattr(agent_api, "specialist_work_orders", store)
    monkeypatch.setattr(agent_api, "_runtime_call", lambda callback, *_a, **_k: task)
    expires = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    request = agent_api.SpecialistWorkOrderCreateRequest(
        specialist="software_engineer",
        requested_capabilities=["device.volume.set"],
        deliverables=["test report"],
        expires_at=expires,
    )
    created = agent_api.create_specialist_work_order("task-api-1", request, authorization="Bearer service-token")
    order = created["work_order"]
    assert order["status"] == "assigned"

    claim = agent_api.SpecialistWorkOrderClaimRequest(
        specialist="software_engineer", worker_id="api-worker",
    )
    claimed = agent_api.claim_specialist_work_order(
        order["work_order_id"], claim, authorization="Bearer service-token",
    )
    assert claimed["work_order"]["status"] == "claimed"

    result_request = agent_api.SpecialistWorkOrderResultRequest(
        worker_id="api-worker",
        result={
            "work_order_id": order["work_order_id"],
            "task_id": "task-api-1",
            "account_id": "account-api-1",
            "attempt": 1,
            "status": "completed",
            "summary": "Completed delegated review.",
            "deliverables": {"test report": "No device action was executed."},
            "proposed_actions": [],
        },
    )
    submitted = agent_api.submit_specialist_work_order_result(
        order["work_order_id"], result_request, authorization="Bearer service-token",
    )
    assert submitted["work_order"]["status"] == "completed"

    parent_view = agent_api.list_specialist_work_orders(
        "task-api-1", authorization="Bearer service-token",
    )
    assert len(parent_view["work_orders"]) == 1
    stored = parent_view["work_orders"][0]
    assert stored["account_id"] == "account-api-1"
    assert stored["result"]["summary"] == "Completed delegated review."
    assert stored["result"]["proposed_actions_untrusted"] is True
    assert stored["result"]["execution_authority"] == "none"


def test_specialist_api_refuses_accountless_parent_task(monkeypatch):
    import agent_api

    task = {
        "task_id": "legacy-task",
        "owner_user_id": None,
        "state": "ready",
        "steps": [{"step_id": "step-1", "capability": "device.volume.set", "target_platform": "desktop"}],
    }
    monkeypatch.setattr(agent_api, "_authorize", lambda _authorization: None)
    monkeypatch.setattr(agent_api, "_runtime_call", lambda *_a, **_k: task)
    expires = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    request = agent_api.SpecialistWorkOrderCreateRequest(
        specialist="software_engineer",
        requested_capabilities=["device.volume.set"],
        deliverables=["test report"],
        expires_at=expires,
    )
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as error:
        agent_api.create_specialist_work_order("legacy-task", request, authorization="Bearer service-token")
    assert error.value.status_code == 403


def test_specialist_worker_auth_uses_role_specific_secret(monkeypatch):
    import agent_api
    from fastapi import HTTPException

    monkeypatch.setenv("VOSI_SPECIALIST_TOKEN_RESEARCHER", "researcher-secret")
    agent_api._authorize_specialist("researcher", "Bearer researcher-secret")
    with pytest.raises(HTTPException) as error:
        agent_api._authorize_specialist("researcher", "Bearer general-agent-secret")
    assert error.value.status_code == 401
    with pytest.raises(HTTPException) as error:
        agent_api._authorize_specialist("root_operator", "Bearer researcher-secret")
    assert error.value.status_code == 403


def test_unconfigured_specialist_worker_role_is_disabled(monkeypatch):
    import agent_api
    from fastapi import HTTPException

    monkeypatch.delenv("VOSI_SPECIALIST_TOKEN_WRITER", raising=False)
    with pytest.raises(HTTPException) as error:
        agent_api._authorize_specialist("writer", "Bearer any-token")
    assert error.value.status_code == 503


def test_durable_queue_rejects_stale_result_from_prior_claim_generation(parent_task, tmp_path):
    from specialist_work_orders import SpecialistWorkOrderStore

    store = SpecialistWorkOrderStore(str(tmp_path / "agent.sqlite3"))
    order = make_order(parent_task, max_attempts=2)
    store.assign(order, task=parent_task, now=NOW)
    store.claim(order["work_order_id"], specialist="software_engineer", worker_id="same-worker", task=parent_task, lease_seconds=30, now=NOW)
    store.claim(
        order["work_order_id"], specialist="software_engineer",
        worker_id="same-worker", task=parent_task, lease_seconds=30,
        now=NOW + timedelta(seconds=31),
    )
    with pytest.raises(WorkOrderValidationError, match="attempt does not match"):
        store.submit_result(
            order["work_order_id"], worker_id="same-worker",
            result=valid_result(order), task=parent_task,
            now=NOW + timedelta(seconds=32),
        )


def test_expired_claim_recovery_requeues_then_terminalizes_exhausted_order(parent_task, tmp_path):
    from specialist_work_orders import SpecialistWorkOrderStore

    store = SpecialistWorkOrderStore(str(tmp_path / "agent.sqlite3"))
    order = make_order(parent_task, max_attempts=2)
    store.assign(order, task=parent_task, now=NOW)

    store.claim(
        order["work_order_id"], specialist="software_engineer",
        worker_id="worker-one", task=parent_task, lease_seconds=30, now=NOW,
    )
    first = store.recover_expired_claims(
        "task-123", account_id=parent_task["owner_user_id"],
        now=NOW + timedelta(seconds=31),
    )
    assert first == {"requeued": 1, "exhausted": 0}
    listed = store.list_for_task("task-123", account_id=parent_task["owner_user_id"])
    assert listed[0]["status"] == "assigned"

    store.claim(
        order["work_order_id"], specialist="software_engineer",
        worker_id="worker-two", task=parent_task, lease_seconds=30,
        now=NOW + timedelta(seconds=32),
    )
    second = store.recover_expired_claims(
        "task-123", account_id=parent_task["owner_user_id"],
        now=NOW + timedelta(seconds=63),
    )
    assert second == {"requeued": 0, "exhausted": 1}
    failed = store.list_for_task("task-123", account_id=parent_task["owner_user_id"])[0]
    assert failed["status"] == "failed"
    assert failed["result"]["status"] == "failed"
    assert failed["result"]["execution_authority"] == "none"
    assert failed["result"]["proposed_actions_untrusted"] is True


def test_expired_claim_recovery_is_account_scoped(parent_task, tmp_path):
    from specialist_work_orders import SpecialistWorkOrderStore

    store = SpecialistWorkOrderStore(str(tmp_path / "agent.sqlite3"))
    order = make_order(parent_task, max_attempts=2)
    store.assign(order, task=parent_task, now=NOW)
    store.claim(
        order["work_order_id"], specialist="software_engineer",
        worker_id="worker-one", task=parent_task, lease_seconds=30, now=NOW,
    )
    result = store.recover_expired_claims(
        "task-123", account_id="different-account",
        now=NOW + timedelta(seconds=31),
    )
    assert result == {"requeued": 0, "exhausted": 0}
    listed = store.list_for_task("task-123", account_id=parent_task["owner_user_id"])
    assert listed[0]["status"] == "claimed"


def test_pending_task_scopes_are_bounded_and_account_scoped(parent_task, tmp_path):
    from specialist_work_orders import SpecialistWorkOrderStore

    store = SpecialistWorkOrderStore(str(tmp_path / "agent.sqlite3"))
    first = make_order(parent_task)
    store.assign(first, task=parent_task, now=NOW)
    assert store.list_pending_task_scopes(limit=1) == [{
        "task_id": parent_task["task_id"],
        "account_id": parent_task["owner_user_id"],
    }]
    store.claim(
        first["work_order_id"], specialist="software_engineer",
        worker_id="worker-one", task=parent_task, lease_seconds=30, now=NOW,
    )
    # Active claims remain discoverable so the supervisor can recover them
    # after lease expiry; terminal results leave the polling index.
    assert len(store.list_pending_task_scopes(limit=10)) == 1
    result = valid_result(first)
    store.submit_result(
        first["work_order_id"], worker_id="worker-one",
        result=result, task=parent_task, now=NOW + timedelta(seconds=1),
    )
    assert store.list_pending_task_scopes(limit=10) == []



def test_submit_result_checks_live_parent_state_inside_same_database_transaction(tmp_path):
    import json
    import sqlite3
    import pytest
    from specialist_work_orders import SpecialistWorkOrderStore, WorkOrderValidationError

    task = {
        "task_id": "task-123", "owner_user_id": "account-abc",
        "goal": "Set desktop volume", "state": "ready",
        "steps": [
            {"capability": "device.volume.set", "target_platform": "desktop"},
            {"capability": "device.app.launch", "target_platform": "desktop"},
        ],
    }
    order = make_order(task, max_attempts=2)
    database = str(tmp_path / "agent.sqlite3")
    store = SpecialistWorkOrderStore(database)
    store.assign(order, task=task, now=NOW)
    claim = store.claim(
        order["work_order_id"], specialist=order["specialist"], worker_id="worker-one",
        task=task, now=NOW,
    )
    # Simulate the real AgentRuntime table in the same SQLite database. The
    # result writer must consult this committed state, not its stale task dict.
    with sqlite3.connect(database) as db:
        db.execute(
            "CREATE TABLE agent_tasks (task_id TEXT PRIMARY KEY, owner_user_id TEXT, state TEXT)"
        )
        db.execute(
            "INSERT INTO agent_tasks(task_id, owner_user_id, state) VALUES (?, ?, ?)",
            (task["task_id"], task["owner_user_id"], "cancelled"),
        )
        db.commit()

    result = {
        "work_order_id": order["work_order_id"], "task_id": task["task_id"],
        "account_id": task["owner_user_id"], "attempt": claim["attempts"],
        "status": "completed", "summary": "Late result from stale worker.",
        "deliverables": {"test report": "No action executed."}, "proposed_actions": [],
    }
    with pytest.raises(WorkOrderValidationError, match="Parent task"):
        store.submit_result(
            order["work_order_id"], worker_id="worker-one", result=result,
            task=task, now=NOW,
        )
    stored = store.list_for_task(task["task_id"], account_id=task["owner_user_id"])[0]
    assert stored["status"] == "claimed"
    assert stored["result"] is None


@pytest.mark.parametrize("terminal_state", ["completed", "failed", "cancelled", "skipped"])
def test_all_terminal_parent_states_reject_new_and_existing_work_orders(parent_task, terminal_state):
    active_order = make_order(parent_task)
    terminal_task = {**parent_task, "state": terminal_state}
    with pytest.raises(WorkOrderValidationError, match="Terminal parent"):
        validate_work_order(active_order, task=terminal_task, now=NOW)
    with pytest.raises(WorkOrderValidationError, match="Terminal parent"):
        make_order(terminal_task)


def test_concurrent_independent_stores_allow_exactly_one_claim(parent_task, tmp_path):
    """SQLite must arbitrate claims across separate store instances/threads."""
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from specialist_work_orders import SpecialistWorkOrderStore, WorkOrderValidationError

    database = str(tmp_path / "concurrent-claims.sqlite3")
    setup_store = SpecialistWorkOrderStore(database)
    order = make_order(parent_task, max_attempts=2)
    setup_store.assign(order, task=parent_task, now=NOW)
    stores = [SpecialistWorkOrderStore(database), SpecialistWorkOrderStore(database)]
    gate = threading.Barrier(2)

    def attempt(index):
        gate.wait(timeout=5)
        try:
            return stores[index].claim(
                order["work_order_id"], specialist="software_engineer",
                worker_id=f"concurrent-worker-{index}", task=parent_task,
                lease_seconds=60, now=NOW,
            )
        except WorkOrderValidationError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(attempt, range(2)))

    winners = [item for item in outcomes if item is not None]
    assert len(winners) == 1
    assert winners[0]["attempts"] == 1
    saved = setup_store.list_for_task(
        parent_task["task_id"], account_id=parent_task["owner_user_id"],
    )[0]
    assert saved["status"] == "claimed"
    assert saved["attempts"] == 1


def test_expired_worker_cannot_submit_or_fail_a_new_workers_claim(parent_task, tmp_path):
    """A late provider response must not mutate a newer lease generation."""
    from specialist_work_orders import SpecialistWorkOrderStore
    store = SpecialistWorkOrderStore(str(tmp_path / "stale-worker.sqlite3"))
    order = make_order(parent_task, max_attempts=2)
    store.assign(order, task=parent_task, now=NOW)
    first = store.claim(
        order["work_order_id"], specialist="software_engineer",
        worker_id="slow-worker", task=parent_task, lease_seconds=30, now=NOW,
    )
    second = store.claim(
        order["work_order_id"], specialist="software_engineer",
        worker_id="replacement-worker", task=parent_task, lease_seconds=60,
        now=NOW + timedelta(seconds=31),
    )
    assert first["attempts"] == 1
    assert second["attempts"] == 2

    stale_result = valid_result(order)
    stale_result["attempt"] = first["attempts"]
    with pytest.raises(WorkOrderValidationError, match="active worker"):
        store.submit_result(
            order["work_order_id"], worker_id="slow-worker",
            result=stale_result, task=parent_task,
            now=NOW + timedelta(seconds=32),
        )
    with pytest.raises(WorkOrderValidationError, match="active claim generation"):
        store.fail_claim(
            order["work_order_id"], worker_id="slow-worker",
            attempt=first["attempts"], now=NOW + timedelta(seconds=32),
        )

    current = store.list_for_task(
        parent_task["task_id"], account_id=parent_task["owner_user_id"],
    )[0]
    assert current["status"] == "claimed"
    assert current["claimed_by"] == "replacement-worker"
    assert current["attempts"] == 2
    assert current["result"] is None


def test_expired_worker_cannot_overwrite_recovered_and_reclaimed_order(parent_task, tmp_path):
    """Recovery followed by a new claim fences off the expired worker permanently."""
    from specialist_work_orders import SpecialistWorkOrderStore
    store = SpecialistWorkOrderStore(str(tmp_path / "recovered-stale-worker.sqlite3"))
    order = make_order(parent_task, max_attempts=2)
    store.assign(order, task=parent_task, now=NOW)
    store.claim(
        order["work_order_id"], specialist="software_engineer",
        worker_id="original-worker", task=parent_task, lease_seconds=30, now=NOW,
    )
    recovered = store.recover_expired_claims(
        parent_task["task_id"], account_id=parent_task["owner_user_id"],
        now=NOW + timedelta(seconds=31),
    )
    assert recovered == {"requeued": 1, "exhausted": 0}
    replacement = store.claim(
        order["work_order_id"], specialist="software_engineer",
        worker_id="replacement-worker", task=parent_task, lease_seconds=60,
        now=NOW + timedelta(seconds=32),
    )
    assert replacement["attempts"] == 2

    stale = valid_result(order)
    stale["attempt"] = 1
    with pytest.raises(WorkOrderValidationError, match="active worker"):
        store.submit_result(
            order["work_order_id"], worker_id="original-worker",
            result=stale, task=parent_task, now=NOW + timedelta(seconds=33),
        )
    current = store.list_for_task(
        parent_task["task_id"], account_id=parent_task["owner_user_id"],
    )[0]
    assert current["claimed_by"] == "replacement-worker"
    assert current["attempts"] == replacement["attempts"]
    assert current["result"] is None


def test_active_claim_can_renew_lease_without_changing_generation(parent_task, tmp_path):
    from specialist_work_orders import SpecialistWorkOrderStore
    store = SpecialistWorkOrderStore(str(tmp_path / "renew-active.sqlite3"))
    order = make_order(parent_task, max_attempts=2)
    store.assign(order, task=parent_task, now=NOW)
    claim = store.claim(
        order["work_order_id"], specialist="software_engineer",
        worker_id="worker-one", task=parent_task, lease_seconds=30, now=NOW,
    )
    renewed = store.renew_claim(
        order["work_order_id"], worker_id="worker-one",
        attempt=claim["attempts"], lease_seconds=90, now=NOW + timedelta(seconds=10),
    )
    assert renewed["attempt"] == claim["attempts"] == 1
    assert renewed["lease_until"] == (NOW + timedelta(seconds=100)).isoformat()
    saved = store.list_for_task(parent_task["task_id"], account_id=parent_task["owner_user_id"])[0]
    assert saved["claimed_by"] == "worker-one"
    assert saved["attempts"] == 1
    assert saved["lease_until"] == renewed["lease_until"]


def test_expired_or_replaced_claim_cannot_be_renewed(parent_task, tmp_path):
    from specialist_work_orders import SpecialistWorkOrderStore
    store = SpecialistWorkOrderStore(str(tmp_path / "renew-fencing.sqlite3"))
    order = make_order(parent_task, max_attempts=2)
    store.assign(order, task=parent_task, now=NOW)
    first = store.claim(
        order["work_order_id"], specialist="software_engineer",
        worker_id="slow-worker", task=parent_task, lease_seconds=30, now=NOW,
    )
    with pytest.raises(WorkOrderValidationError, match="Expired"):
        store.renew_claim(
            order["work_order_id"], worker_id="slow-worker",
            attempt=first["attempts"], lease_seconds=60, now=NOW + timedelta(seconds=31),
        )
    replacement = store.claim(
        order["work_order_id"], specialist="software_engineer",
        worker_id="replacement-worker", task=parent_task, lease_seconds=60,
        now=NOW + timedelta(seconds=31),
    )
    with pytest.raises(WorkOrderValidationError, match="active claim generation"):
        store.renew_claim(
            order["work_order_id"], worker_id="slow-worker",
            attempt=first["attempts"], lease_seconds=120, now=NOW + timedelta(seconds=32),
        )
    saved = store.list_for_task(parent_task["task_id"], account_id=parent_task["owner_user_id"])[0]
    assert saved["claimed_by"] == "replacement-worker"
    assert saved["attempts"] == replacement["attempts"] == 2


def test_renewal_never_extends_beyond_work_order_expiry(parent_task, tmp_path):
    from specialist_work_orders import SpecialistWorkOrderStore
    store = SpecialistWorkOrderStore(str(tmp_path / "renew-order-expiry.sqlite3"))
    order = make_order(
        parent_task, max_attempts=2,
        expires_at=(NOW + timedelta(minutes=2)).isoformat(),
    )
    store.assign(order, task=parent_task, now=NOW)
    claim = store.claim(
        order["work_order_id"], specialist="software_engineer",
        worker_id="worker-one", task=parent_task, lease_seconds=30, now=NOW,
    )
    expiry = datetime.fromisoformat(order["expires_at"])
    renewed = store.renew_claim(
        order["work_order_id"], worker_id="worker-one",
        attempt=claim["attempts"], lease_seconds=300, now=NOW + timedelta(seconds=10),
    )
    assert renewed["lease_until"] == expiry.isoformat()
    with pytest.raises(WorkOrderValidationError, match="Expired"):
        store.renew_claim(
            order["work_order_id"], worker_id="worker-one",
            attempt=claim["attempts"], lease_seconds=60, now=expiry,
        )


def test_terminal_parent_cannot_renew_active_specialist_claim(parent_task, tmp_path):
    import sqlite3
    from specialist_work_orders import SpecialistWorkOrderStore

    database = str(tmp_path / "renew-terminal-parent.sqlite3")
    store = SpecialistWorkOrderStore(database)
    with sqlite3.connect(database) as db:
        db.execute(
            "CREATE TABLE agent_tasks (task_id TEXT PRIMARY KEY, owner_user_id TEXT, state TEXT)"
        )
        db.execute(
            "INSERT INTO agent_tasks (task_id, owner_user_id, state) VALUES (?, ?, ?)",
            (parent_task["task_id"], parent_task["owner_user_id"], "running"),
        )
    order = make_order(parent_task, max_attempts=2)
    store.assign(order, task=parent_task, now=NOW)
    claim = store.claim(
        order["work_order_id"], specialist="software_engineer",
        worker_id="worker-one", task=parent_task, lease_seconds=60, now=NOW,
    )
    with sqlite3.connect(database) as db:
        db.execute("UPDATE agent_tasks SET state='completed' WHERE task_id=?", (parent_task["task_id"],))
    with pytest.raises(WorkOrderValidationError, match="terminal"):
        store.renew_claim(
            order["work_order_id"], worker_id="worker-one",
            attempt=claim["attempts"], lease_seconds=60, now=NOW + timedelta(seconds=1),
        )
    saved = store.list_for_task(parent_task["task_id"], account_id=parent_task["owner_user_id"])[0]
    assert saved["status"] == "claimed"
    assert saved["claimed_by"] == "worker-one"


def test_initial_claim_lease_never_exceeds_work_order_expiry(parent_task, tmp_path):
    from specialist_work_orders import SpecialistWorkOrderStore

    store = SpecialistWorkOrderStore(str(tmp_path / "initial-lease-cap.sqlite3"))
    expiry = NOW + timedelta(minutes=2)
    order = make_order(
        parent_task, max_attempts=2, expires_at=expiry.isoformat(),
    )
    store.assign(order, task=parent_task, now=NOW)
    claim = store.claim(
        order["work_order_id"], specialist="software_engineer",
        worker_id="worker-one", task=parent_task, lease_seconds=300, now=NOW,
    )
    assert claim["lease_until"] == expiry.isoformat()


def test_recovery_terminalizes_expired_assigned_and_claimed_orders(parent_task, tmp_path):
    from specialist_work_orders import SpecialistWorkOrderStore

    store = SpecialistWorkOrderStore(str(tmp_path / "expired-orders.sqlite3"))
    expiry = NOW + timedelta(seconds=20)
    assigned = make_order(parent_task, expires_at=expiry.isoformat(), max_attempts=2)
    claimed = make_order(parent_task, expires_at=expiry.isoformat(), max_attempts=2)
    store.assign(assigned, task=parent_task, now=NOW)
    store.assign(claimed, task=parent_task, now=NOW)
    store.claim(
        claimed["work_order_id"], specialist="software_engineer",
        worker_id="worker-expiring", task=parent_task, lease_seconds=120, now=NOW,
    )

    recovered = store.recover_expired_claims(
        parent_task["task_id"], account_id=parent_task["owner_user_id"],
        now=NOW + timedelta(seconds=21),
    )

    assert recovered == {"requeued": 0, "exhausted": 2}
    rows = store.list_for_task(parent_task["task_id"], account_id=parent_task["owner_user_id"])
    assert {item["status"] for item in rows} == {"failed"}
    assert {item["result"]["failure_code"] for item in rows} == {"WORK_ORDER_EXPIRED"}
    assert all(item["result"]["execution_authority"] == "none" for item in rows)
    assert store.list_pending_task_scopes(limit=10) == []


def _install_parent_state_table(store, parent_task, state):
    import sqlite3

    with sqlite3.connect(store.database_path) as db:
        db.execute(
            "CREATE TABLE agent_tasks (task_id TEXT PRIMARY KEY, owner_user_id TEXT, state TEXT)"
        )
        db.execute(
            "INSERT INTO agent_tasks (task_id, owner_user_id, state) VALUES (?, ?, ?)",
            (parent_task["task_id"], parent_task["owner_user_id"], state),
        )


def test_failed_worker_cannot_requeue_work_after_parent_task_is_terminal(parent_task, tmp_path):
    from specialist_work_orders import SpecialistWorkOrderStore

    store = SpecialistWorkOrderStore(str(tmp_path / "terminal-fail-claim.sqlite3"))
    order = make_order(parent_task, max_attempts=2)
    store.assign(order, task=parent_task, now=NOW)
    store.claim(
        order["work_order_id"], specialist="software_engineer",
        worker_id="worker-terminal", task=parent_task, lease_seconds=60, now=NOW,
    )
    _install_parent_state_table(store, parent_task, "cancelled")

    result = store.fail_claim(
        order["work_order_id"], worker_id="worker-terminal", attempt=1, now=NOW,
    )

    assert result["status"] == "cancelled"
    assert result["error_code"] == "PARENT_TASK_TERMINAL"
    rows = store.list_for_task(parent_task["task_id"], account_id=parent_task["owner_user_id"])
    assert rows[0]["status"] == "cancelled"
    assert store.list_pending_task_scopes(limit=10) == []


def test_recovery_cancels_assigned_and_claimed_work_for_terminal_parent(parent_task, tmp_path):
    from specialist_work_orders import SpecialistWorkOrderStore

    store = SpecialistWorkOrderStore(str(tmp_path / "terminal-recovery.sqlite3"))
    assigned = make_order(parent_task, max_attempts=2)
    claimed = make_order(parent_task, max_attempts=2)
    store.assign(assigned, task=parent_task, now=NOW)
    store.assign(claimed, task=parent_task, now=NOW)
    store.claim(
        claimed["work_order_id"], specialist="software_engineer",
        worker_id="worker-terminal", task=parent_task, lease_seconds=60, now=NOW,
    )
    _install_parent_state_table(store, parent_task, "completed")

    recovered = store.recover_expired_claims(
        parent_task["task_id"], account_id=parent_task["owner_user_id"],
        now=NOW + timedelta(seconds=1),
    )

    assert recovered == {"requeued": 0, "exhausted": 0}
    rows = store.list_for_task(parent_task["task_id"], account_id=parent_task["owner_user_id"])
    assert {item["status"] for item in rows} == {"cancelled"}
    assert store.list_pending_task_scopes(limit=10) == []




def test_reused_worker_id_cannot_submit_result_from_previous_attempt(parent_task, tmp_path):
    """Attempt fencing must hold even if a worker process reuses the same ID."""
    from specialist_work_orders import SpecialistWorkOrderStore

    store = SpecialistWorkOrderStore(str(tmp_path / "same-worker-stale-attempt.sqlite3"))
    order = make_order(parent_task, max_attempts=2)
    store.assign(order, task=parent_task, now=NOW)
    first = store.claim(
        order["work_order_id"], specialist="software_engineer",
        worker_id="restarted-worker", task=parent_task, lease_seconds=30, now=NOW,
    )
    recovered = store.recover_expired_claims(
        parent_task["task_id"], account_id=parent_task["owner_user_id"],
        now=NOW + timedelta(seconds=31),
    )
    assert recovered == {"requeued": 1, "exhausted": 0}
    second = store.claim(
        order["work_order_id"], specialist="software_engineer",
        worker_id="restarted-worker", task=parent_task, lease_seconds=60,
        now=NOW + timedelta(seconds=32),
    )
    assert first["attempts"] == 1
    assert second["attempts"] == 2

    stale = valid_result(order)
    stale["attempt"] = first["attempts"]
    with pytest.raises(WorkOrderValidationError, match="result attempt"):
        store.submit_result(
            order["work_order_id"], worker_id="restarted-worker",
            result=stale, task=parent_task, now=NOW + timedelta(seconds=33),
        )

    current = store.list_for_task(
        parent_task["task_id"], account_id=parent_task["owner_user_id"],
    )[0]
    assert current["status"] == "claimed"
    assert current["claimed_by"] == "restarted-worker"
    assert current["attempts"] == 2
    assert current["result"] is None
