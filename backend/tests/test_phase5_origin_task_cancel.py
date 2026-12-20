from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

import agent_api
from agent_runtime import AgentRuntime


def _client():
    app = FastAPI()
    app.include_router(agent_api.router)
    return TestClient(app)


def _task(runtime, owner="account-a", origin="phone-a"):
    return runtime.create_task(
        goal="Click Save and verify saved status",
        owner_user_id=owner,
        origin_device_id=origin,
        steps=[{
            "step_id": "click-save",
            "capability": "device.ui.click_named_element",
            "target_platform": "desktop",
            "title": "Click Save",
            "arguments": {"name": "Save", "control_type": "Button"},
        }],
    )


def test_origin_device_can_cancel_its_account_scoped_task(tmp_path, monkeypatch):
    agent_api.runtime = AgentRuntime(tmp_path / "origin-cancel.db")
    task = _task(agent_api.runtime)
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: {
        "device_id": "phone-a",
        "user_id": "account-a",
        "platform": "android",
        "capabilities": ["agent.task.request"],
    })

    response = _client().post(
        f"/agent/tasks/{task['task_id']}/cancel/origin",
        headers={"Authorization": "Bearer phone-a"},
    )
    assert response.status_code == 200
    cancelled = response.json()["task"]
    assert cancelled["state"] == "cancelled"
    assert cancelled["steps"][0]["state"] == "skipped"


def test_origin_cancel_rejects_same_account_non_origin_device_and_other_account(tmp_path, monkeypatch):
    agent_api.runtime = AgentRuntime(tmp_path / "origin-cancel-isolation.db")
    task = _task(agent_api.runtime)

    for device in (
        {"device_id": "phone-b", "user_id": "account-a", "platform": "android", "capabilities": []},
        {"device_id": "phone-x", "user_id": "account-x", "platform": "android", "capabilities": []},
    ):
        monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization, current=device: current)
        response = _client().post(
            f"/agent/tasks/{task['task_id']}/cancel/origin",
            headers={"Authorization": "Bearer " + device["device_id"]},
        )
        assert response.status_code == 403

    assert agent_api.runtime.get_task(task["task_id"])["state"] == "awaiting_approval"


def test_paired_device_can_stop_and_check_only_its_account_task(tmp_path, monkeypatch):
    agent_api.runtime = AgentRuntime(tmp_path / "device-stop.db")
    task = _task(agent_api.runtime, owner="account-a", origin="phone-a")
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: {
        "device_id": "desktop-a", "user_id": "account-a", "platform": "desktop", "capabilities": []
    })
    headers = {"Authorization": "Bearer desktop-a"}
    state = _client().get(f"/agent/tasks/{task['task_id']}/execution-state", headers=headers)
    assert state.status_code == 200
    assert state.json()["stop_requested"] is False

    cancelled = _client().post(f"/agent/tasks/{task['task_id']}/cancel/device", headers=headers)
    assert cancelled.status_code == 200
    assert cancelled.json()["task"]["state"] == "cancelled"
    state = _client().get(f"/agent/tasks/{task['task_id']}/execution-state", headers=headers)
    assert state.status_code == 200
    assert state.json()["stop_requested"] is True


def test_paired_device_stop_cannot_cross_account_boundary(tmp_path, monkeypatch):
    agent_api.runtime = AgentRuntime(tmp_path / "device-stop-isolation.db")
    task = _task(agent_api.runtime, owner="account-a", origin="phone-a")
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: {
        "device_id": "desktop-b", "user_id": "account-b", "platform": "desktop", "capabilities": []
    })
    headers = {"Authorization": "Bearer desktop-b"}
    assert _client().post(f"/agent/tasks/{task['task_id']}/cancel/device", headers=headers).status_code == 404
    assert _client().get(f"/agent/tasks/{task['task_id']}/execution-state", headers=headers).status_code == 404
    assert agent_api.runtime.get_task(task["task_id"])["state"] == "awaiting_approval"


def test_voice_stop_cancels_only_latest_live_task_from_the_paired_origin(tmp_path, monkeypatch):
    agent_api.runtime = AgentRuntime(tmp_path / "voice-stop.db")
    own = _task(agent_api.runtime, owner="account-a", origin="desktop-a")
    other_origin = _task(agent_api.runtime, owner="account-a", origin="phone-a")
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: {
        "device_id": "desktop-a", "user_id": "account-a", "platform": "desktop", "capabilities": []
    })

    response = _client().post("/agent/tasks/cancel-active", headers={"Authorization": "Bearer desktop-a"})
    assert response.status_code == 200
    assert response.json()["stopped"] is True
    assert response.json()["task"]["task_id"] == own["task_id"]
    assert agent_api.runtime.get_task(own["task_id"])["state"] == "cancelled"
    assert agent_api.runtime.get_task(other_origin["task_id"])["state"] == "awaiting_approval"


def test_voice_stop_without_live_task_is_idempotent(tmp_path, monkeypatch):
    agent_api.runtime = AgentRuntime(tmp_path / "voice-stop-empty.db")
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: {
        "device_id": "desktop-a", "user_id": "account-a", "platform": "desktop", "capabilities": []
    })
    response = _client().post("/agent/tasks/cancel-active", headers={"Authorization": "Bearer desktop-a"})
    assert response.status_code == 200
    assert response.json() == {"success": True, "task": None, "stopped": False}


def test_origin_task_updates_expose_origin_device_id_for_client_side_scope(tmp_path, monkeypatch):
    agent_api.runtime = AgentRuntime(tmp_path / "origin-task-feed.db")
    phone_task = _task(agent_api.runtime, owner="account-a", origin="phone-a")
    other_device_task = _task(agent_api.runtime, owner="account-a", origin="desktop-a")
    agent_api.runtime.create_task(
        "Other account task",
        owner_user_id="account-b",
        origin_device_id="phone-b",
        steps=[{
            "step_id": "click-save",
            "capability": "device.ui.click_named_element",
            "target_platform": "desktop",
            "title": "Click Save",
            "arguments": {"name": "Save", "control_type": "Button"},
        }],
    )
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: {
        "device_id": "phone-a",
        "user_id": "account-a",
        "platform": "android",
        "capabilities": ["agent.task.request"],
    })

    response = _client().get(
        "/agent/tasks/updates",
        headers={"Authorization": "Bearer phone-a"},
    )
    assert response.status_code == 200
    updates = response.json()["updates"]
    origins = {item["task_id"]: item["origin_device_id"] for item in updates}
    assert origins[phone_task["task_id"]] == "phone-a"
    assert origins[other_device_task["task_id"]] == "desktop-a"
    assert all(item["goal"] != "Other account task" for item in updates)
