from fastapi.testclient import TestClient

import server


client = TestClient(server.app)


def test_speak_rejects_missing_service_token(monkeypatch):
    monkeypatch.setenv("CHERRY_TTS_SERVICE_TOKEN", "expected-secret")
    response = client.post("/v1/speak", json={"text": "Hello"})
    assert response.status_code == 401


def test_speak_requires_service_token_and_returns_wav(monkeypatch):
    monkeypatch.setenv("CHERRY_TTS_SERVICE_TOKEN", "expected-secret")
    monkeypatch.setattr(server.model_loader, "generate_wav", lambda *args: b"RIFF-audio")
    response = client.post(
        "/v1/speak",
        headers={"Authorization": "Bearer expected-secret"},
        json={"text": "Hello", "language": "english"},
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/wav"
    assert response.content == b"RIFF-audio"


def test_speak_rejects_unsupported_language(monkeypatch):
    monkeypatch.setenv("CHERRY_TTS_SERVICE_TOKEN", "expected-secret")
    response = client.post(
        "/v1/speak",
        headers={"Authorization": "Bearer expected-secret"},
        json={"text": "Hello", "language": "unsupported"},
    )
    assert response.status_code == 422


def test_speak_does_not_leak_generation_exception(monkeypatch):
    monkeypatch.setenv("CHERRY_TTS_SERVICE_TOKEN", "expected-secret")

    def fail(*_args):
        raise RuntimeError("internal model path and credential details")

    monkeypatch.setattr(server.model_loader, "generate_wav", fail)
    response = client.post(
        "/v1/speak",
        headers={"Authorization": "Bearer expected-secret"},
        json={"text": "Hello"},
    )
    assert response.status_code == 503
    assert "internal model path" not in response.text


def test_speak_returns_busy_only_for_worker_saturation(monkeypatch):
    monkeypatch.setenv("CHERRY_TTS_SERVICE_TOKEN", "expected-secret")

    def busy(*_args):
        raise server.model_loader.WorkerBusy("worker at capacity")

    monkeypatch.setattr(server.model_loader, "generate_wav", busy)
    response = client.post(
        "/v1/speak",
        headers={"Authorization": "Bearer expected-secret"},
        json={"text": "Hello"},
    )
    assert response.status_code == 429
    assert response.json()["detail"] == "TTS worker is busy. Retry shortly."
