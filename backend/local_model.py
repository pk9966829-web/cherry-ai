"""Opt-in local model provider.

A local model is an OpenAI-compatible server on this computer, such as Ollama.
The base URL must be loopback. A public URL is refused so a "local" setting
cannot send chat or screen text off the machine. This module never executes a
desktop action and never lowers an approval.
"""
from __future__ import annotations

import os
from typing import Any, Mapping
from urllib.parse import urlparse

_LOOPBACK = {"localhost", "127.0.0.1", "::1"}
_PLACEHOLDER_KEYS = {
    "",
    "your_openai_api_key_here",
    "replace_me",
    "changeme",
    "replace_with_a_long_random_secret",
}


def _truthy(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


def loopback_base_url(value: str) -> str | None:
    """Return a normalized loopback /v1 URL, or None when it must not be used."""
    parsed = urlparse((value or "").strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or host not in _LOOPBACK:
        return None
    path = parsed.path.rstrip("/")
    if path in {"", "/"}:
        path = "/v1"
    netloc = f"[{host}]" if ":" in host else host
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    return f"{parsed.scheme}://{netloc}{path}"


def configured_local_provider() -> dict[str, str] | None:
    """Build the local provider from the process environment."""
    return provider_from_env(os.environ)


def provider_from_env(env: Mapping[str, str]) -> dict[str, str] | None:
    """Build the local provider from an explicit environment mapping."""
    model = str(env.get("VOSI_LOCAL_MODEL", "")).strip()
    if not model or len(model) > 200 or any(ord(char) < 32 for char in model):
        return None
    base_url = loopback_base_url(
        str(env.get("VOSI_LOCAL_BASE_URL", "http://127.0.0.1:11434/v1"))
    )
    if base_url is None:
        return None
    key = str(env.get("VOSI_LOCAL_API_KEY", "")).strip() or "ollama"
    return {
        "name": "local",
        "api_key": key,
        "base_url": base_url,
        "model": model,
        "local": "true",
    }


def local_only() -> bool:
    return _truthy("VOSI_LOCAL_ONLY")


def local_model_status() -> dict[str, Any]:
    """Boolean readiness. The API key and base URL are never included."""
    model = os.getenv("VOSI_LOCAL_MODEL", "").strip()
    if not model:
        return {"configured": False, "loopback": False, "usable": False, "model": None, "reason": "unset"}
    accepted = loopback_base_url(os.getenv("VOSI_LOCAL_BASE_URL", "http://127.0.0.1:11434/v1"))
    usable = configured_local_provider() is not None
    return {
        "configured": True,
        "loopback": accepted is not None,
        "usable": usable,
        "model": model[:200],
        "reason": "ready" if usable else "base_url_must_be_loopback",
    }


def apply_local_provider(providers: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Insert the local provider without exposing a non-loopback endpoint."""
    hosted = [dict(item) for item in providers if str(item.get("name") or "").strip().lower() != "local"]
    local = configured_local_provider()
    if local_only():
        return [local] if local else []
    if local is None:
        return hosted
    chain = [name.strip().lower() for name in os.getenv("VOSI_PROVIDER_CHAIN", "").split(",") if name.strip()]
    if "local" in chain:
        by_name = {str(item.get("name") or ""): item for item in hosted}
        ordered: list[dict[str, Any]] = []
        used: set[str] = set()
        for name in chain:
            if name == "local":
                ordered.append(dict(local))
            elif name in by_name and name not in used:
                ordered.append(by_name[name])
                used.add(name)
        for item in hosted:
            if str(item.get("name") or "") not in used:
                ordered.append(item)
        return ordered
    if not hosted:
        return [dict(local)]
    return [*hosted, dict(local)]


def json_response_format(provider: Mapping[str, Any] | None) -> dict[str, Any]:
    """Local servers often reject forced JSON mode. Decode their text instead."""
    if isinstance(provider, Mapping) and str(provider.get("local") or "") == "true":
        return {}
    return {"response_format": {"type": "json_object"}}


def screen_provider(hosted: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Choose where a screen question goes. Local-only never falls back to a host."""
    local = configured_local_provider()
    if local_only():
        return dict(local) if local else None
    if hosted:
        return dict(hosted)
    return dict(local) if local else None
