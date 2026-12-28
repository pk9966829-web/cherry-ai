import base64
import json
import unittest
from unittest.mock import MagicMock, patch

from tts_client import TTSServiceError, generate_speech, is_tts_configured


def wav_bytes():
    return b"RIFF" + (4).to_bytes(4, "little") + b"WAVE"


def response(payload, content_type="application/json"):
    item = MagicMock()
    item.headers = {"Content-Type": content_type}
    item.read.return_value = json.dumps(payload).encode("utf-8")
    item.__enter__.return_value = item
    return item


def completed_result(audio=None):
    return {
        "status": "COMPLETED",
        "output": {
            "audio_base64": base64.b64encode(audio or wav_bytes()).decode("ascii"),
            "content_type": "audio/wav",
        },
    }


class TTSClientTests(unittest.TestCase):
    @patch.dict("os.environ", {}, clear=True)
    def test_missing_configuration_is_reported_without_loading_model(self):
        self.assertFalse(is_tts_configured())
        with self.assertRaisesRegex(TTSServiceError, "not configured"):
            generate_speech("ನಮಸ್ಕಾರ")

    @patch.dict("os.environ", {
        "CHERRY_TTS_SERVICE_URL": "https://api.runpod.ai/v2/test-endpoint",
        "CHERRY_TTS_SERVICE_TOKEN": "test-secret",
    }, clear=True)
    @patch("tts_client.time.sleep")
    @patch("tts_client.urlopen")
    def test_submits_async_job_polls_status_and_returns_wav(self, mocked_urlopen, _sleep):
        mocked_urlopen.side_effect = [
            response({"id": "job-123", "status": "IN_QUEUE"}),
            response(completed_result()),
        ]

        result = generate_speech("ನಮಸ್ಕಾರ", "kannada", "Anu", "warm")

        self.assertEqual(result, wav_bytes())
        submit = mocked_urlopen.call_args_list[0].args[0]
        self.assertEqual(submit.full_url, "https://api.runpod.ai/v2/test-endpoint/run")
        self.assertEqual(submit.get_header("Authorization"), "Bearer test-secret")
        payload = json.loads(submit.data.decode("utf-8"))
        self.assertEqual(payload["input"], {
            "text": "ನಮಸ್ಕಾರ", "language": "kannada", "speaker": "Anu", "style": "warm"
        })
        self.assertEqual(payload["policy"]["executionTimeout"], 180000)
        poll = mocked_urlopen.call_args_list[1].args[0]
        self.assertEqual(poll.full_url, "https://api.runpod.ai/v2/test-endpoint/status/job-123")
        self.assertEqual(poll.get_method(), "GET")

    @patch.dict("os.environ", {
        "CHERRY_TTS_SERVICE_URL": "https://api.runpod.ai/v2/test-endpoint",
        "CHERRY_TTS_SERVICE_TOKEN": "test-secret",
    }, clear=True)
    @patch("tts_client.urlopen")
    def test_rejects_non_json_response(self, mocked_urlopen):
        mocked_urlopen.return_value = response({}, content_type="text/plain")
        with self.assertRaisesRegex(TTSServiceError, "content type"):
            generate_speech("Hello", "english")

    @patch.dict("os.environ", {
        "CHERRY_TTS_SERVICE_URL": "https://api.runpod.ai/v2/test-endpoint",
        "CHERRY_TTS_SERVICE_TOKEN": "test-secret",
    }, clear=True)
    @patch("tts_client.time.sleep")
    @patch("tts_client.urlopen")
    def test_rejects_failed_job(self, mocked_urlopen, _sleep):
        mocked_urlopen.side_effect = [
            response({"id": "job-123"}),
            response({"status": "FAILED", "error": "private worker details"}),
        ]
        with self.assertRaisesRegex(TTSServiceError, "did not complete"):
            generate_speech("Hello", "english")

    @patch.dict("os.environ", {
        "CHERRY_TTS_SERVICE_URL": "https://api.runpod.ai/v2/test-endpoint",
        "CHERRY_TTS_SERVICE_TOKEN": "test-secret",
    }, clear=True)
    @patch("tts_client.time.sleep")
    @patch("tts_client.urlopen")
    def test_rejects_invalid_wav(self, mocked_urlopen, _sleep):
        mocked_urlopen.side_effect = [
            response({"id": "job-123"}),
            response(completed_result(audio=b"not-a-wave-file")),
        ]
        with self.assertRaisesRegex(TTSServiceError, "invalid WAV"):
            generate_speech("Hello", "english")

    @patch.dict("os.environ", {
        "CHERRY_TTS_SERVICE_URL": "http://untrusted.example.test",
        "CHERRY_TTS_SERVICE_TOKEN": "test-secret",
    }, clear=True)
    def test_rejects_plain_http_remote_endpoint(self):
        with self.assertRaisesRegex(TTSServiceError, "HTTPS"):
            generate_speech("Hello", "english")


if __name__ == "__main__":
    unittest.main()
