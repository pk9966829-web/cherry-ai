import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND_DIR))

import voice_api


class FakeDevices:
    def __init__(self, platform="android"):
        self.platform = platform

    def authenticate(self, token):
        if token != "phone-token":
            from agent_runtime import AgentRuntimeError
            raise AgentRuntimeError("Invalid device token.")
        return {"device_id": "phone-1", "platform": self.platform}

    def list_devices(self):
        return [{"device_id": "phone-1", "platform": self.platform, "status": "online", "capabilities": []}]


def make_client():
    app = FastAPI()
    app.include_router(voice_api.router)
    return TestClient(app)


def test_voice_turn_requires_a_paired_device(monkeypatch):
    monkeypatch.setattr(voice_api.agent_api, "devices", FakeDevices())
    response = make_client().post("/companion/voice", json={"transcript": "Hello VOSI"})
    assert response.status_code == 401


def test_voice_turn_rejects_browser_devices(monkeypatch):
    monkeypatch.setattr(voice_api.agent_api, "devices", FakeDevices(platform="browser"))
    response = make_client().post(
        "/companion/voice",
        headers={"Authorization": "Bearer phone-token"},
        json={"transcript": "Hello VOSI"},
    )
    assert response.status_code == 403


def test_voice_turn_accepts_a_paired_desktop(monkeypatch):
    monkeypatch.setattr(voice_api.agent_api, "devices", FakeDevices(platform="desktop"))
    monkeypatch.setattr(voice_api, "answer_companion", lambda *args, **kwargs: {
        "success": True, "understanding": "Hello from desktop.", "task_plan": None,
        "provider": "test-provider", "memory_count": 1,
    })
    monkeypatch.setattr(voice_api, "get_recent_interactions", lambda limit: [])
    monkeypatch.setattr(voice_api, "get_active_task", lambda: {})
    monkeypatch.setattr(voice_api, "save_interaction", lambda *args, **kwargs: None)
    response = make_client().post(
        "/companion/voice",
        headers={"Authorization": "Bearer phone-token"},
        json={"transcript": "Hello from my PC"},
    )
    assert response.status_code == 200
    assert response.json()["response"] == "Hello from desktop."
    assert response.json()["device_id"] == "phone-1"


