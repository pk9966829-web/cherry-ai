"""OpenAI-compatible client for a local NVIDIA Nemotron multimodal server.

The default brain is Nemotron 3 Nano Omni, which accepts text, image, video,
and audio. Super VL and Bolt stay selectable through environment variables.
A public base URL is refused unless CHERRY_NEMOTRON_ALLOW_REMOTE is true, so a
local setting cannot silently ship screen frames off the machine. This module
never executes a desktop action.
"""
from __future__ import annotations

import base64
import json
import os
import re
from typing import Any, Mapping
from urllib.parse import urlparse

import requests

from local_model import loopback_base_url

DEFAULT_MODEL = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"
DEFAULT_BASE_URL = "http://127.0.0.1:8000/v1"
_PLACEHOLDER_KEYS = {"", "your_openai_api_key_here", "replace_me", "changeme", "null", "none"}

PLANNER_SYSTEM = (
    "You are the CHERRY AI live desktop planner. You watch downscaled screenshots "
    "and a streaming user transcript. Reply with one JSON object only, no markdown. "
    "Schema: {\"speak\": string, \"watching\": [{\"label\": string, \"x\": int, \"y\": int, "
    "\"w\": int, \"h\": int}], \"steps\": [{\"capability\": string, \"arguments\": object, "
    "\"title\": string}]}. Coordinates in watching are 0-1000 relative to the frame. "
    "Propose at most one input action per turn. After any click, type, or shortcut, "
    "the runtime will observe again. Use only these capabilities when acting: "
    "screen.observe, screen.capture_ocr, device.mouse.click, device.mouse.scroll, "
    "device.keyboard.shortcut, device.keyboard.type_text, device.app.launch, "
    "device.ui.click_named_element. Mouse click arguments are integer pixels "
    "{\"x\": int, \"y\": int, \"button\": \"left\"|\"right\"}. If the user is still speaking "
    "and the intent is incomplete, return steps: [] and keep watching. Never invent "
    "shell commands. Never claim an action already ran."
)


