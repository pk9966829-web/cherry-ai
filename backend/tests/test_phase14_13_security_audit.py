"""Phase 14.13 adversarial account/device boundary regressions."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

import agent_api
from agent_runtime import AgentRuntime


def _step():
    return {
        "step_id": "volume", "capability": "device.volume.set",
        "target_platform": "android", "title": "Set volume",
        "arguments": {"volume": 30}, "depends_on": [],
        "expected_outcome": "Volume is set",
    }


def _client(monkeypatch, runtime, actor):
    monkeypatch.setattr(agent_api, "runtime", runtime)
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: dict(actor))
    app = FastAPI()
    app.include_router(agent_api.router)
    return TestClient(app)


def test_task_event_pages_and_chain_integrity_are_owner_scoped(tmp_path, monkeypatch):
    runtime = AgentRuntime(tmp_path / "phase14-security.db")
    task = runtime.create_task(
        "Owner-only audit events", [_step()], origin_device_id="phone-a",
        owner_user_id="account-a",
    )
    actor = {"device_id": "phone-a", "user_id": "account-a", "platform": "android"}
    client = _client(monkeypatch, runtime, actor)
    headers = {"Authorization": "Bearer paired"}

    page = client.get(f"/agent/tasks/{task['task_id']}/events", headers=headers)
    assert page.status_code == 200
    assert page.json()["success"] is True
    assert page.json()["events"]

    integrity = client.get(f"/agent/tasks/{task['task_id']}/events/verify", headers=headers)
    assert integrity.status_code == 200
    assert integrity.json()["integrity"]["valid"] is True

    actor["user_id"] = "account-b"
    for suffix in ("events", "events/verify", "trust-summary"):
        denied = client.get(f"/agent/tasks/{task['task_id']}/{suffix}", headers=headers)
        assert denied.status_code == 403


def test_paired_device_cannot_claim_another_accounts_task(tmp_path, monkeypatch):
    runtime = AgentRuntime(tmp_path / "phase14-claim-boundary.db")
    task = runtime.create_task(
        "Account-isolated claim", [_step()], origin_device_id="phone-a",
        owner_user_id="account-a",
    )
    actor = {"device_id": "phone-b", "user_id": "account-b", "platform": "android",
             "capabilities": ["device.volume.set"]}
    client = _client(monkeypatch, runtime, actor)
    response = client.post(
        f"/agent/tasks/{task['task_id']}/claim",
        headers={"Authorization": "Bearer paired"},
    )
    assert response.status_code == 403
    assert runtime.get_step(task["task_id"], "volume")["state"] == "pending"
