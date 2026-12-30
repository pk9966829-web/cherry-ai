"""Dynamic Island natural-language task submission uses the existing plan route."""
import sys
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

import agent_api  # noqa: E402


def _client():
    app = FastAPI()
    app.include_router(agent_api.router)
    return TestClient(app)


def _device():
    return {
        "device_id": "desktop-island",
        "user_id": None,
        "platform": "desktop",
        "capabilities": ["agent.task.request"],
    }


def test_plan_rejects_empty_instruction_before_the_model(monkeypatch):
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: _device())
    called = {"plan": False}

    def fail_plan(*_args, **_kwargs):
        called["plan"] = True
        raise AssertionError("empty instructions must not reach the planner")

    monkeypatch.setattr("planner.plan_from_nl", fail_plan)
    response = _client().post(
        "/agent/tasks/plan",
        headers={"Authorization": "Bearer desktop"},
        json={"request": "   "},
    )
    assert response.status_code == 422
    assert called["plan"] is False


def test_plan_rejects_a_device_that_cannot_request_tasks(monkeypatch):
    device = _device()
    device["capabilities"] = ["device.app.launch"]
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: device)
    response = _client().post(
        "/agent/tasks/plan",
        headers={"Authorization": "Bearer desktop"},
        json={"request": "Open Chrome"},
    )
    assert response.status_code == 403


def test_plan_forwards_the_island_idempotency_key_and_returns_the_task(monkeypatch):
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: _device())
    monkeypatch.setattr(agent_api, "auto_assign_specialists", lambda *_args, **_kwargs: [])
    captured = {}

    def fake_plan(request, runtime, devices, origin_device_id=None, user_id=None, idempotency_key=None):
        captured.update({
            "request": request,
            "origin_device_id": origin_device_id,
            "user_id": user_id,
            "idempotency_key": idempotency_key,
            "runtime": runtime,
            "devices": devices,
        })
        return SimpleNamespace(error=None, task={
            "task_id": "task-island-1",
            "goal": request.strip(),
            "state": "planned",
        })

    monkeypatch.setattr("planner.plan_from_nl", fake_plan)
    key = "island-" + ("ab" * 16)
    response = _client().post(
        "/agent/tasks/plan",
        headers={"Authorization": "Bearer desktop"},
        json={"request": "Open VS Code", "idempotency_key": key},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["task"]["task_id"] == "task-island-1"
    assert body["task"]["state"] == "planned"
    assert captured["request"] == "Open VS Code"
    assert captured["idempotency_key"] == key
    assert captured["origin_device_id"] == "desktop-island"


def test_plan_rejects_a_malformed_idempotency_key_without_planning(monkeypatch):
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: _device())
    called = {"plan": False}
    monkeypatch.setattr("planner.plan_from_nl", lambda *_args, **_kwargs: called.__setitem__("plan", True))
    response = _client().post(
        "/agent/tasks/plan",
        headers={"Authorization": "Bearer desktop"},
        json={"request": "Open VS Code", "idempotency_key": "island key with spaces"},
    )
    assert response.status_code == 422
    assert called["plan"] is False


def test_repeat_plan_key_returns_the_original_task(monkeypatch):
    """The runtime idempotency lookup is what stops a retried island submit."""
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: _device())
    monkeypatch.setattr(agent_api, "auto_assign_specialists", lambda *_args, **_kwargs: [])
    stored = {}

    def fake_plan(request, runtime, devices, origin_device_id=None, user_id=None, idempotency_key=None):
        del runtime, devices, origin_device_id, user_id
        if idempotency_key in stored:
            return SimpleNamespace(error=None, task=stored[idempotency_key])
        task = {"task_id": "task-once", "goal": request.strip(), "state": "planned"}
        stored[idempotency_key] = task
        return SimpleNamespace(error=None, task=task)

    monkeypatch.setattr("planner.plan_from_nl", fake_plan)
    client = _client()
    payload = {"request": "Open my Downloads folder", "idempotency_key": "island-" + ("cd" * 16)}
    headers = {"Authorization": "Bearer desktop"}
    first = client.post("/agent/tasks/plan", headers=headers, json=payload)
    second = client.post("/agent/tasks/plan", headers=headers, json=payload)
    assert first.status_code == second.status_code == 200
    assert first.json()["task"]["task_id"] == second.json()["task"]["task_id"] == "task-once"
