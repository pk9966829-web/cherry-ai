from __future__ import annotations

from fastapi.testclient import TestClient

from live_loop_api import router
from fastapi import FastAPI

from desktop.live_loop import reset_live_loop


def _client() -> TestClient:
    reset_live_loop()
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_start_requires_consent():
    client = _client()
    denied = client.post("/live/start", json={"consent": False})
    assert denied.status_code == 403
    started = client.post("/live/start", json={"consent": True, "fps": 8})
    assert started.status_code == 200
    body = started.json()
    assert body["running"] is True
    assert body["consent"] is True
    assert body["execution_authorized"] is False
    client.post("/live/stop")


def test_transcript_and_overlay_status():
    client = _client()
    client.post("/live/start", json={"consent": True})
    updated = client.post("/live/transcript", json={"text": "click the save", "final": False})
    assert updated.status_code == 200
    assert updated.json()["transcript"]["mid_utterance"] is True
    overlay = client.get("/live/overlay")
    assert overlay.status_code == 200
    assert overlay.json()["execution_authorized"] is False
    status = client.get("/live/status")
    assert "nemotron" in status.json()
    paused = client.post("/live/pause")
    assert paused.json()["paused"] is True
    client.post("/live/stop")


def test_drive_start_requires_explicit_enable_and_binds_fake_executor():
    client = _client()
    denied = client.post("/live/start", json={"consent": True, "mode": "drive"})
    assert denied.status_code == 403
    started = client.post("/live/start", json={"consent": True, "mode": "drive", "drive_enabled": True})
    assert started.status_code == 200
    body = started.json()
    assert body["mode"] == "drive"
    assert body["drive"]["bound"] is True
    assert body["execution_authorized"] is False
    client.post("/live/stop")


def test_selfcheck_reports_named_checks_without_secrets():
    client = _client()
    report = client.get("/live/selfcheck")
    assert report.status_code == 200
    body = report.json()
    names = [item["name"] for item in body["checks"]]
    assert names == ["model", "vision_model", "capture", "executor", "asr", "tts"]
    assert body["execution_authorized"] is False
    dumped = str(body)
    assert "VOSI_NVIDIA_API_KEY" not in dumped
    assert "api_key" not in dumped


def test_approve_requires_step_id():
    client = _client()
    client.post("/live/start", json={"consent": True})
    bad = client.post("/live/approve", json={})
    assert bad.status_code == 422
    client.post("/live/stop")
