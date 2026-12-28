"""Lightweight service-to-service client for the CHERRY AI cloud TTS worker."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from urllib.parse import urlsplit


MAX_AUDIO_BYTES = 25 * 1024 * 1024
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class TTSUnavailable(RuntimeError):
    pass


class CloudTTSClient:
    def __init__(self, base_url: str | None = None, token: str | None = None, timeout: float | None = None):
        self.base_url = (base_url or os.getenv("CHERRY_TTS_URL", "")).strip().rstrip("/")
        self.token = (token or os.getenv("CHERRY_TTS_SERVICE_TOKEN", "")).strip()
        self.timeout = timeout or float(os.getenv("CHERRY_TTS_TIMEOUT_SECONDS", "180"))

    def speak(self, text: str, language: str = "hindi", speaker: str = "Divya", style: str = "conversational") -> bytes:
        if not self.base_url or not self.token:
            raise TTSUnavailable("Cloud TTS is not configured.")
        parsed = urlsplit(self.base_url)
        if (
            parsed.scheme != "https" and parsed.hostname not in LOCAL_HOSTS
        ) or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise TTSUnavailable("Cloud TTS must use a valid HTTPS service URL.")
        payload = json.dumps({
            "text": text,
            "language": language,
            "speaker": speaker,
            "style": style,
        }).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/v1/speak",
            data=payload,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
                "Accept": "audio/wav",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                content_type = response.headers.get("Content-Type", "")
                audio = response.read(MAX_AUDIO_BYTES + 1)
                if response.status != 200 or not content_type.startswith("audio/wav") or not audio:
                    raise TTSUnavailable("Cloud TTS returned an invalid audio response.")
                if len(audio) > MAX_AUDIO_BYTES:
                    raise TTSUnavailable("Cloud TTS audio response exceeded the size limit.")
                return audio
        except urllib.error.HTTPError as exc:
            # Never include response bodies; the worker may expose internal diagnostics.
            if exc.code in (401, 403):
                raise TTSUnavailable("Cloud TTS authentication failed.") from exc
            if exc.code == 429:
                raise TTSUnavailable("Cloud TTS is busy. Retry shortly.") from exc
            raise TTSUnavailable("Cloud TTS generation failed.") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TTSUnavailable("Cloud TTS could not be reached.") from exc
