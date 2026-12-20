from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

import agent_api
from agent_runtime import AgentRuntime


def _client():
    app = FastAPI()
    app.include_router(agent_api.router)
    return TestClient(app)


def _task(runtime: AgentRuntime, origin: str = "phone-a"):
    return runtime.create_task(
        goal="Approve a screen action",
        owner_user_id="account-a",
        origin_device_id=origin,
        steps=[{
            "step_id": "click-save",
            "capability": "device.ui.click_named_element",
            "target_platform": "desktop",
            "title": "Click Save",
            "arguments": {"name": "Save", "control_type": "Button"},
        }],
    )


def test_device_revocation_is_account_scoped_and_cancels_origin_tasks(tmp_path, monkeypatch):
    agent_api.runtime = AgentRuntime(tmp_path / "device-revoke.db")
    task = _task(agent_api.runtime)
    actor = {
        "device_id": "phone-a",
        "user_id": "account-a",
        "platform": "android",
        "capabilities": ["agent.task.request"],
    }
    revoked = []
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: actor)
    monkeypatch.setattr(agent_api.devices, "list_devices", lambda user_id=None: [
        {"device_id": "phone-a", "user_id": "account-a", "status": "online"},
        {"device_id": "desktop-a", "user_id": "account-a", "status": "online"},
    ])
    monkeypatch.setattr(
        agent_api.devices, "revoke_device",
        lambda device_id: revoked.append(device_id) or {"device_id": device_id, "revoked": True},
    )

    response = _client().delete(
        "/agent/devices/phone-a",
        headers={"Authorization": "Bearer phone-a"},
    )

    assert response.status_code == 200
    assert revoked == ["phone-a"]
    cancelled = agent_api.runtime.get_task(task["task_id"])
    assert cancelled["state"] == "cancelled"
    assert cancelled["steps"][0]["state"] == "skipped"


def test_device_revocation_cannot_target_another_account(tmp_path, monkeypatch):
    agent_api.runtime = AgentRuntime(tmp_path / "device-revoke-isolation.db")
    _task(agent_api.runtime)
    actor = {
        "device_id": "phone-a",
        "user_id": "account-a",
        "platform": "android",
        "capabilities": ["agent.task.request"],
    }
    revoked = []
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: actor)
    monkeypatch.setattr(agent_api.devices, "list_devices", lambda user_id=None: [
        {"device_id": "phone-a", "user_id": "account-a", "status": "online"},
    ])
    monkeypatch.setattr(
        agent_api.devices, "revoke_device",
        lambda device_id: revoked.append(device_id) or {"device_id": device_id, "revoked": True},
    )

    response = _client().delete(
        "/agent/devices/phone-from-account-b",
        headers={"Authorization": "Bearer phone-a"},
    )

    assert response.status_code == 404
    assert revoked == []
    assert agent_api.runtime.list_tasks(user_id="account-a")[0]["state"] == "awaiting_approval"


def test_unlinked_device_cannot_revoke_devices(tmp_path, monkeypatch):
    agent_api.runtime = AgentRuntime(tmp_path / "device-revoke-unlinked.db")
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: {
        "device_id": "legacy-device",
        "user_id": None,
        "platform": "desktop",
        "capabilities": [],
    })
    revoked = []
    monkeypatch.setattr(
        agent_api.devices, "revoke_device",
        lambda device_id: revoked.append(device_id) or {"device_id": device_id, "revoked": True},
    )

    response = _client().delete(
        "/agent/devices/phone-a",
        headers={"Authorization": "Bearer legacy-device"},
    )

    assert response.status_code == 403
    assert revoked == []
