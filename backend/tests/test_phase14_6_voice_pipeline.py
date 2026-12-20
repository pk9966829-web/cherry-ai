"""Phase 14.6 account-scoped voice pipeline regressions."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

import voice_api


def test_voice_turn_uses_account_history_tasks_and_persists_to_same_account(monkeypatch):
    app = FastAPI()
    app.include_router(voice_api.router)
    captured = {}
    saved = []

    class Devices:
        def list_devices(self, user_id=None):
            captured["device_owner"] = user_id
            return [{"device_id": "desktop-a", "platform": "desktop"}]

    class Runtime:
        def list_tasks(self, limit, user_id=None):
            captured["task_owner"] = user_id
            return [{"task_id": "task-a", "state": "running", "goal": "Build app"}]

    account = {"user_id": "account-a"}
    device = {"device_id": "desktop-a", "platform": "desktop"}
    monkeypatch.setattr(voice_api, "_paired_account_device", lambda *_: (device, account))
    monkeypatch.setattr(voice_api.agent_api, "devices", Devices())
    monkeypatch.setattr(voice_api.agent_api, "runtime", Runtime())
    monkeypatch.setattr(voice_api, "get_recent_turns", lambda user_id, limit: (
        captured.update({"history_owner": user_id}) or [{"question": "Earlier"}]
    ))
    monkeypatch.setattr(voice_api, "answer_companion", lambda message, **kwargs: (
        captured.update({"message": message, **kwargs}) or {
            "success": True, "understanding": "Continuing the build",
            "task_plan": None, "provider": "test", "memory_count": 1,
        }
    ))
    monkeypatch.setattr(voice_api, "save_turn", lambda user_id, question, answer: saved.append(
        (user_id, question, answer)
    ))

    response = TestClient(app).post(
        "/companion/voice",
        headers={
            "Authorization": "Bearer paired-device",
            "X-Vosi-Account-Token": "account-session",
        },
        json={"transcript": "Continue my task"},
    )

    assert response.status_code == 200
    assert captured["history_owner"] == captured["task_owner"] == captured["device_owner"] == "account-a"
    assert captured["user_id"] == "account-a"
    assert captured["task_state"]["task_id"] == "task-a"
    assert saved == [("account-a", "Continue my task", "Continuing the build")]


def test_voice_turn_returns_sanitized_unavailable_response_when_brain_raises(monkeypatch):
    app = FastAPI()
    app.include_router(voice_api.router)
    device = {"device_id": "desktop-a", "platform": "desktop"}
    account = {"user_id": "account-a"}
    monkeypatch.setattr(voice_api, "_paired_account_device", lambda *_: (device, account))

    def fail_generation(*args, **kwargs):
        raise RuntimeError("provider secret or database internals")

    monkeypatch.setattr(voice_api, "answer_companion", fail_generation)
    response = TestClient(app).post(
        "/companion/voice",
        headers={
            "Authorization": "Bearer paired-device",
            "X-Vosi-Account-Token": "account-session",
        },
        json={"transcript": "Continue my task"},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Voice service is temporarily unavailable. Please try again."
    assert "provider secret" not in response.text
    assert "database internals" not in response.text


def test_voice_turn_does_not_persist_a_provider_failure(monkeypatch):
    app = FastAPI()
    app.include_router(voice_api.router)
    device = {"device_id": "desktop-a", "platform": "desktop"}
    account = {"user_id": "account-a"}
    saved = []
    monkeypatch.setattr(voice_api, "_paired_account_device", lambda *_: (device, account))
    monkeypatch.setattr(voice_api, "get_recent_turns", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(voice_api.agent_api.runtime, "list_tasks", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(voice_api.agent_api.devices, "list_devices", lambda **_kwargs: [])
    monkeypatch.setattr(voice_api, "answer_companion", lambda *_args, **_kwargs: {
        "success": False,
        "understanding": "I couldn't reach any configured AI provider.",
        "error": "provider internal detail",
    })
    monkeypatch.setattr(voice_api, "save_turn", lambda *args: saved.append(args))

    response = TestClient(app).post(
        "/companion/voice",
        headers={
            "Authorization": "Bearer paired-device",
            "X-Vosi-Account-Token": "account-session",
        },
        json={"transcript": "Please continue"},
    )

    assert response.status_code == 200
    assert response.json()["success"] is False
    assert saved == []
