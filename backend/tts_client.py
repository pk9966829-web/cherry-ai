"""Lightweight client for the separately hosted CHERRY AI Indic Parler-TTS service.

The main CHERRY backend never imports PyTorch or downloads the speech model.
"""
from __future__ import annotations

import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen


class TTSServiceError(RuntimeError):
    """A safe, provider-independent TTS service failure."""


MAX_AUDIO_BYTES = 12 * 1024 * 1024
DEFAULT_TIMEOUT_SECONDS = 90


def _service_config() -> tuple[str, str, float]:
    base_url = os.getenv("CHERRY_TTS_SERVICE_URL", "").strip().rstrip("/")
    token = os.getenv("CHERRY_TTS_SERVICE_TOKEN", "").strip()
    try:
        timeout = float(os.getenv("CHERRY_TTS_TIMEOUT_SECONDS", str(DEFAULT_TIMEOUT_SECONDS)))
    except (TypeError, ValueError):
        raise TTSServiceError("TTS service timeout configuration is invalid.")
    if not base_url or not token:
        raise TTSServiceError("Cloud TTS service is not configured.")
    if timeout < 1 or timeout > 180:
        raise TTSServiceError("TTS service timeout must be between 1 and 180 seconds.")
    if not (base_url.startswith("https://") or base_url.startswith("http://127.0.0.1") or base_url.startswith("http://localhost")):
        raise TTSServiceError("Cloud TTS service URL must use HTTPS.")
    return base_url, token, timeout


def is_tts_configured() -> bool:
    try:
        _service_config()
        return True
    except TTSServiceError:
        return False


def generate_speech(text: str, language: str = "hindi", speaker: str = "auto", style: str = "neutral") -> bytes:
    base_url, token, timeout = _service_config()
    payload = json.dumps(
        {"text": text, "language": language, "speaker": speaker, "style": style},
        ensure_ascii=False,
    ).encode("utf-8")
    request = Request(
        urljoin(base_url + "/", "speak"),
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "audio/wav",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if content_type not in {"audio/wav", "audio/x-wav"}:
                raise TTSServiceError("Cloud TTS returned an unexpected content type.")
            audio = response.read(MAX_AUDIO_BYTES + 1)
    except HTTPError as exc:
        # Do not forward remote error bodies; they may contain internal details.
        raise TTSServiceError(f"Cloud TTS request failed with HTTP {exc.code}.") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise TTSServiceError("Cloud TTS service is unavailable.") from exc

    if len(audio) > MAX_AUDIO_BYTES:
        raise TTSServiceError("Cloud TTS audio exceeded the response size limit.")
    if len(audio) < 12 or audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
        raise TTSServiceError("Cloud TTS returned invalid WAV audio.")
    return audio