def _truthy(name: str, env: Mapping[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return str(source.get(name, "")).strip().lower() in {"1", "true", "yes", "on"}


def nemotron_base_url(value: str, *, allow_remote: bool = False) -> str | None:
    raw = (value or "").strip()
    if not raw:
        return None
    loopback = loopback_base_url(raw)
    if loopback:
        return loopback
    if not allow_remote:
        return None
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    path = parsed.path.rstrip("/") or "/v1"
    netloc = parsed.netloc
    return f"{parsed.scheme}://{netloc}{path}"


def nemotron_config(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    source = os.environ if env is None else env
    allow_remote = _truthy("CHERRY_NEMOTRON_ALLOW_REMOTE", source)
    base = nemotron_base_url(
        str(source.get("CHERRY_NEMOTRON_BASE_URL") or source.get("VOSI_LOCAL_BASE_URL") or DEFAULT_BASE_URL),
        allow_remote=allow_remote,
    )
    model = str(
        source.get("CHERRY_NEMOTRON_MODEL")
        or source.get("VOSI_LOCAL_MODEL_VISION")
        or source.get("VOSI_LOCAL_MODEL")
        or DEFAULT_MODEL
    ).strip()
    key = str(source.get("CHERRY_NEMOTRON_API_KEY") or source.get("VOSI_LOCAL_API_KEY") or "nemotron").strip()
    enabled = str(source.get("CHERRY_NEMOTRON_ENABLED", "true")).strip().lower() not in {"0", "false", "no", "off"}
    return {
        "enabled": enabled,
        "base_url": base,
        "model": model[:200],
        "api_key": key if key.lower() not in _PLACEHOLDER_KEYS else "nemotron",
        "allow_remote": allow_remote,
        "timeout_seconds": float(source.get("CHERRY_NEMOTRON_TIMEOUT_SECONDS") or 8),
    }


def _decode_json_object(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I).strip()
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, flags=re.S)
        if not match:
            return {}
        try:
            parsed = json.loads(match.group(0))
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}


class NemotronClient:
    """Thin OpenAI-compatible chat client with graceful degradation."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
        timeout_seconds: float | None = None,
        session: requests.Session | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        config = nemotron_config(env)
        self.enabled = bool(config["enabled"])
        self.base_url = (base_url or config["base_url"] or "").rstrip("/")
        self.model = model or str(config["model"])
        self.api_key = api_key or str(config["api_key"])
        self.timeout_seconds = float(timeout_seconds or config["timeout_seconds"])
        self.session = session or requests.Session()
        self.last_error: str | None = None
        self.reachable = False

    def status(self) -> dict[str, Any]:
        probe = self.probe()
        return {
            "enabled": self.enabled,
            "configured": bool(self.base_url and self.model),
            "reachable": probe["reachable"],
            "model": self.model,
            "base_url_loopback": bool(self.base_url and loopback_base_url(self.base_url)),
            "reason": probe["reason"],
            "fallback": "openai_or_local_provider",
        }

    def probe(self) -> dict[str, Any]:
        if not self.enabled:
            self.reachable = False
            return {"reachable": False, "reason": "disabled"}
        if not self.base_url:
            self.reachable = False
            return {"reachable": False, "reason": "base_url_must_be_loopback_or_explicit_remote"}
        try:
            response = self.session.get(
                self.base_url + "/models",
                headers=self._headers(),
                timeout=min(3.0, self.timeout_seconds),
            )
            self.reachable = response.status_code < 500
            self.last_error = None if self.reachable else f"http_{response.status_code}"
            return {
                "reachable": self.reachable,
                "reason": "ready" if self.reachable else self.last_error,
            }
        except requests.RequestException as exc:
            self.reachable = False
            self.last_error = type(exc).__name__
            return {"reachable": False, "reason": "unreachable"}

    def plan(
        self,
        *,
        jpeg_bytes: bytes | None,
        transcript: str,
        history: list[str] | None = None,
        audio_wav_bytes: bytes | None = None,
    ) -> dict[str, Any]:
        if not self.enabled or not self.base_url:
            return self._degraded("Nemotron is not configured.")
        content: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": (
                    "Streaming transcript (may be partial):\n"
                    + (transcript or "(none)")
                    + "\nRecent loop notes:\n"
                    + "\n".join((history or [])[-6:])
                ),
            }
        ]
        if jpeg_bytes:
            encoded = base64.b64encode(jpeg_bytes).decode("ascii")
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": "data:image/jpeg;base64," + encoded},
                }
            )
        if audio_wav_bytes:
            content.append(
                {
                    "type": "input_audio",
                    "input_audio": {
                        "data": base64.b64encode(audio_wav_bytes).decode("ascii"),
                        "format": "wav",
                    },
                }
            )
        payload = {
            "model": self.model,
            "temperature": 0.2,
            "max_tokens": 700,
            "messages": [
                {"role": "system", "content": PLANNER_SYSTEM},
                {"role": "user", "content": content},
            ],
        }
        try:
            response = self.session.post(
                self.base_url + "/chat/completions",
                headers=self._headers(),
                json=payload,
                timeout=self.timeout_seconds,
            )
        except requests.RequestException as exc:
            self.reachable = False
            self.last_error = type(exc).__name__
            return self._degraded("Local Nemotron server is unreachable.")
        if response.status_code >= 400:
            self.last_error = f"http_{response.status_code}"
            return self._degraded("Local Nemotron server rejected the planner request.")
        try:
            body = response.json()
        except ValueError:
            return self._degraded("Local Nemotron server returned non-JSON.")
        text = _message_text(body)
        parsed = _decode_json_object(text)
        self.reachable = True
        self.last_error = None
        return {
            "ok": True,
            "degraded": False,
            "speak": str(parsed.get("speak") or "")[:400],
            "watching": parsed.get("watching") if isinstance(parsed.get("watching"), list) else [],
            "steps": parsed.get("steps") if isinstance(parsed.get("steps"), list) else [],
            "raw_text": text[:2000],
            "model": self.model,
        }

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    def _degraded(self, reason: str) -> dict[str, Any]:
        return {
            "ok": False,
            "degraded": True,
            "speak": reason,
            "watching": [],
            "steps": [],
            "raw_text": "",
            "model": self.model,
            "reason": reason,
        }


def _message_text(body: Any) -> str:
    if not isinstance(body, dict):
        return ""
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text") or ""))
        return "".join(parts)
    return ""


class FallbackPlanner:
    """Use Nemotron when reachable; otherwise keep the existing provider path unused for actions."""

    def __init__(self, client: NemotronClient | None = None) -> None:
        self.client = client or NemotronClient()

    def plan(self, **kwargs: Any) -> dict[str, Any]:
        result = self.client.plan(**kwargs)
        if result.get("ok"):
            result["provider"] = "nemotron"
            return result
        result["provider"] = "none"
        result["fallback_note"] = (
            "Nemotron was unreachable. Existing OpenAI/local chat remains available "
            "for non-live requests; the live loop will not invent desktop actions."
        )
        return result