def test_voice_turn_uses_shared_brain_and_persists_the_transcript(monkeypatch):
    monkeypatch.setattr(voice_api.agent_api, "devices", FakeDevices())
    captured = {}
    saved = []

    def fake_answer(message, **kwargs):
        captured["message"] = message
        captured.update(kwargs)
        return {
            "success": True,
            "understanding": "Hello. I'm here with you.",
            "task_plan": None,
            "provider": "test-provider",
            "memory_count": 2,
        }

    monkeypatch.setattr(voice_api, "answer_companion", fake_answer)
    monkeypatch.setattr(voice_api, "get_recent_interactions", lambda limit: [{"question": "Earlier chat"}])
    active_task = {"task": "Prepare assignment", "status": "active"}
    monkeypatch.setattr(voice_api, "get_active_task", lambda: active_task)
    monkeypatch.setattr(voice_api, "save_interaction", lambda *args, **kwargs: saved.append((args, kwargs)))

    response = make_client().post(
        "/companion/voice",
        headers={"Authorization": "Bearer phone-token"},
        json={"transcript": "What were we working on?"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert payload["response"] == "Hello. I'm here with you."
    assert payload["voice_mode"] == "tap_to_talk"
    assert captured["message"] == "What were we working on?"
    assert captured["recent_interactions"] == [{"question": "Earlier chat"}]
    assert captured["task_state"] == active_task
    assert saved and saved[0][0][0] == "What were we working on?"


def test_voice_turn_rejects_empty_or_oversized_transcripts(monkeypatch):
    monkeypatch.setattr(voice_api.agent_api, "devices", FakeDevices())
    client = make_client()
    headers = {"Authorization": "Bearer phone-token"}
    assert client.post("/companion/voice", headers=headers, json={"transcript": "  "}).status_code == 422
    assert client.post("/companion/voice", headers=headers, json={"transcript": "x" * 4001}).status_code == 422



def test_voice_request_id_replays_cached_response_without_generating_twice(monkeypatch, tmp_path):
    import account_companion_store

    monkeypatch.setattr(account_companion_store, "DB_PATH", tmp_path / "voice-idempotency.sqlite3")
    monkeypatch.setattr(voice_api.agent_api, "devices", FakeDevices())
    calls = []
    monkeypatch.setattr(voice_api, "answer_companion", lambda message, **kwargs: (
        calls.append(message) or {
            "success": True, "understanding": "One answer only.", "task_plan": None,
            "provider": "test-provider", "memory_count": 0,
        }
    ))
    monkeypatch.setattr(voice_api, "get_recent_interactions", lambda limit: [])
    monkeypatch.setattr(voice_api, "get_active_task", lambda: {})
    saved = []
    monkeypatch.setattr(voice_api, "save_interaction", lambda *args, **kwargs: saved.append(args))
    request_id = "e71c8c41-2d1c-4ed2-a9d4-3a4cbb65a002"
    client = make_client()
    headers = {"Authorization": "Bearer phone-token"}
    body = {"transcript": "Hello CHERRY AI", "request_id": request_id}

    first = client.post("/companion/voice", headers=headers, json=body)
    second = client.post("/companion/voice", headers=headers, json=body)

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert len(calls) == 1
    # Replay-safe shared history is committed with the cached response rather
    # than written through the separate legacy interaction database.
    assert saved == []
    turns = account_companion_store.get_recent_turns("__shared__")
    assert len(turns) == 1
    assert turns[0]["question"] == "Hello CHERRY AI"
    assert turns[0]["answer"] == "One answer only."


def test_voice_request_id_rejects_transcript_reuse_and_in_progress_duplicates(monkeypatch, tmp_path):
    import account_companion_store

    monkeypatch.setattr(account_companion_store, "DB_PATH", tmp_path / "voice-idempotency.sqlite3")
    monkeypatch.setattr(voice_api.agent_api, "devices", FakeDevices())
    monkeypatch.setattr(voice_api, "get_recent_interactions", lambda limit: [])
    monkeypatch.setattr(voice_api, "get_active_task", lambda: {})
    monkeypatch.setattr(voice_api, "answer_companion", lambda *args, **kwargs: {
        "success": True, "understanding": "Done.", "task_plan": None,
        "provider": "test-provider", "memory_count": 0,
    })
    monkeypatch.setattr(voice_api, "save_interaction", lambda *args, **kwargs: None)
    request_id = "9d0f5e21-1d72-48d4-a9bd-2db0a1c9b091"
    status, cached = account_companion_store.claim_voice_request(
        "phone-1", request_id, "Original transcript"
    )
    assert status == "claimed" and cached is None

    client = make_client()
    headers = {"Authorization": "Bearer phone-token"}
    pending = client.post("/companion/voice", headers=headers, json={
        "transcript": "Original transcript", "request_id": request_id,
    })
    mismatch = client.post("/companion/voice", headers=headers, json={
        "transcript": "Different transcript", "request_id": request_id,
    })
    assert pending.status_code == 409
    assert pending.headers["Retry-After"] == "2"
    assert mismatch.status_code == 409
    assert "different transcript" in mismatch.json()["detail"]


def test_voice_request_id_is_validated_as_uuid(monkeypatch):
    monkeypatch.setattr(voice_api.agent_api, "devices", FakeDevices())
    response = make_client().post(
        "/companion/voice",
        headers={"Authorization": "Bearer phone-token"},
        json={"transcript": "Hello", "request_id": "not-a-valid-request-id"},
    )
    assert response.status_code == 422


def test_voice_idempotency_scope_does_not_mix_accounts(monkeypatch, tmp_path):
    import account_companion_store

    monkeypatch.setattr(account_companion_store, "DB_PATH", tmp_path / "voice-idempotency.sqlite3")
    request_id = "af37d65a-4e2f-4a72-b85e-8d49f9f73f11"
    first, _ = account_companion_store.claim_voice_request(
        "phone-1", request_id, "Hello", user_id="account-a"
    )
    second, cached = account_companion_store.claim_voice_request(
        "phone-1", request_id, "Hello", user_id="account-b"
    )
    assert first == second == "claimed"
    assert cached is None



def test_completed_account_voice_request_and_history_commit_once(monkeypatch, tmp_path):
    import account_companion_store

    monkeypatch.setattr(account_companion_store, "DB_PATH", tmp_path / "voice-account-history.sqlite3")
    request_id = "db26d990-69d7-4e7a-b680-2c30a4d30d0b"
    response = {
        "success": True,
        "device_id": "phone-1",
        "transcript": "Remember this answer",
        "response": "Saved once.",
        "voice_mode": "tap_to_talk",
    }
    state, cached = account_companion_store.claim_voice_request(
        "phone-1", request_id, "Remember this answer", user_id="user-42"
    )
    assert state == "claimed" and cached is None

    account_companion_store.complete_voice_request(
        "phone-1", request_id, "Remember this answer", response, user_id="user-42"
    )
    replay_state, replay = account_companion_store.claim_voice_request(
        "phone-1", request_id, "Remember this answer", user_id="user-42"
    )

    assert replay_state == "completed"
    assert replay == response
    turns = account_companion_store.get_recent_turns("user-42")
    assert len(turns) == 1
    assert turns[0]["question"] == "Remember this answer"
    assert turns[0]["answer"] == "Saved once."



def test_voice_request_id_also_deduplicates_agent_task_creation(tmp_path):
    import companion_brain
    from agent_runtime import AgentRuntime

    runtime = AgentRuntime(tmp_path / "voice-task-idempotency.sqlite3")
    plan = {
        "goal": "Search public product listings",
        "steps": [{
            "step_id": "search",
            "capability": "browser.search_products",
            "target_platform": "browser",
            "title": "Search requested products",
            "arguments": {"query": "test item"},
        }],
    }
    devices = [{
        "device_id": "browser-1",
        "platform": "browser",
        "status": "online",
        "capabilities": ["browser.search_products"],
    }]
    first = companion_brain._safe_task_plan(
        plan, "Search for a test item", runtime, devices,
        idempotency_key="voice-same-request-id",
    )
    second = companion_brain._safe_task_plan(
        plan, "Search for a test item", runtime, devices,
        idempotency_key="voice-same-request-id",
    )

    assert first is not None and second is not None
    assert first["task_id"] == second["task_id"]
    assert len(runtime.list_tasks(100)) == 1



def test_voice_endpoint_scopes_agent_request_id_to_the_paired_device(monkeypatch, tmp_path):
    import account_companion_store

    monkeypatch.setattr(account_companion_store, "DB_PATH", tmp_path / "voice-api-device-scope.sqlite3")
    monkeypatch.setattr(voice_api.agent_api, "devices", FakeDevices())
    captured = {}
    def fake_answer(message, **kwargs):
        captured.update(kwargs)
        return {
            "success": True, "understanding": "Ready.", "task_plan": None,
            "provider": "test-provider", "memory_count": 0,
        }

    monkeypatch.setattr(voice_api, "answer_companion", fake_answer)
    monkeypatch.setattr(voice_api, "get_recent_interactions", lambda limit: [])
    monkeypatch.setattr(voice_api, "get_active_task", lambda: {})
    monkeypatch.setattr(voice_api, "save_interaction", lambda *args, **kwargs: None)
    request_id = "3f3b14d4-29f3-4e0b-a20e-c8aaf9f84d53"
    response = make_client().post(
        "/companion/voice",
        headers={"Authorization": "Bearer phone-token"},
        json={"transcript": "Queue my task", "request_id": request_id},
    )

    assert response.status_code == 200
    assert captured["request_id"] == f"phone-1:{request_id}"
