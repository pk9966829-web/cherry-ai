"""Streaming ASR for the live loop.

VOSI_ASR_PROVIDER=browser|local|nvidia. Browser speech stays in the panel.
Hosted NVIDIA uses the existing VOSI_NVIDIA_* chain. Keys are never logged.
"""
from __future__ import annotations

import base64
import os
from typing import Any, Mapping

import requests

from local_model import loopback_base_url


def asr_config(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    source = os.environ if env is None else env
    provider = str(source.get("VOSI_ASR_PROVIDER") or "browser").strip().lower() or "browser"
    if provider not in {"browser", "local", "nvidia"}:
        provider = "browser"
    model = str(source.get("VOSI_ASR_MODEL") or "").strip()
    if provider == "nvidia" and not model:
        model = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"
    base = str(source.get("VOSI_NVIDIA_BASE_URL") or "https://integrate.api.nvidia.com/v1").strip()
    key = str(source.get("VOSI_NVIDIA_API_KEY") or "").strip()
    if provider == "local":
        base = str(source.get("VOSI_LOCAL_BASE_URL") or "http://127.0.0.1:11434/v1").strip()
        key = str(source.get("VOSI_LOCAL_API_KEY") or "ollama").strip()
        model = model or str(source.get("VOSI_LOCAL_MODEL") or "").strip()
    return {
        "provider": provider,
        "model": model,
        "base_url": base,
        "api_key_configured": bool(key) and key.lower() not in {"", "changeme", "replace_me"},
        "api_key": key,
    }


def transcribe_wav_chunk(wav_bytes: bytes, env: Mapping[str, str] | None = None) -> dict[str, Any]:
    config = asr_config(env)
    if config["provider"] == "browser":
        return {"ok": False, "text": "", "reason": "browser_asr_posts_transcripts", "provider": "browser"}
    if not wav_bytes:
        return {"ok": False, "text": "", "reason": "empty_audio", "provider": config["provider"]}
    if config["provider"] == "nvidia" and not config["api_key_configured"]:
        return {"ok": False, "text": "", "reason": "nvidia_api_key_missing", "provider": "nvidia"}
    if config["provider"] == "local" and not loopback_base_url(config["base_url"]):
        return {"ok": False, "text": "", "reason": "local_asr_must_be_loopback", "provider": "local"}
    payload = {
        "model": config["model"],
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": "Transcribe this audio. Reply with the transcript text only."},
                {"type": "input_audio", "input_audio": {"data": base64.b64encode(wav_bytes).decode("ascii"), "format": "wav"}},
            ],
        }],
        "max_tokens": 200,
        "temperature": 0,
    }
    response = None
    last_reason = "asr_unreachable"
    for attempt in range(2):
        try:
            response = requests.post(
                config["base_url"].rstrip("/") + "/chat/completions",
                headers={"Authorization": f"Bearer {config['api_key']}", "Content-Type": "application/json"},
                json=payload,
                timeout=12,
            )
        except requests.Timeout:
            last_reason = "asr_timeout"
            response = None
        except requests.RequestException:
            last_reason = "asr_unreachable"
            response = None
        if response is not None and response.status_code not in {429, 503}:
            break
        if response is not None:
            last_reason = f"http_{response.status_code}"
        if attempt == 0:
            continue
    if response is None:
        return {"ok": False, "text": "", "reason": last_reason, "provider": config["provider"]}
    if response.status_code >= 400:
        return {"ok": False, "text": "", "reason": f"http_{response.status_code}", "provider": config["provider"]}
    try:
        body = response.json()
        text = str(body["choices"][0]["message"]["content"] or "").strip()
    except Exception:
        return {"ok": False, "text": "", "reason": "asr_bad_response", "provider": config["provider"]}
    return {"ok": bool(text), "text": text[:2000], "provider": config["provider"], "final": False}
