"""OpenAI-compatible planner client for the existing VOSI provider chain.

The live loop reads the same VOSI_PROVIDER_CHAIN / VOSI_<NAME>_API_KEY /
VOSI_<NAME>_BASE_URL / VOSI_<NAME>_MODEL settings as companion_brain.
Hosted NVIDIA uses VOSI_NVIDIA_*. A text-only chain model such as
Nemotron Lightning is kept for chat; frames use optional
VOSI_NVIDIA_VISION_MODEL, then OCR text if that vision model is unset or
unavailable. Keys are never logged. This module never executes a desktop action.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import subprocess
import time
from typing import Any, Mapping
from urllib.parse import urlparse

import requests

from local_model import loopback_base_url

LOGGER = logging.getLogger("cherry_ai.nemotron")

NVIDIA_HOSTED_BASE_URL = "https://integrate.api.nvidia.com/v1"
NVIDIA_HOSTED_HOSTS = frozenset({"integrate.api.nvidia.com"})
DEFAULT_NVIDIA_MODEL = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"
DEFAULT_SUPER_VL_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
DEFAULT_LIGHTNING_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
DEFAULT_LOCAL_BASE_URL = "http://127.0.0.1:8000/v1"
HOSTED_VISION_MODELS = (
    DEFAULT_NVIDIA_MODEL,
    DEFAULT_SUPER_VL_MODEL,
)
_TEXT_ONLY_HINTS = ("lightning", "embed", "reward", "guard")
_PLACEHOLDER_KEYS = {
    "",
    "your_openai_api_key_here",
    "your_nvidia_api_key_here",
    "replace_me",
    "changeme",
    "null",
    "none",
}
_PROVIDERS = ("nvidia", "local", "openai", "groq", "openrouter")

PLANNER_SYSTEM = (
    "You are the CHERRY AI live desktop planner. You watch downscaled screenshots "
    "and a streaming user transcript. Reply with one JSON object only, no markdown. "
    "Schema: {\"speak\": string, \"watching\": [{\"label\": string, \"x\": int, \"y\": int, "
    "\"w\": int, \"h\": int}], \"steps\": [{\"capability\": string, \"arguments\": object, "
    "\"title\": string}]}. Coordinates in watching are 0-1000 relative to the frame. "
    "If the user has not asked for an action, suggest only and return steps: []. "
    "Use remembered preferences when they are listed. For a request that names two apps, "
    "finish the first app before switching. Propose at most one input action per turn. After any click, type, or shortcut, "
    "the runtime will observe again. Use only these capabilities when acting: "
    "screen.observe, screen.capture_ocr, device.mouse.click, device.mouse.scroll, "
    "device.keyboard.shortcut, device.keyboard.type_text, device.app.launch, "
    "device.app.wait_foreground, device.browser.open_url, device.browser.find, "
    "device.window.list, device.window.focus, device.clipboard.read, "
    "device.clipboard.write, device.dialog.respond, device.dialog.file, "
    "device.ui.click_named_element. Mouse click arguments are integer pixels "
    "{\"x\": int, \"y\": int, \"button\": \"left\"|\"right\"}. If the user is still speaking "
    "and the intent is incomplete, return steps: [] and keep watching. Never invent "
    "shell commands. Never claim an action already ran."
)


def _truthy(name: str, env: Mapping[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return str(source.get(name, "")).strip().lower() in {"1", "true", "yes", "on"}


def _clean_key(value: str | None) -> str:
    key = str(value or "").strip()
    if key.lower() in _PLACEHOLDER_KEYS:
        return ""
    return key


def _normalize_url(value: str) -> str | None:
    raw = (value or "").strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    path = parsed.path.rstrip("/")
    if path in {"", "/"}:
        path = "/v1"
    return f"{parsed.scheme}://{parsed.netloc}{path}"


def nemotron_base_url(value: str, *, allow_remote: bool = False) -> str | None:
    """Accept loopback always; accept NVIDIA hosted or other remotes when allowed."""
    raw = (value or "").strip()
    if not raw:
        return None
    loopback = loopback_base_url(raw)
    if loopback:
        return loopback
    normalized = _normalize_url(raw)
    if not normalized:
        return None
    host = (urlparse(normalized).hostname or "").lower()
    if host in NVIDIA_HOSTED_HOSTS and urlparse(normalized).scheme == "https":
        return normalized
    if allow_remote:
        return normalized
    return None


def _env_get(source: Mapping[str, str], *names: str) -> str:
    for name in names:
        value = str(source.get(name) or "").strip()
        if value:
            return value
    return ""


def _prefix_for(name: str) -> str:
    return "VOSI_" + re.sub(r"[^A-Z0-9]", "_", name.upper())


def model_supports_vision(model: str, modalities: str = "") -> bool:
    declared = {part.strip().lower() for part in modalities.split(",") if part.strip()}
    if declared:
        return bool(declared & {"vision", "image", "video", "omni"})
    lowered = (model or "").strip().lower()
    if not lowered:
        return False
    if any(hint in lowered for hint in _TEXT_ONLY_HINTS) and not any(
        token in lowered for token in ("omni", "-vl", "vl-", "vision", "vlm")
    ):
        return False
    return any(token in lowered for token in ("omni", "-vl", "vl-", "vision", "vlm", "gpt-4o", "gemini"))


def configured_providers(env: Mapping[str, str] | None = None) -> list[dict[str, str]]:
    """Same chain rules as companion_brain._provider_candidates, without logging keys."""
    source = os.environ if env is None else env
    chain = [name.strip().lower() for name in str(source.get("VOSI_PROVIDER_CHAIN") or "").split(",") if name.strip()]
    providers: list[dict[str, str]] = []
    for name in chain:
        prefix = _prefix_for(name)
        key = _clean_key(_env_get(source, prefix + "_API_KEY", "NVIDIA_API_KEY" if name == "nvidia" else ""))
        base_url = _env_get(source, prefix + "_BASE_URL", "NVIDIA_BASE_URL" if name == "nvidia" else "")
        model = _env_get(source, prefix + "_MODEL", "NVIDIA_MODEL" if name == "nvidia" else "")
        if name == "nvidia":
            base_url = base_url or NVIDIA_HOSTED_BASE_URL
        if key and base_url and model:
            providers.append({
                "name": name,
                "api_key": key,
                "base_url": base_url,
                "model": model,
                "vision_model": _env_get(source, prefix + "_VISION_MODEL"),
                "modalities": _env_get(source, prefix + "_MODALITIES"),
            })
    key = _clean_key(str(source.get("OPENAI_API_KEY") or ""))
    if key:
        providers.append({
            "name": "default",
            "api_key": key,
            "base_url": str(source.get("OPENAI_BASE_URL") or "http://localhost:20128/v1").strip(),
            "model": str(source.get("VOSI_MODEL") or "gemini/gemini-2.5-flash").strip(),
            "vision_model": "",
            "modalities": "",
        })
    local_model = str(source.get("VOSI_LOCAL_MODEL") or source.get("CHERRY_NEMOTRON_MODEL") or "").strip()
    local_url = str(source.get("VOSI_LOCAL_BASE_URL") or source.get("CHERRY_NEMOTRON_BASE_URL") or "").strip()
    if local_model and (local_url or not chain):
        providers.append({
            "name": "local",
            "api_key": _clean_key(str(source.get("VOSI_LOCAL_API_KEY") or source.get("CHERRY_NEMOTRON_API_KEY") or "nemotron")) or "nemotron",
            "base_url": local_url or DEFAULT_LOCAL_BASE_URL,
            "model": local_model,
            "vision_model": str(source.get("VOSI_LOCAL_MODEL_VISION") or "").strip(),
            "modalities": "",
        })
    unique: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for provider in providers:
        fingerprint = hashlib.sha256(provider["api_key"].encode("utf-8")).hexdigest()
        identity = (provider["base_url"].rstrip("/"), provider["model"], fingerprint)
        if identity not in seen:
            seen.add(identity)
            unique.append(provider)
    return unique


def selected_provider(env: Mapping[str, str] | None = None) -> str:
    providers = configured_providers(env)
    if providers:
        return providers[0]["name"]
    source = os.environ if env is None else env
    requested = str(source.get("CHERRY_MODEL_PROVIDER") or "").strip().lower()
    if requested:
        return requested
    return "local"


def vision_model_for(provider: Mapping[str, str], env: Mapping[str, str] | None = None) -> str | None:
    source = os.environ if env is None else env
    explicit = str(provider.get("vision_model") or "").strip()
    if provider.get("name") == "nvidia" and not explicit:
        explicit = _env_get(source, "VOSI_NVIDIA_VISION_MODEL")
    if explicit:
        return explicit[:200]
    model = str(provider.get("model") or "")
    if model_supports_vision(model, str(provider.get("modalities") or "")):
        return model
    if provider.get("name") == "nvidia":
        return DEFAULT_NVIDIA_MODEL
    return None


def ocr_jpeg_text(jpeg_bytes: bytes | None, *, max_chars: int = 1500) -> str:
    """Best-effort local OCR. Failure returns empty text; frames are not retained."""
    if not jpeg_bytes:
        return ""
    command = os.getenv("TESSERACT_CMD", "").strip() or "tesseract"
    try:
        completed = subprocess.run(
            [command, "stdin", "stdout", "--oem", "3", "--psm", "6"],
            input=jpeg_bytes,
            capture_output=True,
            timeout=8,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if completed.returncode != 0:
        return ""
    text = completed.stdout.decode("utf-8", errors="replace")
    return " ".join(text.split())[:max_chars]


def _hosted_nvidia_url(value: str) -> str | None:
    normalized = _normalize_url(value) or NVIDIA_HOSTED_BASE_URL
    host = (urlparse(normalized).hostname or "").lower()
    if host in NVIDIA_HOSTED_HOSTS and urlparse(normalized).scheme == "https":
        return normalized
    return None


def provider_config(env: Mapping[str, str] | None = None, provider: str | None = None) -> dict[str, Any]:
    source = dict(os.environ if env is None else env)
    timeout = float(source.get("CHERRY_NEMOTRON_TIMEOUT_SECONDS") or source.get("CHERRY_PLANNER_TIMEOUT_SECONDS") or 12)
    enabled = str(source.get("CHERRY_NEMOTRON_ENABLED", "true")).strip().lower() not in {"0", "false", "no", "off"}
    providers = configured_providers(source)
    chosen = None
    wanted = (provider or "").strip().lower()
    if wanted:
        chosen = next((item for item in providers if item["name"] == wanted), None)
    if chosen is None and providers:
        chosen = providers[0]
    if chosen is None:
        chosen = {
            "name": "local",
            "api_key": "nemotron",
            "base_url": str(source.get("VOSI_LOCAL_BASE_URL") or source.get("CHERRY_NEMOTRON_BASE_URL") or DEFAULT_LOCAL_BASE_URL),
            "model": str(source.get("VOSI_LOCAL_MODEL") or DEFAULT_NVIDIA_MODEL),
            "vision_model": str(source.get("VOSI_LOCAL_MODEL_VISION") or ""),
            "modalities": "",
        }
    base = chosen["base_url"]
    hosted = not bool(loopback_base_url(base))
    if chosen["name"] == "nvidia":
        loopback = loopback_base_url(base)
        if loopback:
            base = loopback
            hosted = False
        else:
            hosted_url = _hosted_nvidia_url(base) or (
                nemotron_base_url(base, allow_remote=True) if _truthy("CHERRY_NEMOTRON_ALLOW_REMOTE", source) else None
            )
            base = hosted_url or NVIDIA_HOSTED_BASE_URL
            hosted = True
    elif loopback_base_url(base):
        base = loopback_base_url(base) or base
        hosted = False
    else:
        # Hosted chain providers such as Groq/NVIDIA keep their configured HTTPS URL.
        base = _normalize_url(base) or base
    plan_interval = float(source.get("CHERRY_PLANNER_MIN_INTERVAL") or (0.8 if hosted else 0.35))
    vision = vision_model_for(chosen, source)
    return {
        "provider": chosen["name"],
        "enabled": enabled,
        "base_url": base,
        "model": str(chosen["model"])[:200],
        "vision_model": vision,
        "text_only": not model_supports_vision(str(chosen["model"]), str(chosen.get("modalities") or "")),
        "api_key": chosen["api_key"],
        "api_key_configured": bool(_clean_key(chosen["api_key"])),
        "allow_remote": hosted,
        "hosted": hosted,
        "timeout_seconds": timeout,
        "plan_interval_seconds": max(0.2, plan_interval),
        "max_retries": int(source.get("CHERRY_PLANNER_MAX_RETRIES") or 3),
        "chain": [item["name"] for item in providers],
    }


def nemotron_config(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Backward-compatible alias used by earlier live-loop callers."""
    return provider_config(env)


