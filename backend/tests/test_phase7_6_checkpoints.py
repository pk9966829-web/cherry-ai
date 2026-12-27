"""Phase 7.6 checkpoint pause/resume and authorization tests."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import agent_api
from agent_runtime import AgentRuntime, AgentRuntimeError

def _approve_ready_launches(runtime, task_id):
    task = runtime.get_task(task_id)
    for step in task["steps"]:
        if step["capability"] == "device.app.launch" and step["state"] == "awaiting_approval" and not step.get("depends_on"):
            runtime.approve_step(task_id, step["step_id"])




def _steps():
    return [
        {
            "step_id": "launch", "capability": "device.app.launch",
            "target_platform": "desktop", "title": "Launch calculator",
            "arguments": {"app": "calculator"}, "depends_on": [],
            "expected_outcome": "Calculator is open", "checkpoint_after": True,
        },
        {
            "step_id": "type", "capability": "device.keyboard.type_text",
            "target_platform": "desktop", "title": "Type approved text",
            "arguments": {"text": "42"}, "depends_on": ["launch"],
            "expected_outcome": "The text 42 appears in the app",
        },
    ]


def _record_step_result(runtime, task_id, step_id, device_id, *args, **kwargs):
    """Supply the active claim generation for legacy behavior-focused test calls."""
    if "claim_attempt" not in kwargs:
        step = next(
            item for item in runtime.get_task(task_id)["steps"]
            if item["step_id"] == step_id
        )
        kwargs["claim_attempt"] = step["attempt_count"]
    return runtime.record_step_result(task_id, step_id, device_id, *args, **kwargs)


def test_checkpoint_pauses_task_until_owner_resumes(tmp_path):
    runtime = AgentRuntime(tmp_path / "checkpoint.db")
    task = runtime.create_task(
        "Open calculator, pause for review, then type", _steps(),
        origin_device_id="desktop-a", owner_user_id="account-a",
    )
    _approve_ready_launches(runtime, task["task_id"])
    first = runtime.claim_next_step(task["task_id"], "desktop-a", "desktop", {"device.app.launch"})
    assert first["step_id"] == "launch"
    paused = _record_step_result(runtime,
        task["task_id"], "launch", "desktop-a", True, False,
        {"executor_accepted": True},
    )
    assert paused["state"] == "paused"
    assert paused["checkpoint_step_id"] == "launch"
    assert runtime.claim_next_step(task["task_id"], "desktop-a", "desktop", {"device.keyboard.type_text"}) is None

    resumed = runtime.resume_task(task["task_id"], "desktop-a")
    assert resumed["state"] == "ready"
    assert resumed["checkpoint_step_id"] is None
    assert resumed["steps"][0]["checkpoint_released"] is True
    # Text entry is a medium-risk capability and must be explicitly approved.
    runtime.approve_step(task["task_id"], "type")
    next_step = runtime.claim_next_step(
        task["task_id"], "desktop-a", "desktop", {"device.keyboard.type_text"}
    )
    assert next_step["step_id"] == "type"
    event_types = [event["event_type"] for event in resumed["audit_events"]]
    assert "checkpoint_reached" in event_types
    assert "checkpoint_resumed" in event_types


def test_checkpoint_resume_requires_paused_task_and_successful_checkpoint_receipt(tmp_path):
    runtime = AgentRuntime(tmp_path / "checkpoint_guard.db")
    task = runtime.create_task("Do not resume without checkpoint", _steps())
    with pytest.raises(AgentRuntimeError, match="not waiting"):
        runtime.resume_task(task["task_id"])


def test_checkpoint_api_rejects_non_origin_device(monkeypatch, tmp_path):
    runtime = AgentRuntime(tmp_path / "checkpoint_api.db")
    task = runtime.create_task(
        "Owner-only checkpoint", _steps(),
        origin_device_id="desktop-a", owner_user_id="account-a",
    )
    _approve_ready_launches(runtime, task["task_id"])
    first = runtime.claim_next_step(task["task_id"], "desktop-a", "desktop", {"device.app.launch"})
    _record_step_result(runtime,task["task_id"], "launch", "desktop-a", True, False, {"executor_accepted": True})
    monkeypatch.setattr(agent_api, "runtime", runtime)
    monkeypatch.setattr(
        agent_api, "_authorize_device",
        lambda _authorization: {"device_id": "desktop-b", "user_id": "account-a"},
    )
    app = FastAPI()
    app.include_router(agent_api.router)
    response = TestClient(app).post(
        f"/agent/tasks/{task['task_id']}/checkpoints/resume",
        headers={"Authorization": "Bearer test"},
    )
    assert response.status_code == 403
    assert runtime.get_task(task["task_id"])["state"] == "paused"
