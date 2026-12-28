from __future__ import annotations

from action_event_bridge import publish_browser_task, publish_task_transition
from action_event_engine import get_engine
from agent_runtime import AgentRuntime


def setup_function():
    get_engine().reset()


def test_events_stay_inside_one_account_and_drop_secrets():
    engine = get_engine()
    secret = "password=hunter2 token=abc"
    first = engine.publish(
        account_id="account-a",
        action_name="device.app.launch",
        status="COMPLETED",
        description=f"Opened notepad {secret}",
        source="desktop",
        result="done",
    )
    engine.publish(
        account_id="account-b",
        action_name="device.app.launch",
        status="COMPLETED",
        description="Other account",
        source="desktop",
    )
    assert first is not None
    assert "hunter2" not in first.description
    assert [event.description for event in engine.history("account-a")] == [first.description]
    assert engine.history("account-b")[0].description == "Other account"
    assert engine.history("account-a")[0].progress is None


def test_duplicate_lifecycle_events_are_delivered_once():
    engine = get_engine()
    first = engine.publish(
        account_id="account-a", action_name="task", status="STARTED",
        description="Running", source="ledger", task_id="task-1",
    )
    second = engine.publish(
        account_id="account-a", action_name="task", status="STARTED",
        description="Running", source="ledger", task_id="task-1",
    )
    assert first is not None
    assert second is None
    assert len(engine.history("account-a")) == 1


def test_runtime_publishes_real_task_transitions_without_arguments(tmp_path):
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    secret = "expected private phrase"
    task = runtime.create_task(
        goal="Verify a private phrase",
        owner_user_id="account-1",
        origin_device_id="phone-1",
        steps=[{
            "step_id": "verify",
            "title": "Verify exact visible phrase",
            "capability": "screen.verify_text",
            "target_platform": "desktop",
            "arguments": {"expected_text": secret, "minimum_confidence": 70},
        }],
    )
    events = get_engine().history("account-1")
    assert events[-1].status == "APPROVAL_REQUIRED"
    assert events[-1].approval_required is True
    assert events[-1].cancellable is True
    assert secret not in repr(events[-1].public_dict())
    runtime.approve_step(task["task_id"], "verify")
    claimed = runtime.claim_next_step(task["task_id"], "desktop-1", "desktop", {"screen.verify_text"})
    assert claimed is not None
    runtime.record_step_result(
        task["task_id"], "verify", "desktop-1",
        success=False, verified=False, receipt={"error_code": "not_retryable"},
        error="The phrase was not visible.", claim_attempt=claimed["attempt_count"],
    )
    statuses = [event.status for event in get_engine().history("account-1")]
    assert "STARTED" in statuses
    assert statuses[-1] == "FAILED"
    assert "phrase was not visible" in (get_engine().history("account-1")[-1].error or "")


def test_cancel_publishes_cancelled_without_claiming_the_action_was_undone(tmp_path):
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    task = runtime.create_task(
        goal="Launch notepad",
        owner_user_id="account-1",
        origin_device_id="phone-1",
        steps=[{
            "step_id": "launch",
            "title": "Launch application",
            "capability": "device.app.launch",
            "target_platform": "desktop",
            "arguments": {"app": "notepad"},
        }],
    )
    cancelled = runtime.cancel_task(task["task_id"])
    assert cancelled["state"] == "cancelled"
    event = get_engine().history("account-1")[-1]
    assert event.status == "CANCELLED"
    assert event.cancellable is False


def test_browser_tasks_publish_without_page_results():
    publish_browser_task({
        "owner_id": "account-9",
        "task_id": "browser-1",
        "status": "running",
        "goal": "Search the public docs",
        "updated_at": "2026-12-28T00:00:00+00:00",
        "steps": [{"step_id": "search", "action": "browser.search", "status": "running"}],
        "result": {"page_text": "private page contents"},
    })
    event = get_engine().history("account-9")[-1]
    assert event.source == "browser"
    assert event.status == "IN_PROGRESS"
    assert "private page" not in event.public_dict()["description"]
    assert event.result is None


def test_task_without_an_account_is_not_broadcast():
    publish_task_transition({"task_id": "legacy", "state": "running", "goal": "old", "steps": []})
    assert get_engine().history("legacy") == []
    assert get_engine().history("") == []


def test_local_report_cannot_approve_or_invent_progress(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from action_event_dispatcher import router

    app = FastAPI()
    app.include_router(router)
    monkeypatch.setattr(
        "action_event_dispatcher._authorize_device",
        lambda _authorization: {"user_id": "account-1", "device_id": "desktop-1", "platform": "desktop"},
    )
    client = TestClient(app)
    headers = {"Authorization": "Bearer device-token-value"}
    rejected = client.post("/agent/action-events", headers=headers, json={
        "action_name": "device.app.launch",
        "status": "APPROVED",
        "description": "Pretend this was approved",
    })
    assert rejected.status_code == 422
    invented = client.post("/agent/action-events", headers=headers, json={
        "action_name": "device.app.launch",
        "status": "IN_PROGRESS",
        "description": "Opening an application",
        "progress": 40,
    })
    assert invented.status_code == 422
    accepted = client.post("/agent/action-events", headers=headers, json={
        "action_name": "device.app.launch",
        "status": "COMPLETED",
        "description": "Opened notepad",
        "result": "Opened notepad",
    })
    assert accepted.status_code == 200
    body = accepted.json()["event"]
    assert body["status"] == "COMPLETED"
    assert body["progress"] is None
    assert body["source"] == "desktop"
    listed = client.get("/agent/action-events", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["events"][-1]["event_id"] == body["event_id"]


def test_subscribers_only_receive_their_account():
    engine = get_engine()
    own = engine.subscribe("account-a")
    other = engine.subscribe("account-b")
    engine.publish(
        account_id="account-a", action_name="voice.listen", status="STARTED",
        description="Listening", source="voice",
    )
    assert own.get_nowait().visual_state == "LISTENING"
    assert other.empty()
