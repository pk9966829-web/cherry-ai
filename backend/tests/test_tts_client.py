import base64
import json
from email.message import Message
from unittest.mock import patch

import pytest

from tts_client import RunPodTTSClient, TTSUnavailable


class FakeResponse:
    status = 200

    def __init__(self, data):
        self.headers = Message()
        self.headers["Content-Type"] = "application/json"
        self.data = json.dumps(data).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, _limit=-1):
        return self.data


def test_runpod_client_submits_job_polls_and_decodes_wav():
    encoded = base64.b64encode(b"RIFF-test-wav").decode("ascii")
    responses = [
        FakeResponse({"id": "job-123", "status": "IN_QUEUE"}),
        FakeResponse({"id": "job-123", "status": "IN_PROGRESS"}),
        FakeResponse({"id": "job-123", "status": "COMPLETED", "output": {
            "audio_base64": encoded, "content_type": "audio/wav"
        }}),
    ]
    with patch("urllib.request.urlopen", side_effect=responses) as mocked, patch("time.sleep"):
        client = RunPodTTSClient("runpod-secret", "endpoint_123", timeout=10, poll_interval=0.01)
        audio = client.speak("ನಮಸ್ಕಾರ", "kannada", "Anu", "warm")
    assert audio == b"RIFF-test-wav"
    request = mocked.call_args_list[0].args[0]
    assert request.full_url == "https://api.runpod.ai/v2/endpoint_123/run"
    assert request.get_header("Authorization") == "Bearer runpod-secret"
    assert json.loads(request.data)["input"] == {
        "text": "ನಮಸ್ಕಾರ", "language": "kannada", "speaker": "Anu", "style": "warm"
    }
    assert mocked.call_count == 3


def test_runpod_client_fails_closed_when_unconfigured():
    with pytest.raises(TTSUnavailable):
        RunPodTTSClient("", "").speak("Hello")


def test_runpod_client_rejects_invalid_endpoint_id():
    with pytest.raises(TTSUnavailable):
        RunPodTTSClient("secret", "endpoint/id").speak("Hello")


def test_runpod_client_rejects_failed_job():
    with patch("urllib.request.urlopen", return_value=FakeResponse({"id": "job-123", "status": "FAILED"})):
        with pytest.raises(TTSUnavailable):
            RunPodTTSClient("secret", "endpoint_123").speak("Hello")


def test_runpod_client_rejects_invalid_audio_payload():
    responses = [
        FakeResponse({"id": "job-123"}),
        FakeResponse({"id": "job-123", "status": "COMPLETED", "output": {
            "audio_base64": "not-base64!", "content_type": "audio/wav"
        }}),
    ]
    with patch("urllib.request.urlopen", side_effect=responses):
        with pytest.raises(TTSUnavailable):
            RunPodTTSClient("secret", "endpoint_123").speak("Hello")


def test_runpod_client_rejects_non_wav_output():
    responses = [
        FakeResponse({"id": "job-123"}),
        FakeResponse({"id": "job-123", "status": "COMPLETED", "output": {
            "audio_base64": base64.b64encode(b"RIFF-test").decode(), "content_type": "application/json"
        }}),
    ]
    with patch("urllib.request.urlopen", side_effect=responses):
        with pytest.raises(TTSUnavailable):
            RunPodTTSClient("secret", "endpoint_123").speak("Hello")


def test_runpod_client_rejects_oversized_text_before_submission():
    with patch("urllib.request.urlopen") as mocked:
        with pytest.raises(TTSUnavailable):
            RunPodTTSClient("secret", "endpoint_123").speak("x" * 801)
    mocked.assert_not_called()
