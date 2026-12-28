"""RunPod Serverless Flex client for CHERRY AI cloud speech synthesis."""
from __future__ import annotations

import base64
import binascii
import json
import os
import re
import time
import urllib.error
import urllib.request


MAX_AUDIO_BYTES = 25 * 1024 * 1024
MAX_JOB_RESPONSE_BYTES = 36 * 1024 * 1024
_ENDPOINT_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{4,128}$")


class TTSUnavailable(RuntimeError):
    pass


class RunPodTTSClient:
    """Submits a queue job and polls its status; RunPod credentials stay server-side."""

    def __init__(
        self,
        api_key: str | None = None,
        endpoint_id: str | None = None,
        timeout: float | None = None,
        poll_interval: float | None = None,
    ):
        self.api_key = (api_key or os.getenv("RUNPOD_API_KEY", "")).strip()
        self.endpoint_id = (endpoint_id or os.getenv("RUNPOD_TTS_ENDPOINT_ID", "")).strip()
        self.timeout = timeout or float(os.getenv("RUNPOD_TTS_TIMEOUT_SECONDS", "360"))
        self.poll_interval = poll_interval or float(os.getenv("RUNPOD_TTS_POLL_INTERVAL_SECONDS", "1.5"))

    def _request(self, path: str, payload: dict | None = None) -> dict:
        if not self.api_key or not self.endpoint_id:
            raise TTSUnavailable("RunPod TTS is not configured.")
        if not _ENDPOINT_ID_PATTERN.fullmatch(self.endpoint_id):
            raise TTSUnavailable("RunPod TTS endpoint configuration is invalid.")
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            f"https://api.runpod.ai/v2/{self.endpoint_id}/{path}",
            data=body,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="GET" if body is None else "POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=min(self.timeout, 60)) as response:
                raw = response.read(MAX_JOB_RESPONSE_BYTES + 1)
                if len(raw) > MAX_JOB_RESPONSE_BYTES:
                    raise TTSUnavailable("RunPod returned an oversized job response.")
                result = json.loads(raw.decode("utf-8"))
                if not isinstance(result, dict):
                    raise TTSUnavailable("RunPod returned an invalid job response.")
                return result
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise TTSUnavailable("RunPod authentication failed.") from exc
            if exc.code == 429:
                raise TTSUnavailable("RunPod endpoint is rate limited.") from exc
            raise TTSUnavailable("RunPod TTS request failed.") from exc
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            if isinstance(exc, TTSUnavailable):
                raise
            raise TTSUnavailable("RunPod TTS could not be reached.") from exc

    def speak(
        self,
        text: str,
        language: str = "hindi",
        speaker: str = "Divya",
        style: str = "conversational",
    ) -> bytes:
        if not isinstance(text, str) or not text.strip() or len(text) > 800:
            raise TTSUnavailable("Text must contain 1 to 800 characters.")

        submitted = self._request("run", {"input": {
            "text": text.strip(),
            "language": language,
            "speaker": speaker,
            "style": style,
        }})
        job_id = submitted.get("id")
        if not isinstance(job_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", job_id):
            raise TTSUnavailable("RunPod did not return a valid job identifier.")

        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            status = self._request(f"status/{job_id}")
            state = status.get("status")
            if state == "COMPLETED":
                output = status.get("output")
                if not isinstance(output, dict) or output.get("content_type") != "audio/wav":
                    raise TTSUnavailable("RunPod completed without a valid WAV result.")
                encoded = output.get("audio_base64")
                if not isinstance(encoded, str):
                    raise TTSUnavailable("RunPod returned no audio payload.")
                try:
                    audio = base64.b64decode(encoded, validate=True)
                except (binascii.Error, ValueError) as exc:
                    raise TTSUnavailable("RunPod returned invalid audio data.") from exc
                if not audio.startswith(b"RIFF") or len(audio) > MAX_AUDIO_BYTES:
                    raise TTSUnavailable("RunPod returned an invalid or oversized WAV file.")
                return audio
            if state in {"FAILED", "CANCELLED", "TIMED_OUT"}:
                raise TTSUnavailable("RunPod TTS job did not complete successfully.")
            if state not in {"IN_QUEUE", "IN_PROGRESS"}:
                raise TTSUnavailable("RunPod returned an unknown job state.")
            time.sleep(self.poll_interval)

        raise TTSUnavailable("RunPod TTS job exceeded the configured time limit.")
