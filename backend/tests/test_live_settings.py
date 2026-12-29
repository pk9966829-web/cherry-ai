from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from live_loop_api import router
from live_settings import SETTINGS_PATH
from desktop.live_loop import reset_live_loop


def _client() -> TestClient:
    reset_live_loop()
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_settings_never_return_or_accept_secrets(tmp_path, monkeypatch):
    monkeypatch.setattr("live_settings.SETTINGS_PATH", tmp_path / "live_settings.json")
    client = _client()
    saved = client.post("/live/settings", json={"VOSI_NVIDIA_MODEL": "nvidia/nemotron-3.5-lightning-30b-a3b", "VOSI_LIVE_FPS": "8"})
    assert saved.status_code == 200
    body = saved.json()
    assert body["settings"]["VOSI_NVIDIA_MODEL"].endswith("lightning-30b-a3b")
    dumped = str(body)
    assert "API_KEY" not in dumped
    denied = client.post("/live/settings", json={"VOSI_NVIDIA_API_KEY": "nvapi-secret"})
    assert denied.status_code == 422
    current = client.get("/live/settings").json()
    assert "nvapi-secret" not in str(current)


def test_timeline_export_has_no_screenshots():
    client = _client()
    client.post("/live/start", json={"consent": True, "fps": 8})
    exported = client.get("/live/timeline/export")
    assert exported.status_code == 200
    body = exported.json()
    assert body["screenshot_retained"] is False
    assert body["execution_authorized"] is False
    client.post("/live/stop")
