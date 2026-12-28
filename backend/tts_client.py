"""Lightweight client for the separately hosted RunPod Serverless TTS worker.

The main CHERRY backend never imports PyTorch or downloads the speech model.
"""
from __future__ import annotations

import base64
import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen


class TTSServiceError(RuntimeError):
    """A safe, provider-independent TTS service failure."""


MAX_AUDIO_BYTES = 12 * 1024 * 1024
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
DEFAULT_TIMEOUT_SECONDS = 120


def _service_config() -> tuple[str, str, float]:
    endpoint_url = os.getenv("CHERRY_TTS_SERVICE_URL", "").strip().rstrip("/")
    endpoint_token = os.getenv("CHERRY_TTS_SERVICE_TOKEN", "").strip()
    try:
        timeout = float(os.getenv("CHERRY_TTS_TIMEOUT_SECONDS", str(DEFAULT_TIMEOUT_SECONDS)))
    except (TypeError, ValueError):
        raise TTSServiceError("TTS service timeout configuration is invalid.")
    if not endpoint_url or not endpoint_token:
        raise TTSServiceError("Cloud TTS service is not configured.")
    if timeout < 1 or timeout > 180:
        raise TTSServiceError("TTS service timeout must be between 1 and 180 seconds.")
    if not (endpoint_url.startswith("https://") or endpoint_url.startswith("http://127.0.0.1") or endpoint_url.startswith("http://localhost")):
        raise TTSServiceError("Cloud TTS service URL must use HTTPS.")
    return endpoint_url, endpoint_token, timeout


def is_tts_configured() -> bool:
    try:
        _service_config()
        return True
    except TTSServiceError:
        return False


def generate_speech(
    text: str,
    language: str = "hindi",
    speaker: str = "auto",
    style: str = "neutral",
) -> bytes:
    endpoint_url, endpoint_token, timeout = _service_config()
    payload = json.dumps(
        {"input": {"text": text, "language": language, "speaker": speaker, "style": style}},
        ensure_ascii=False,
    ).encode("utf-8")
    request = Request(
        urljoin(endpoint_url + "/", "runsync"),
        data=payload,
        headers={
            "Authorization": f"Bearer {endpoint_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if content_type != "application/json":
                raise TTSServiceError("RunPod returned an unexpected response content type.")
            response_bytes = response.read(MAX_RESPONSE_BYTES + 1)
    except HTTPError as exc:
        raise TTSServiceError(f"Cloud TTS request failed with HTTP {exc.code}.") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise TTSServiceError("Cloud TTS service is unavailable.") from exc

    if len(response_bytes) > MAX_RESPONSE_BYTES:
        raise TTSServiceError("Cloud TTS response exceeded the size limit.")
    try:
        result = json.loads(response_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TTSServiceError("Cloud TTS returned an invalid response.") from exc
    if not isinstance(result, dict) or result.get("status") != "COMPLETED":
        raise TTSServiceError("Cloud TTS job did not complete successfully.")
    output = result.get("output")
    if not isinstance(output, dict) or output.get("content_type") != "audio/wav":
        raise TTSServiceError("Cloud TTS returned an unexpected audio format.")
    encoded_audio = output.get("audio_base64")
    if not isinstance(encoded_audio, str):
        raise TTSServiceError("Cloud TTS response did not contain audio.")
    try:
        audio = base64.b64decode(encoded_audio, validate=True)
    except (ValueError, base64.binascii.Error) as exc:
        raise TTSServiceError("Cloud TTS returned invalid encoded audio.") from exc
    if len(audio) > MAX_AUDIO_BYTES:
        raise TTSServiceError("Cloud TTS audio exceeded the response size limit.")
    if len(audio) < 12 or audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
        raise TTSServiceError("Cloud TTS returned invalid WAV audio.")
    return audio
