import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

import tts_api


class TTSApiTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(tts_api.router)
        self.client = TestClient(app)

    @patch("tts_api._authenticate_voice_device", side_effect=__import__("fastapi").HTTPException(401, "Pair device"))
    def test_unpaired_request_is_rejected_before_cloud_call(self, _auth):
        response = self.client.post("/tts/speak", json={"text": "Hello"})
        self.assertEqual(response.status_code, 401)

    @patch("tts_api.generate_speech", return_value=b"RIFF0000WAVE")
    @patch("tts_api._authenticate_voice_device", return_value={"device_id": "device-test"})
    def test_paired_request_returns_wav_and_forwards_voice_controls(self, _auth, speak):
        response = self.client.post(
            "/tts/speak",
            headers={"Authorization": "Bearer paired-device-token"},
            json={"text": "ನಮಸ್ಕಾರ", "language": "kannada", "speaker": "Anu", "style": "warm"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "audio/wav")
        speak.assert_called_once_with("ನಮಸ್ಕಾರ", "kannada", "Anu", "warm")

    def test_rejects_unsupported_language(self):
        response = self.client.post(
            "/tts/speak",
            headers={"Authorization": "Bearer paired-device-token"},
            json={"text": "Hello", "language": "unsupported"},
        )
        self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
