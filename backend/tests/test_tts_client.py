import io
import unittest
from unittest.mock import MagicMock, patch

from tts_client import (
    MAX_AUDIO_BYTES,
    TTSServiceError,
    generate_speech,
    is_tts_configured,
)


def wav_bytes():
    # Minimal RIFF/WAVE header sufficient for the transport contract test.
    return b"RIFF" + (4).to_bytes(4, "little") + b"WAVE"


class TTSClientTests(unittest.TestCase):
    @patch.dict("os.environ", {}, clear=True)
    def test_missing_configuration_is_reported_without_loading_model(self):
        self.assertFalse(is_tts_configured())
        with self.assertRaisesRegex(TTSServiceError, "not configured"):
            generate_speech("ನಮಸ್ಕಾರ")

    @patch.dict("os.environ", {
        "CHERRY_TTS_SERVICE_URL": "https://tts.example.test",
        "CHERRY_TTS_SERVICE_TOKEN": "test-secret",
    }, clear=True)
    @patch("tts_client.urlopen")
    def test_posts_language_and_speaker_and_returns_wav(self, mocked_urlopen):
        response = MagicMock()
        response.headers = {"Content-Type": "audio/wav"}
        response.read.return_value = wav_bytes()
        response.__enter__.return_value = response
        mocked_urlopen.return_value = response

        result = generate_speech("ನಮಸ್ಕಾರ", "kannada", "Anu", "warm")

        self.assertEqual(result, wav_bytes())
        request = mocked_urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://tts.example.test/speak")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-secret")
        self.assertIn(b'"language": "kannada"', request.data)
        self.assertIn(b'"speaker": "Anu"', request.data)
        self.assertIn(b'"style": "warm"', request.data)

    @patch.dict("os.environ", {
        "CHERRY_TTS_SERVICE_URL": "https://tts.example.test",
        "CHERRY_TTS_SERVICE_TOKEN": "test-secret",
    }, clear=True)
    @patch("tts_client.urlopen")
    def test_rejects_non_wav_response(self, mocked_urlopen):
        response = MagicMock()
        response.headers = {"Content-Type": "text/plain"}
        response.__enter__.return_value = response
        mocked_urlopen.return_value = response
        with self.assertRaisesRegex(TTSServiceError, "content type"):
            generate_speech("Hello", "english")

    @patch.dict("os.environ", {
        "CHERRY_TTS_SERVICE_URL": "https://tts.example.test",
        "CHERRY_TTS_SERVICE_TOKEN": "test-secret",
    }, clear=True)
    @patch("tts_client.urlopen")
    def test_rejects_invalid_wav(self, mocked_urlopen):
        response = MagicMock()
        response.headers = {"Content-Type": "audio/wav"}
        response.read.return_value = b"not-a-wave-file"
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
