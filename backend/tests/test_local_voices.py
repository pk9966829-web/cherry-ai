import wave
from io import BytesIO

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cherry_tts import (
    VOICES,
    REQUIRED_LANGUAGES,
    build_description,
    detect_language,
    select_execution_device,
    validate_wav,
    wav_bytes_from_samples,
    VoiceConfigError,
    CherryTTS,
)
from tts_api import PreferenceRequest, read_preferences, router, save_preferences


def test_every_voice_keeps_its_name_in_every_required_language():
    for voice, item in VOICES.items():
        for language in REQUIRED_LANGUAGES:
            description = build_description(voice, language)
            assert item["name"] in description
            assert language.capitalize() in description or language.title() in description
            for other, other_item in VOICES.items():
                if other != voice:
                    assert other_item["name"] not in description


def test_language_no_longer_replaces_the_selected_voice():
    description = build_description("divya", "kannada")
    assert "Divya" in description
    assert "Kannada" in description
    assert "Anu" not in description
    assert "Kavitha" not in build_description("anu", "tamil")
    assert "Anu" in build_description("anu", "tamil")


def test_auto_language_uses_the_response_script():
    assert detect_language("Hello there") == "english"
    assert detect_language("ನಮಸ್ಕಾರ") == "kannada"
    assert detect_language("வணக்கம்") == "tamil"
    assert detect_language("नमस्ते") == "hindi"
    assert detect_language("నమస్కారం") == "telugu"


def test_gpu_selection_does_not_pretend_cuda_exists():
    assert select_execution_device("auto", False) == "cpu"
    assert select_execution_device("cpu", True) == "cpu"
    assert select_execution_device("gpu", True) == "cuda"
    with pytest.raises(VoiceConfigError):
        select_execution_device("gpu", False)


def test_synthetic_audio_is_a_nonempty_wav():
    engine = CherryTTS(generator=lambda _text, _description: [0, 1200, -1200, 800], sample_rate=16000)
    payload = engine.speak("Hello", voice="lalitha", language="english")
    info = validate_wav(payload)
    assert info["sample_rate"] == 16000
    assert info["frames"] == 4
    with wave.open(BytesIO(payload), "rb") as handle:
        assert handle.getnframes() > 0


def test_model_object_is_not_duplicated_for_a_second_request():
    calls = {"count": 0}

    def generate(_text, _description):
        calls["count"] += 1
        return [1, 2, 3, 4]

    engine = CherryTTS(generator=generate, sample_rate=16000)
    engine.speak("One", voice="divya", language="hindi")
    engine.speak("Two", voice="kavitha", language="tamil")
    assert calls["count"] == 2
    assert engine.loaded is True


def test_preferences_do_not_cross_accounts(tmp_path, monkeypatch):
    monkeypatch.setenv("VOSI_TTS_PREFERENCE_DB", str(tmp_path / "voices.sqlite3"))
    save_preferences("account-a", PreferenceRequest(voice="anu", language="kannada"))
    save_preferences("account-b", PreferenceRequest(voice="lalitha", language="tamil"))
    assert read_preferences("account-a")["voice"] == "anu"
    assert read_preferences("account-b")["voice"] == "lalitha"


def test_speak_route_uses_the_requested_voice_for_kannada(monkeypatch):
    seen = {}

    class FakeEngine:
        loaded = True
        device = "cpu"
        device_preference = "auto"
        load_error = None

        def speak(self, text, voice, language, emotion, speaking_rate):
            seen.update(voice=voice, language=language, emotion=emotion, speaking_rate=speaking_rate, text=text)
            return wav_bytes_from_samples([10, -10, 10, -10], 16000)

    monkeypatch.setattr("tts_api.get_tts", lambda: FakeEngine())
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    response = client.post("/tts/speak", json={"text": "ನಮಸ್ಕಾರ", "voice": "divya", "language": "kannada"})
    assert response.status_code == 200
    assert response.headers["x-cherry-voice"] == "divya"
    assert response.headers["x-cherry-language"] == "kannada"
    assert seen["voice"] == "divya"
    validate_wav(response.content)


def test_cpu_load_is_refused_when_free_memory_is_below_the_weights(monkeypatch):
    monkeypatch.setattr("cherry_tts.available_memory_mb", lambda: 1000)
    with pytest.raises(VoiceConfigError, match="1000 MB"):
        CherryTTS(device_preference="cpu").load()


def test_remote_speech_without_a_device_token_is_rejected():
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app, client=("192.0.2.8", 50000))
    response = client.post("/tts/speak", json={"text": "Hello", "voice": "divya", "language": "english"})
    assert response.status_code == 401
