"""Phase 12.3 regression tests for granular action approvals and replay resistance."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import agent_api
from agent_runtime import AgentRuntime


def _client():
    app = FastAPI()
    app.include_router(agent_api.router)
    return TestClient(app)


def _task(runtime, capability="device.ui.click_named_element", platform="desktop",
          origin_device="phone-origin", owner="account-a", arguments=None, expires_at=None):
    return runtime.create_task(
        goal="Approve one narrowly scoped action",
        origin_device_id=origin_device,
        owner_user_id=owner,
        expires_at=expires_at,
        steps=[{
            "step_id": "action",
            "capability": capability,
            "target_platform": platform,
            "title": "Review the exact requested action",
            "arguments": arguments or {"name": "Save", "control_type": "Button"},
        }],
    )


def _origin(monkeypatch, device_id="phone-origin", user_id="account-a", platform="android"):
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: {
        "device_id": device_id,
        "user_id": user_id,
        "platform": platform,
        "capabilities": ["agent.task.request"],
    })


def _digest(client):
    response = client.get(
        "/agent/tasks/pending-approvals",
        headers={"Authorization": "Bearer phone-origin"},
    )
    assert response.status_code == 200
    return response.json()["approvals"][0]["confirmation_digest"]


def test_origin_approval_rejects_modified_confirmation_digest(tmp_path, monkeypatch):
    agent_api.runtime = AgentRuntime(tmp_path / "phase12-3-digest.db")
    _origin(monkeypatch)
    task = _task(agent_api.runtime)
    client = _client()

    digest = _digest(client)
    response = client.post(
        f"/agent/tasks/{task['task_id']}/steps/action/approve-origin",
        headers={"Authorization": "Bearer phone-origin"},
        json={"confirmation_digest": "0" * 64},
    )
    assert response.status_code == 409
    assert "Action details changed" in response.json()["detail"]
    assert agent_api.runtime.get_task(task["task_id"])["steps"][0]["state"] == "awaiting_approval"


def test_origin_approval_is_single_use_and_replay_is_rejected(tmp_path, monkeypatch):
    agent_api.runtime = AgentRuntime(tmp_path / "phase12-3-replay.db")
    _origin(monkeypatch)
    task = _task(agent_api.runtime)
    client = _client()
    digest = _digest(client)
    request = {"confirmation_digest": digest}
    headers = {"Authorization": "Bearer phone-origin"}

    first = client.post(
        f"/agent/tasks/{task['task_id']}/steps/action/approve-origin",
        headers=headers,
        json=request,
    )
    assert first.status_code == 200
    assert first.json()["task"]["steps"][0]["state"] == "ready"

    replay = client.post(
        f"/agent/tasks/{task['task_id']}/steps/action/approve-origin",
        headers=headers,
        json=request,
    )
    assert replay.status_code == 409
    assert replay.json()["detail"] == "This step is not awaiting approval."


def test_origin_approval_route_denies_capability_outside_its_allowlist(tmp_path, monkeypatch):
    agent_api.runtime = AgentRuntime(tmp_path / "phase12-3-escalation.db")
    _origin(monkeypatch, platform="android")
    task = _task(
        agent_api.runtime,
        capability="phone.call",
        platform="android",
        arguments={"phone_number": "+15555550123"},
    )
    client = _client()
    digest = _digest(client)

    response = client.post(
        f"/agent/tasks/{task['task_id']}/steps/action/approve-origin",
        headers={"Authorization": "Bearer phone-origin"},
        json={"confirmation_digest": digest},
    )
    assert response.status_code == 403
    assert "does not support" in response.json()["detail"]
    assert agent_api.runtime.get_task(task["task_id"])["steps"][0]["state"] == "awaiting_approval"


def test_origin_approval_cannot_cross_account_or_origin_device(tmp_path, monkeypatch):
    agent_api.runtime = AgentRuntime(tmp_path / "phase12-3-owner.db")
    _origin(monkeypatch)
    task = _task(agent_api.runtime)
    client = _client()
    digest = _digest(client)

    _origin(monkeypatch, device_id="different-device", user_id="account-a")
    wrong_origin = client.post(
        f"/agent/tasks/{task['task_id']}/steps/action/approve-origin",
        headers={"Authorization": "Bearer different-device"},
        json={"confirmation_digest": digest},
    )
    assert wrong_origin.status_code == 403

    _origin(monkeypatch, device_id="phone-origin", user_id="account-b")
    wrong_account = client.post(
        f"/agent/tasks/{task['task_id']}/steps/action/approve-origin",
        headers={"Authorization": "Bearer phone-origin"},
        json={"confirmation_digest": digest},
    )
    assert wrong_account.status_code == 403
    assert agent_api.runtime.get_task(task["task_id"])["steps"][0]["state"] == "awaiting_approval"
