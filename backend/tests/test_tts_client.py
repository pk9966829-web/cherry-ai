import base64
import json
import unittest
from unittest.mock import MagicMock, patch

from tts_client import TTSServiceError, generate_speech, is_tts_configured


def wav_bytes():
    return b"RIFF" + (4).to_bytes(4, "little") + b"WAVE"


def runpod_response(audio=None, status="COMPLETED"):
    output = {"audio_base64": base64.b64encode(audio or wav_bytes()).decode("ascii"), "content_type": "audio/wav"}
    return json.dumps({"status": status, "output": output}).encode("utf-8")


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
    @patch("tts_client.urlopen")
    def test_posts_runpod_job_and_returns_decoded_wav(self, mocked_urlopen):
        response = MagicMock()
        response.headers = {"Content-Type": "application/json"}
        response.read.return_value = runpod_response()
        response.__enter__.return_value = response
        mocked_urlopen.return_value = response

        result = generate_speech("ನಮಸ್ಕಾರ", "kannada", "Anu", "warm")

        self.assertEqual(result, wav_bytes())
        request = mocked_urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.runpod.ai/v2/test-endpoint/runsync")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-secret")
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["input"], {
            "text": "ನಮಸ್ಕಾರ", "language": "kannada", "speaker": "Anu", "style": "warm"
        })

    @patch.dict("os.environ", {
        "CHERRY_TTS_SERVICE_URL": "https://api.runpod.ai/v2/test-endpoint",
        "CHERRY_TTS_SERVICE_TOKEN": "test-secret",
    }, clear=True)
    @patch("tts_client.urlopen")
    def test_rejects_non_json_response(self, mocked_urlopen):
        response = MagicMock()
        response.headers = {"Content-Type": "audio/wav"}
        response.__enter__.return_value = response
        mocked_urlopen.return_value = response
        with self.assertRaisesRegex(TTSServiceError, "content type"):
            generate_speech("Hello", "english")

    @patch.dict("os.environ", {
        "CHERRY_TTS_SERVICE_URL": "https://api.runpod.ai/v2/test-endpoint",
        "CHERRY_TTS_SERVICE_TOKEN": "test-secret",
    }, clear=True)
    @patch("tts_client.urlopen")
    def test_rejects_non_completed_runpod_job(self, mocked_urlopen):
        response = MagicMock()
        response.headers = {"Content-Type": "application/json"}
        response.read.return_value = runpod_response(status="IN_PROGRESS")
        response.__enter__.return_value = response
        mocked_urlopen.return_value = response
        with self.assertRaisesRegex(TTSServiceError, "did not complete"):
            generate_speech("Hello", "english")

    @patch.dict("os.environ", {
        "CHERRY_TTS_SERVICE_URL": "https://api.runpod.ai/v2/test-endpoint",
        "CHERRY_TTS_SERVICE_TOKEN": "test-secret",
    }, clear=True)
    @patch("tts_client.urlopen")
    def test_rejects_invalid_wav(self, mocked_urlopen):
        response = MagicMock()
        response.headers = {"Content-Type": "application/json"}
        response.read.return_value = runpod_response(audio=b"not-a-wave-file")
        response.__enter__.return_value = response
        mocked_urlopen.return_value = response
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
