from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import tts_api


def make_client():
    app = FastAPI()
    app.include_router(tts_api.router)
    return TestClient(app)


def test_tts_speak_requires_a_valid_paired_device(monkeypatch):
    def reject(_authorization):
        raise HTTPException(status_code=401, detail="Pair this device first.")

    monkeypatch.setattr(tts_api, "_authenticate_voice_device", reject)
    response = make_client().post("/tts/speak", json={"text": "Hello"})
    assert response.status_code == 401


def test_tts_speak_uses_cloud_client_and_returns_wav(monkeypatch):
    calls = []

    class FakeClient:
        def speak(self, text, language, speaker, style):
            calls.append((text, language, speaker, style))
            return b"RIFF-test-wav"

    monkeypatch.setattr(tts_api, "_authenticate_voice_device", lambda _authorization: {
        "device_id": "paired-android", "platform": "android"
    })
    monkeypatch.setattr(tts_api, "get_tts", lambda: FakeClient())

    response = make_client().post(
        "/tts/speak",
        headers={"Authorization": "Bearer paired-device-token"},
        json={
            "text": "ನಮಸ್ಕಾರ",
            "language": "kannada",
            "speaker": "Anu",
            "style": "warm",
        },
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/wav"
    assert response.content == b"RIFF-test-wav"
    assert calls == [("ನಮಸ್ಕಾರ", "kannada", "Anu", "warm")]


def test_tts_speak_rejects_unsupported_language_before_generation(monkeypatch):
    monkeypatch.setattr(tts_api, "_authenticate_voice_device", lambda _authorization: {})
    response = make_client().post(
        "/tts/speak",
        headers={"Authorization": "Bearer paired-device-token"},
        json={"text": "Hello", "language": "not-a-language"},
    )
    assert response.status_code == 422


def test_tts_health_does_not_expose_service_token(monkeypatch):
    monkeypatch.setenv("CHERRY_TTS_URL", "https://tts.example")
    monkeypatch.setenv("CHERRY_TTS_SERVICE_TOKEN", "never-return-this-secret")
    response = make_client().get("/tts/health")
    assert response.status_code == 200
    assert response.json()["status"] == "configured"
    assert "never-return-this-secret" not in response.text
    assert response.json()["loaded_locally"] is False
