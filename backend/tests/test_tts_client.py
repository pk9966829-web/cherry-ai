import json
from email.message import Message
from unittest.mock import patch

import pytest

from tts_client import CloudTTSClient, TTSUnavailable


class FakeResponse:
    status = 200
    headers = Message()
    headers["Content-Type"] = "audio/wav"

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return b"RIFF-test-wav"


def test_cloud_tts_client_posts_audio_request_with_service_auth():
    client = CloudTTSClient("https://tts.example", "secret", timeout=12)
    with patch("urllib.request.urlopen", return_value=FakeResponse()) as mocked:
        result = client.speak("ನಮಸ್ಕಾರ", "kannada", "Anu", "warm")
    assert result.startswith(b"RIFF")
    request = mocked.call_args.args[0]
    assert request.full_url == "https://tts.example/v1/speak"
    assert request.get_header("Authorization") == "Bearer secret"
    payload = json.loads(request.data)
    assert payload == {
        "text": "ನಮಸ್ಕಾರ",
        "language": "kannada",
        "speaker": "Anu",
        "style": "warm",
    }


def test_cloud_tts_client_fails_closed_when_unconfigured():
    with pytest.raises(TTSUnavailable):
        CloudTTSClient("", "").speak("Hello")


def test_cloud_tts_client_rejects_non_wav_response():
    response = FakeResponse()
    response.headers["Content-Type"] = "application/json"
    with patch("urllib.request.urlopen", return_value=response):
        with pytest.raises(TTSUnavailable):
            CloudTTSClient("https://tts.example", "secret").speak("Hello")


def test_cloud_tts_client_rejects_non_tls_remote_url():
    with pytest.raises(TTSUnavailable):
        CloudTTSClient("http://tts.example", "secret").speak("Hello")


def test_cloud_tts_client_allows_loopback_http_for_local_development():
    client = CloudTTSClient("http://127.0.0.1:8000", "secret")
    with patch("urllib.request.urlopen", return_value=FakeResponse()):
        assert client.speak("Hello").startswith(b"RIFF")
