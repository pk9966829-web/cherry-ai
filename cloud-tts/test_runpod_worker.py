import base64

import pytest
import runpod

import runpod_worker


def test_installed_runpod_sdk_supports_prestart_hooks():
    assert callable(runpod.serverless.register_prestart_hook)


def test_handler_returns_base64_wav(monkeypatch):
    calls = []
    monkeypatch.setattr(
        runpod_worker.model_loader,
        "generate_wav",
        lambda *args: calls.append(args) or b"RIFF-test-audio",
    )
    result = runpod_worker.handler({
        "input": {
            "text": "ನಮಸ್ಕಾರ",
            "language": "kannada",
            "speaker": "Anu",
            "style": "warm",
        }
    })
    assert base64.b64decode(result["audio_base64"]) == b"RIFF-test-audio"
    assert result["content_type"] == "audio/wav"
    assert calls == [("ನಮಸ್ಕಾರ", "kannada", "Anu", "warm")]


def test_handler_uses_language_specific_default_speaker(monkeypatch):
    calls = []
    monkeypatch.setattr(
        runpod_worker.model_loader,
        "generate_wav",
        lambda *args: calls.append(args) or b"RIFF-test-audio",
    )
    runpod_worker.handler({"input": {"text": "Hello", "language": "english"}})
    assert calls == [("Hello", "english", "Mary", "conversational")]


@pytest.mark.parametrize("payload", [
    None,
    {},
    {"input": {"text": ""}},
    {"input": {"text": "x" * 801}},
    {"input": {"text": "Hello", "language": "not-supported"}},
    {"input": {"text": "Hello", "speaker": "unknown"}},
    {"input": {"text": "Hello", "language": "english", "speaker": "Divya"}},
    {"input": {"text": "Hello", "style": "angry"}},
])
def test_handler_rejects_invalid_payload(payload):
    with pytest.raises(ValueError):
        runpod_worker.handler(payload)


def test_handler_rejects_non_wav_model_output(monkeypatch):
    monkeypatch.setattr(runpod_worker.model_loader, "generate_wav", lambda *_: b"not-wav")
    with pytest.raises(RuntimeError):
        runpod_worker.handler({"input": {"text": "Hello"}})
