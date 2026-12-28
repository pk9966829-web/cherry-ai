import json
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from resource_manager import ResourceManager, apply_library_thread_limits


def test_balanced_profile_does_not_reduce_requested_workers(tmp_path: Path):
    manager = ResourceManager(profile_path=tmp_path / "profile.json")
    assert manager.effective_workers(7) == 7
    assert manager.screen_policy()["interval_ms"] == 2500


def test_battery_and_protection_profiles_limit_workers(tmp_path: Path):
    manager = ResourceManager(profile_path=tmp_path / "profile.json")
    manager.set_profile("battery_saver")
    assert manager.effective_workers(7) == 2
    assert manager.screen_policy()["interval_ms"] == 5000
    manager.set_profile("resource_protection")
    assert manager.effective_workers(7) == 1
    assert manager.screen_policy()["max_edge"] == 800


def test_low_memory_pressure_caps_workers_without_changing_the_saved_profile(tmp_path: Path):
    manager = ResourceManager(
        memory_reader=lambda: {"total_mb": 16384, "available_mb": 512, "process_mb": 200},
        profile_path=tmp_path / "profile.json",
    )
    assert manager.pressure() == "high"
    assert manager.effective_workers(7) == 1
    assert manager.profile == "balanced"
    assert manager.screen_policy()["interval_ms"] == 8000


def test_queue_limit_rejects_extra_work(tmp_path: Path):
    manager = ResourceManager(profile_path=tmp_path / "profile.json")
    manager.queue_limit = 2
    assert manager.try_enqueue() is True
    assert manager.try_enqueue() is True
    assert manager.try_enqueue() is False
    manager.finish_queued()
    assert manager.try_enqueue() is True


def test_profile_choice_is_persisted(tmp_path: Path):
    path = tmp_path / "profile.json"
    first = ResourceManager(profile_path=path)
    first.set_profile("performance")
    second = ResourceManager(profile_path=path)
    assert second.profile == "performance"
    assert json.loads(path.read_text(encoding="utf-8"))["profile"] == "performance"


def test_unknown_profile_is_rejected(tmp_path: Path):
    manager = ResourceManager(profile_path=tmp_path / "profile.json")
    with pytest.raises(ValueError):
        manager.set_profile("maximum")


def test_library_thread_limit_is_conservative():
    limit = apply_library_thread_limits()
    assert 1 <= limit <= 4


def test_resource_endpoint_is_local_and_reports_tts_not_loaded(monkeypatch, tmp_path: Path):
    import resource_api
    from fastapi import FastAPI

    isolated = ResourceManager(profile_path=tmp_path / "profile.json")
    monkeypatch.setattr(resource_api, "resources", isolated)
    monkeypatch.setattr(resource_api, "_tts_status", lambda: (False, "unloaded"))
    app = FastAPI()
    app.include_router(resource_api.router)
    client = TestClient(app)
    response = client.get("/system/resources")
    assert response.status_code == 200
    body = response.json()
    assert body["profile"] == "balanced"
    assert body["tts"]["loaded"] is False
    assert body["tts"]["requires_approval"] is True
    assert body["dedicated_gpu_required"] is False
    saved = client.post("/system/resources/profile", json={"profile": "battery_saver"})
    assert saved.status_code == 200
    assert saved.json()["profile"] == "battery_saver"


def test_resource_endpoint_rejects_a_remote_client():
    import resource_api

    class Request:
        client = type("Client", (), {"host": "203.0.113.8"})()

    with pytest.raises(HTTPException):
        resource_api._loopback(Request())
