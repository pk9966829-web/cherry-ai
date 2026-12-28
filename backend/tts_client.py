"""Lightweight client for the separately hosted RunPod Serverless TTS worker.

Uses /run plus /status polling so cold starts do not depend on the shorter synchronous
response window. The main CHERRY backend never imports PyTorch or downloads model weights.
"""
from __future__ import annotations

import base64
import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urljoin
from urllib.request import Request, urlopen


class TTSServiceError(RuntimeError):
    """A safe, provider-independent TTS service failure."""


MAX_AUDIO_BYTES = 12 * 1024 * 1024
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
DEFAULT_TIMEOUT_SECONDS = 180


def _service_config() -> tuple[str, str, float]:
    endpoint_url = os.getenv("CHERRY_TTS_SERVICE_URL", "").strip().rstrip("/")
    endpoint_token = os.getenv("CHERRY_TTS_SERVICE_TOKEN", "").strip()
    try:
        timeout = float(os.getenv("CHERRY_TTS_TIMEOUT_SECONDS", str(DEFAULT_TIMEOUT_SECONDS)))
    except (TypeError, ValueError):
        raise TTSServiceError("TTS service timeout configuration is invalid.")
    if not endpoint_url or not endpoint_token:
        raise TTSServiceError("Cloud TTS service is not configured.")
    if timeout < 1 or timeout > 300:
        raise TTSServiceError("TTS service timeout must be between 1 and 300 seconds.")
    if not (endpoint_url.startswith("https://") or endpoint_url.startswith("http://127.0.0.1") or endpoint_url.startswith("http://localhost")):
        raise TTSServiceError("Cloud TTS service URL must use HTTPS.")
    return endpoint_url, endpoint_token, timeout


def is_tts_configured() -> bool:
    try:
        _service_config()
        return True
    except TTSServiceError:
        return False


def _request_json(url: str, token: str, timeout: float, method: str, payload: dict | None = None) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method=method,
    )
    try:
        with urlopen(request, timeout=min(timeout, 30)) as response:
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if content_type != "application/json":
                raise TTSServiceError("RunPod returned an unexpected response content type.")
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except HTTPError as exc:
        # Never retry a timed-out or 5xx POST: it may already have queued a billable job.
        raise TTSServiceError(f"Cloud TTS request failed with HTTP {exc.code}.") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise TTSServiceError("Cloud TTS service is unavailable.") from exc
    if len(raw) > MAX_RESPONSE_BYTES:
        raise TTSServiceError("Cloud TTS response exceeded the size limit.")
    try:
        result = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TTSServiceError("Cloud TTS returned an invalid response.") from exc
    if not isinstance(result, dict):
        raise TTSServiceError("Cloud TTS returned an invalid response.")
    return result


def _decode_audio(result: dict) -> bytes:
    if result.get("status") != "COMPLETED":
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


def generate_speech(
    text: str,
    language: str = "hindi",
    speaker: str = "auto",
    style: str = "neutral",
) -> bytes:
    endpoint_url, endpoint_token, timeout = _service_config()
    payload = {
        "input": {"text": text, "language": language, "speaker": speaker, "style": style},
        "policy": {
            "executionTimeout": int(timeout * 1000),
            "ttl": int(min(timeout + 120, 600) * 1000),
        },
    }
    job = _request_json(
        urljoin(endpoint_url + "/", "run"), endpoint_token, timeout, "POST", payload
    )
    job_id = job.get("id")
    if not isinstance(job_id, str) or not job_id or len(job_id) > 128:
        raise TTSServiceError("Cloud TTS did not return a valid job identifier.")

    deadline = time.monotonic() + timeout
    interval = 1.0
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            # Best-effort cancellation avoids leaving a slow job running after the client gives up.
            try:
                _request_json(
                    urljoin(endpoint_url + "/", f"cancel/{quote(job_id, safe='')}"),
                    endpoint_token, 10, "POST", {},
                )
            except TTSServiceError:
                pass
            raise TTSServiceError("Cloud TTS exceeded the configured generation timeout.")
        status = _request_json(
            urljoin(endpoint_url + "/", f"status/{quote(job_id, safe='')}"),
            endpoint_token, min(remaining, 30), "GET",
        )
        state = status.get("status")
        if state == "COMPLETED":
            return _decode_audio(status)
        if state in {"FAILED", "CANCELLED", "TIMED_OUT"}:
            raise TTSServiceError("Cloud TTS job did not complete successfully.")
        time.sleep(min(interval, max(0.0, remaining)))
        interval = min(interval * 2, 10.0)
