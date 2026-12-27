from fastapi import FastAPI
from fastapi.testclient import TestClient

import agent_api
from agent_runtime import AgentRuntime


def test_origin_can_approve_and_reject_app_launch(tmp_path, monkeypatch):
    agent_api.runtime = AgentRuntime(tmp_path / "launch-approval.sqlite3")
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: {
        "device_id": "phone-origin",
        "user_id": "account-a",
        "platform": "android",
        "capabilities": ["agent.task.request"],
    })
    approved_task = agent_api.runtime.create_task(
        goal="Open notepad",
        origin_device_id="phone-origin",
        owner_user_id="account-a",
        steps=[{
            "step_id": "launch",
            "capability": "device.app.launch",
            "target_platform": "desktop",
            "title": "Open notepad",
            "arguments": {"app": "notepad"},
            "approval_required": True,
        }],
    )
    rejected_task = agent_api.runtime.create_task(
        goal="Open calculator",
        origin_device_id="phone-origin",
        owner_user_id="account-a",
        steps=[{
            "step_id": "launch",
            "capability": "device.app.launch",
            "target_platform": "desktop",
            "title": "Open calculator",
            "arguments": {"app": "calculator"},
            "approval_required": True,
        }],
    )
    app = FastAPI()
    app.include_router(agent_api.router)
    client = TestClient(app)
    listed = client.get("/agent/tasks/pending-approvals", headers={"Authorization": "Bearer phone"})
    assert listed.status_code == 200
    by_goal = {item["goal"]: item for item in listed.json()["approvals"]}
    assert set(by_goal) == {"Open notepad", "Open calculator"}
    approved = client.post(
        f"/agent/tasks/{approved_task['task_id']}/steps/launch/approve-origin",
        headers={"Authorization": "Bearer phone"},
        json={"confirmation_digest": by_goal["Open notepad"]["confirmation_digest"]},
    )
    assert approved.status_code == 200
    assert approved.json()["task"]["steps"][0]["state"] == "ready"
    rejected = client.post(
        f"/agent/tasks/{rejected_task['task_id']}/steps/launch/reject-origin",
        headers={"Authorization": "Bearer phone"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["task"]["state"] == "cancelled"
