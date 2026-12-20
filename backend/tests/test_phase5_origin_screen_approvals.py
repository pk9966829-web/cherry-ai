from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import agent_api
from agent_runtime import AgentRuntime, AgentRuntimeError


def _client():
    app = FastAPI()
    app.include_router(agent_api.router)
    return TestClient(app)


def test_phase5_origin_approval_list_approve_and_reject_new_screen_capabilities(tmp_path, monkeypatch):
    agent_api.runtime = AgentRuntime(tmp_path / "phase5-origin-approval.db")
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: {
        "device_id": "phone-origin",
        "user_id": "account-a",
        "platform": "android",
        "capabilities": ["agent.task.request"],
    })
    cases = [
        ("screen.inspect_context", {}),
        ("screen.verify_text", {"expected_text": "Saved successfully"}),
        ("screen.verify_control", {"expected_name": "Save", "control_type": "Button"}),
        ("device.ui.click_named_element", {"name": "Save", "control_type": "Button"}),
    ]
    tasks = {}
    for index, (capability, arguments) in enumerate(cases):
        task = agent_api.runtime.create_task(
            goal="Review a Phase 5 screen action",
            origin_device_id="phone-origin",
            owner_user_id="account-a",
            steps=[{
                "step_id": f"phase5-{index}",
                "capability": capability,
                "target_platform": "desktop",
                "title": f"Review {capability}",
                "arguments": arguments,
            }],
        )
        tasks[capability] = task

    listed = _client().get(
        "/agent/tasks/pending-approvals",
        headers={"Authorization": "Bearer phone-origin"},
    )
    assert listed.status_code == 200
    approvals = listed.json()["approvals"]
    assert {item["capability"] for item in approvals} == {item[0] for item in cases}
    assert all(len(item["confirmation_digest"]) == 64 for item in approvals)

    approval = next(item for item in approvals if item["capability"] == "screen.verify_control")
    approved = _client().post(
        f"/agent/tasks/{approval['task_id']}/steps/{approval['step_id']}/approve-origin",
        headers={"Authorization": "Bearer phone-origin"},
        json={"confirmation_digest": approval["confirmation_digest"]},
    )
    assert approved.status_code == 200
    assert approved.json()["task"]["steps"][0]["state"] == "ready"

    for item in approvals:
        if item["capability"] == "screen.verify_control":
            continue
        rejected = _client().post(
            f"/agent/tasks/{item['task_id']}/steps/{item['step_id']}/reject-origin",
            headers={"Authorization": "Bearer phone-origin"},
        )
        assert rejected.status_code == 200
        assert rejected.json()["task"]["state"] == "cancelled"



def test_revoked_origin_device_cancels_task_before_worker_claim(tmp_path, monkeypatch):
    agent_api.runtime = AgentRuntime(tmp_path / "phase5-revoked-origin.db")
    task = agent_api.runtime.create_task(
        goal="Execute an approved screen control",
        origin_device_id="phone-origin",
        owner_user_id="account-a",
        steps=[{
            "step_id": "click",
            "capability": "device.ui.click_named_element",
            "target_platform": "desktop",
            "title": "Click exact Save control",
            "arguments": {"name": "Save", "control_type": "Button"},
        }],
    )
    agent_api.runtime.approve_step(task["task_id"], "click")
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: {
        "device_id": "desktop-worker",
        "user_id": "account-a",
        "platform": "desktop",
        "capabilities": ["device.ui.click_named_element"],
    })
    monkeypatch.setattr(agent_api.devices, "list_devices", lambda user_id=None: [
        {"device_id": "phone-origin", "status": "revoked", "user_id": "account-a"},
        {"device_id": "desktop-worker", "status": "online", "user_id": "account-a"},
    ])

    response = _client().post(
        f"/agent/tasks/{task['task_id']}/claim",
        headers={"Authorization": "Bearer desktop-worker"},
    )
    assert response.status_code == 409
    assert "originating device was revoked" in response.json()["detail"]
    cancelled = agent_api.runtime.get_task(task["task_id"])
    assert cancelled["state"] == "cancelled"
    assert cancelled["steps"][0]["state"] == "skipped"
    assert any(event["event_type"] == "task_cancelled" for event in cancelled["audit_events"])


def test_browser_verification_cannot_be_queued_without_integrated_executor(tmp_path):
    runtime = AgentRuntime(tmp_path / "phase5-browser-disabled.db")
    with pytest.raises(AgentRuntimeError, match="Unsupported capability"):
        runtime.create_task(
            goal="Verify a phrase on the requested browser page",
            origin_device_id="phone-origin",
            owner_user_id="account-a",
            steps=[{
                "step_id": "verify-page",
                "capability": "browser.verify_text",
                "target_platform": "browser",
                "title": "Verify page text",
                "arguments": {"expected_text": "Example Domain"},
            }],
        )