def fallback_provider_order(env: Mapping[str, str] | None = None) -> list[str]:
    names = [item["name"] for item in configured_providers(env)]
    return names or [selected_provider(env)]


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


def resize_jpeg_for_planner(jpeg_bytes: bytes | None, *, max_width: int = 1024, max_height: int = 576) -> bytes | None:
    """Downscale planner frames so hosted requests stay small. Capture FPS is unchanged."""
    if not jpeg_bytes:
        return None
    try:
        from io import BytesIO

        from PIL import Image
    except ImportError:
        return jpeg_bytes
    try:
        image = Image.open(BytesIO(jpeg_bytes))
        image = image.convert("RGB")
        image.thumbnail((max_width, max_height))
        out = BytesIO()
        image.save(out, format="JPEG", quality=65, optimize=True)
        return out.getvalue()
    except Exception:
        return jpeg_bytes


class NemotronClient:
    """OpenAI-compatible chat client with hosted backoff and graceful degradation."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
        timeout_seconds: float | None = None,
        session: requests.Session | None = None,
        env: Mapping[str, str] | None = None,
        provider: str | None = None,
    ) -> None:
        config = provider_config(env, provider=provider)
        self.provider = str(config["provider"])
        self.enabled = bool(config["enabled"])
        self.base_url = (base_url or config["base_url"] or "").rstrip("/")
        self.model = model or str(config["model"])
        self.vision_model = str(config.get("vision_model") or "") or None
        self.text_only = bool(config.get("text_only"))
        self.chain = list(config.get("chain") or [self.provider])
        self.api_key = api_key if api_key is not None else str(config["api_key"] or "")
        self.timeout_seconds = float(timeout_seconds or config["timeout_seconds"])
        self.hosted = bool(config["hosted"] or (self.base_url and not loopback_base_url(self.base_url)))
        self.plan_interval_seconds = float(config["plan_interval_seconds"])
        self.max_retries = max(1, int(config["max_retries"]))
        self.session = session or requests.Session()
        self.last_error: str | None = None
        self.reachable = False
        self._cooldown_until = 0.0
        self._probe_cache: dict[str, Any] | None = None
        self._probe_cached_at = 0.0

    def public_status(self) -> dict[str, Any]:
        probe = self.probe()
        return {
            "provider": self.provider,
            "enabled": self.enabled,
            "configured": bool(self.base_url and self.model and (self.api_key or self.provider == "local")),
            "api_key_configured": bool(self.api_key) and self.api_key.lower() not in _PLACEHOLDER_KEYS,
            "reachable": probe["reachable"],
            "model": self.model,
            "vision_model": self.vision_model,
            "text_only": self.text_only,
            "chain": self.chain,
            "hosted": self.hosted,
            "base_url_loopback": bool(self.base_url and loopback_base_url(self.base_url)),
            "plan_interval_seconds": self.plan_interval_seconds,
            "reason": probe["reason"],
            "fallback": "openai_or_local_provider",
        }

    def status(self) -> dict[str, Any]:
        return self.public_status()

    def probe(self) -> dict[str, Any]:
        now = time.monotonic()
        if self._probe_cache is not None and now - self._probe_cached_at < 8.0:
            return dict(self._probe_cache)
        result = self._probe_uncached()
        self._probe_cache = dict(result)
        self._probe_cached_at = now
        return result

    def _probe_uncached(self) -> dict[str, Any]:
        if not self.enabled:
            self.reachable = False
            return {"reachable": False, "reason": "disabled"}
        if not self.base_url:
            self.reachable = False
            return {"reachable": False, "reason": "base_url_missing_or_not_allowed"}
        if self.provider != "local" and not self.api_key:
            self.reachable = False
            return {"reachable": False, "reason": f"{self.provider}_api_key_missing"}
        try:
            response = self.session.get(
                self.base_url + "/models",
                headers=self._headers(),
                timeout=min(4.0, self.timeout_seconds),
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
        attach_image: bool = True,
        ocr_text: str = "",
        model: str | None = None,
        on_partial: Any = None,
        cancel: Any = None,
        stream: bool | None = None,
    ) -> dict[str, Any]:
        if not self.enabled or not self.base_url:
            return self._degraded("Planner provider is not configured.")
        if self.provider not in {"local"} and not self.api_key:
            return self._degraded(f"{self.provider} API key is not configured.")
        now = time.monotonic()
        if now < self._cooldown_until:
            return self._degraded("Planner is cooling down after a rate limit.")
        request_model = (model or self.model).strip()
        sampled = resize_jpeg_for_planner(jpeg_bytes) if (self.hosted and attach_image) else jpeg_bytes
        prompt = (
            "Streaming transcript (may be partial):\n"
            + (transcript or "(none)")
            + "\nRecent loop notes:\n"
            + "\n".join((history or [])[-6:])
        )
        if ocr_text:
            prompt += "\nLocal OCR text from the latest consented frame:\n" + ocr_text[:1500]
        content: list[dict[str, Any]] | str
        if attach_image and sampled:
            content = [{"type": "text", "text": prompt}]
            encoded = base64.b64encode(sampled).decode("ascii")
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": "data:image/jpeg;base64," + encoded},
                }
            )
        else:
            content = prompt
        audio_enabled = str(os.getenv("VOSI_NVIDIA_AUDIO", "")).strip().lower() in {"1", "true", "yes", "on"}
        if audio_wav_bytes and request_model == DEFAULT_NVIDIA_MODEL and (audio_enabled or self.provider != "nvidia"):
            if isinstance(content, str):
                content = [{"type": "text", "text": content}]
            content.append(
                {
                    "type": "input_audio",
                    "input_audio": {
                        "data": base64.b64encode(audio_wav_bytes).decode("ascii"),
                        "format": "wav",
                    },
                }
            )
        payload: dict[str, Any] = {
            "model": request_model,
            "temperature": 0.2,
            "max_tokens": 700,
            "messages": [
                {"role": "system", "content": PLANNER_SYSTEM},
                {"role": "user", "content": content},
            ],
        }
        if self.provider == "nvidia" and request_model == DEFAULT_NVIDIA_MODEL:
            payload["reasoning_budget"] = 256
        if self.provider == "nvidia" and request_model == DEFAULT_SUPER_VL_MODEL:
            payload["reasoning_effort"] = "low"
        use_stream = stream if stream is not None else str(os.getenv("VOSI_PLANNER_STREAM", "true")).strip().lower() not in {"0", "false", "no", "off"}
        if use_stream:
            payload["stream"] = True
            text = self._stream_text(payload, on_partial=on_partial, cancel=cancel)
            if text is None and self.last_error != "cancelled":
                payload.pop("stream", None)
                response = self._post_with_backoff(payload)
                if response is None:
                    return self._degraded(self.last_error or "Planner request failed.")
                if response.status_code >= 400:
                    self.last_error = f"http_{response.status_code}"
                    return self._degraded("Planner server rejected the request.")
                try:
                    body = response.json()
                except ValueError:
                    return self._degraded("Planner server returned non-JSON.")
                text = _message_text(body)
            elif text is None:
                return self._degraded(self.last_error or "Planner stream failed.")
            parsed = _decode_json_object(text)
            if not parsed:
                from live_stream import parse_partial_plan
                parsed = parse_partial_plan(text)
        else:
            response = self._post_with_backoff(payload)
            if response is None:
                return self._degraded(self.last_error or "Planner request failed.")
            if response.status_code >= 400:
                self.last_error = f"http_{response.status_code}"
                return self._degraded("Planner server rejected the request.")
            try:
                body = response.json()
            except ValueError:
                return self._degraded("Planner server returned non-JSON.")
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
            "model": request_model,
            "provider": self.provider,
            "used_image": bool(attach_image and sampled),
            "used_ocr": bool(ocr_text),
        }

    def _stream_text(self, payload: dict[str, Any], *, on_partial: Any = None, cancel: Any = None) -> str | None:
        from live_stream import iter_sse_deltas, parse_partial_plan

        delay = 0.4
        for attempt in range(self.max_retries):
            if callable(cancel) and cancel():
                self.last_error = "cancelled"
                return None
            try:
                response = self.session.post(
                    self.base_url + "/chat/completions",
                    headers={**self._headers(), "Accept": "text/event-stream"},
                    json=payload,
                    timeout=self.timeout_seconds,
                    stream=True,
                )
            except requests.RequestException:
                self.last_error = "Planner endpoint is unreachable."
                if attempt + 1 >= self.max_retries:
                    return None
                time.sleep(delay)
                delay = min(delay * 2, 4.0)
                continue
            if response.status_code in {429, 503}:
                self.last_error = f"http_{response.status_code}"
                response.close()
                if attempt + 1 >= self.max_retries:
                    self._cooldown_until = time.monotonic() + delay
                    return None
                time.sleep(delay)
                delay = min(delay * 2, 4.0)
                continue
            if response.status_code >= 400:
                self.last_error = f"http_{response.status_code}"
                response.close()
                return None
            content_type = str(response.headers.get("Content-Type") or "")
            if "text/event-stream" not in content_type:
                try:
                    body = response.json()
                except ValueError:
                    response.close()
                    self.last_error = "Planner server returned non-JSON."
                    return None
                response.close()
                text = _message_text(body)
                if callable(on_partial) and text:
                    on_partial(parse_partial_plan(text))
                self.reachable = True
                self.last_error = None
                return text
            chunks: list[str] = []
            saw_done = False
            try:
                for raw in response.iter_lines(decode_unicode=True):
                    line = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
                    if line.strip() == "data: [DONE]":
                        saw_done = True
                        break
                    for delta in iter_sse_deltas([raw]):
                        if callable(cancel) and cancel():
                            self.last_error = "cancelled"
                            return None
                        chunks.append(delta)
                        if callable(on_partial):
                            on_partial(parse_partial_plan("".join(chunks)))
            except requests.RequestException:
                self.last_error = "Planner stream was interrupted."
                return None
            finally:
                response.close()
            text = "".join(chunks)
            if not saw_done and not parse_partial_plan(text).get("complete"):
                self.last_error = "Planner stream ended before a complete reply."
                return None
            self.reachable = True
            self.last_error = None
            return text
        return None

    def _post_with_backoff(self, payload: dict[str, Any]) -> requests.Response | None:
        delay = 0.4
        last_response: requests.Response | None = None
        for attempt in range(self.max_retries):
            try:
                response = self.session.post(
                    self.base_url + "/chat/completions",
                    headers=self._headers(),
                    json=payload,
                    timeout=self.timeout_seconds,
                )
            except requests.RequestException as exc:
                self.reachable = False
                self.last_error = "Planner endpoint is unreachable."
                LOGGER.warning("Planner request failed: provider=%s error=%s", self.provider, type(exc).__name__)
                if attempt + 1 >= self.max_retries:
                    return None
                time.sleep(delay)
                delay = min(delay * 2, 4.0)
                continue
            last_response = response
            if response.status_code not in {429, 503}:
                return response
            retry_after = response.headers.get("Retry-After")
            wait_for = delay
            if retry_after:
                try:
                    wait_for = max(wait_for, min(float(retry_after), 8.0))
                except ValueError:
                    pass
            self.last_error = f"http_{response.status_code}"
            LOGGER.warning(
                "Planner rate-limited: provider=%s status=%s attempt=%s",
                self.provider,
                response.status_code,
                attempt + 1,
            )
            if attempt + 1 >= self.max_retries:
                self._cooldown_until = time.monotonic() + wait_for
                return response
            time.sleep(wait_for)
            delay = min(delay * 2, 4.0)
        return last_response

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _degraded(self, reason: str) -> dict[str, Any]:
        return {
            "ok": False,
            "degraded": True,
            "speak": reason,
            "watching": [],
            "steps": [],
            "raw_text": "",
            "model": self.model,
            "provider": self.provider,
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
    reasoning = message.get("reasoning") or message.get("reasoning_content")
    if isinstance(reasoning, str) and reasoning.strip().startswith("{"):
        return reasoning
    return ""


class FallbackPlanner:
    """Try the selected provider, then the remaining OpenAI-compatible fallbacks."""

    def __init__(self, client: NemotronClient | None = None, env: Mapping[str, str] | None = None) -> None:
        self.env = env
        self.client = client or NemotronClient(env=env)
        self.plan_interval_seconds = self.client.plan_interval_seconds
        self._clients: dict[str, NemotronClient] = {self.client.provider: self.client}

    def plan(self, **kwargs: Any) -> dict[str, Any]:
        jpeg_bytes = kwargs.get("jpeg_bytes")
        tried: list[str] = []
        primary_failure: dict[str, Any] | None = None
        providers = configured_providers(self.env)
        if not providers:
            providers = [{
                "name": self.client.provider,
                "api_key": self.client.api_key,
                "base_url": self.client.base_url,
                "model": self.client.model,
                "vision_model": self.client.vision_model or "",
                "modalities": "",
            }]
        clients = []
        for item in providers:
            cached = self._clients.get(item["name"])
            if cached is None:
                cached = NemotronClient(env=self.env, provider=item["name"])
                self._clients[item["name"]] = cached
            clients.append(cached)
        # First pass: vision/omni models see the frame.
        if jpeg_bytes:
            for client, item in zip(clients, providers):
                vision = vision_model_for(item, self.env)
                if not vision:
                    continue
                tried.append(f"{client.provider}:vision")
                result = client.plan(**{**kwargs, "attach_image": True, "model": vision})
                if primary_failure is None:
                    primary_failure = result
                if result.get("ok"):
                    result["tried"] = tried
                    self.plan_interval_seconds = client.plan_interval_seconds
                    return result
            ocr_text = ocr_jpeg_text(jpeg_bytes if isinstance(jpeg_bytes, (bytes, bytearray)) else None)
        else:
            ocr_text = ""
        # Second pass: text chain models, with OCR when the frame could not be seen.
        for client in clients:
            tried.append(f"{client.provider}:text")
            result = client.plan(**{**kwargs, "jpeg_bytes": None, "attach_image": False, "ocr_text": ocr_text})
            if primary_failure is None:
                primary_failure = result
            if result.get("ok"):
                result["tried"] = tried
                result["ocr_fallback"] = bool(ocr_text) or bool(jpeg_bytes)
                self.plan_interval_seconds = client.plan_interval_seconds
                return result
        result = dict(primary_failure or self.client._degraded("No planner provider succeeded."))
        result["provider"] = "none"
        result["tried"] = tried
        result["fallback_note"] = (
            "Configured VOSI provider chain endpoints were unavailable. "
            "The live loop will not invent desktop actions."
        )
        return result
