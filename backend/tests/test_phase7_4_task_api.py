"""Phase 7.4 HTTP coverage for account-scoped task event history."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

import agent_api
from agent_runtime import AgentRuntime


def _step():
    return {
        "step_id": "volume",
        "capability": "device.volume.set",
        "target_platform": "android",
        "title": "Set volume",
        "arguments": {"volume": 45},
        "depends_on": [],
        "expected_outcome": "Phone volume is set",
    }


def _client(monkeypatch, tmp_path, account_id="account-a", device_id="phone-a"):
    runtime = AgentRuntime(tmp_path / "api_phase7_4.db")
    monkeypatch.setattr(agent_api, "runtime", runtime)
    monkeypatch.setattr(
        agent_api,
        "_authorize_device",
        lambda _authorization: {"device_id": device_id, "user_id": account_id},
    )
    app = FastAPI()
    app.include_router(agent_api.router)
    return TestClient(app), runtime


def test_task_event_endpoint_returns_paginated_account_scoped_history(monkeypatch, tmp_path):
    client, runtime = _client(monkeypatch, tmp_path)
    task = runtime.create_task(
        "Expose a safe event history", [_step()], origin_device_id="phone-a",
        owner_user_id="account-a",
    )

    response = client.get(
        f"/agent/tasks/{task['task_id']}/events?limit=1",
        headers={"Authorization": "Bearer test"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert payload["total"] == 2
    assert len(payload["events"]) == 1
    assert payload["has_more"] is True
    assert payload["next_before_event_id"] is not None

    next_page = client.get(
        f"/agent/tasks/{task['task_id']}/events",
        params={"limit": 10, "before_event_id": payload["next_before_event_id"]},
        headers={"Authorization": "Bearer test"},
    )
    assert next_page.status_code == 200
    assert len(next_page.json()["events"]) == 1


def test_task_event_endpoint_does_not_disclose_another_accounts_history(monkeypatch, tmp_path):
    client, runtime = _client(monkeypatch, tmp_path, account_id="account-b")
    task = runtime.create_task(
        "Keep event history private", [_step()], origin_device_id="phone-a",
        owner_user_id="account-a",
    )

    response = client.get(
        f"/agent/tasks/{task['task_id']}/events",
        headers={"Authorization": "Bearer test"},
    )
    assert response.status_code == 403


def test_task_event_integrity_endpoint_returns_only_verification_result(monkeypatch, tmp_path):
    client, runtime = _client(monkeypatch, tmp_path)
    task = runtime.create_task(
        "Verify event history", [_step()], origin_device_id="phone-a",
        owner_user_id="account-a",
    )

    response = client.get(
        f"/agent/tasks/{task['task_id']}/events/verify",
        headers={"Authorization": "Bearer test"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload == {
        "success": True,
        "integrity": {
            "valid": True,
            "event_count": 2,
            "invalid_event_id": None,
        },
    }
