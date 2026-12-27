"""Opt-in local model provider.

A local model is an OpenAI-compatible server on this computer, such as Ollama.
The base URL must be loopback. A public URL is refused so a "local" setting
cannot send chat or screen text off the machine. This module never executes a
desktop action and never lowers an approval.
"""
from __future__ import annotations

import os
import re
from typing import Any, Mapping
from urllib.parse import urlparse

_LOOPBACK = {"localhost", "127.0.0.1", "::1"}
_ROLES = ("coding", "research", "vision", "fast", "general")
_MAX_EXTRAS = 8
_ROLE_FOR_CATEGORY = {
    "coding": "coding",
    "research": "research",
    "vision": "vision",
    "computer_use": "vision",
    "fast": "fast",
    "math": "fast",
    "general": "general",
    "conversation": "general",
    "creative": "general",
    "planning": "general",
    "analysis": "general",
}
_ROUTE_ENV_FOR_CATEGORY = {
    "coding": "VOSI_MODEL_ROUTE_CODING",
    "research": "VOSI_MODEL_ROUTE_RESEARCH",
    "vision": "VOSI_MODEL_ROUTE_VISION",
    "computer_use": "VOSI_MODEL_ROUTE_VISION",
    "fast": "VOSI_MODEL_ROUTE_FAST",
    "math": "VOSI_MODEL_ROUTE_FAST",
    "general": "VOSI_MODEL_ROUTE_GENERAL",
    "conversation": "VOSI_MODEL_ROUTE_GENERAL",
    "creative": "VOSI_MODEL_ROUTE_GENERAL",
    "planning": "VOSI_MODEL_ROUTE_GENERAL",
    "analysis": "VOSI_MODEL_ROUTE_GENERAL",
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


def _valid_model(model: str) -> bool:
    return bool(model) and len(model) <= 200 and not any(ord(char) < 32 for char in model)


def _managed_local_name(name: str) -> bool:
    lowered = name.strip().lower()
    if lowered == "local" or lowered in {f"local-{role}" for role in _ROLES}:
        return True
    return re.fullmatch(r"local-extra-(?:[1-8])", lowered) is not None


def _provider(name: str, model: str, base_url: str, key: str) -> dict[str, str]:
    return {
        "name": name,
        "api_key": key,
        "base_url": base_url,
        "model": model,
        "local": "true",
    }


def providers_from_env(env: Mapping[str, str]) -> list[dict[str, str]]:
    """Every configured local model on the one loopback server. Same model is kept once."""
    base_url = loopback_base_url(str(env.get("VOSI_LOCAL_BASE_URL", "http://127.0.0.1:11434/v1")))
    if base_url is None:
        return []
    key = str(env.get("VOSI_LOCAL_API_KEY", "")).strip() or "ollama"
    found: list[tuple[str, str]] = []
    default = str(env.get("VOSI_LOCAL_MODEL", "")).strip()
    if _valid_model(default):
        found.append(("local", default))
    for role in _ROLES:
        model = str(env.get(f"VOSI_LOCAL_MODEL_{role.upper()}", "")).strip()
        if _valid_model(model):
            found.append((f"local-{role}", model))
    extra_count = 0
    for part in str(env.get("VOSI_LOCAL_MODELS", "")).split(","):
        model = part.strip()
        if not model:
            continue
        extra_count += 1
        if extra_count > _MAX_EXTRAS:
            break
        if _valid_model(model):
            found.append((f"local-extra-{extra_count}", model))
    providers: list[dict[str, str]] = []
    seen: set[str] = set()
    for name, model in found:
        if model in seen:
            continue
        seen.add(model)
        providers.append(_provider(name, model, base_url, key))
    return providers


def configured_local_provider() -> dict[str, str] | None:
    """The default local provider, or the first configured one."""
    return provider_from_env(os.environ)


def provider_from_env(env: Mapping[str, str]) -> dict[str, str] | None:
    """One local provider from an explicit environment mapping."""
    providers = providers_from_env(env)
    default = next((item for item in providers if item["name"] == "local"), None)
    return default or (providers[0] if providers else None)


def local_only() -> bool:
    return _truthy("VOSI_LOCAL_ONLY")


def _declared_models(env: Mapping[str, str]) -> list[str]:
    names = []
    default = str(env.get("VOSI_LOCAL_MODEL", "")).strip()
    if default:
        names.append(default)
    for role in _ROLES:
        model = str(env.get(f"VOSI_LOCAL_MODEL_{role.upper()}", "")).strip()
        if model:
            names.append(model)
    for part in str(env.get("VOSI_LOCAL_MODELS", "")).split(","):
        if part.strip():
            names.append(part.strip())
    return names


def local_model_status() -> dict[str, Any]:
    """Boolean readiness. The API key and base URL are never included."""
    declared = _declared_models(os.environ)
    if not declared:
        return {
            "configured": False, "loopback": False, "usable": False,
            "model": None, "models": [], "reason": "unset",
        }
    accepted = loopback_base_url(os.getenv("VOSI_LOCAL_BASE_URL", "http://127.0.0.1:11434/v1"))
    providers = providers_from_env(os.environ)
    return {
        "configured": True,
        "loopback": accepted is not None,
        "usable": bool(providers),
        "model": providers[0]["model"] if providers else declared[0][:200],
        "models": [{"name": item["name"], "model": item["model"]} for item in providers],
        "reason": "ready" if providers else "base_url_must_be_loopback",
    }


def _move_first(providers: list[Mapping[str, Any]], name: str) -> list[dict[str, Any]]:
    ordered = [dict(item) for item in providers]
    index = next((i for i, item in enumerate(ordered) if str(item.get("name") or "").strip().lower() == name.strip().lower()), None)
    if index is None:
        return ordered
    selected = ordered.pop(index)
    return [selected, *ordered]


def promote_for_category(
    providers: list[Mapping[str, Any]],
    category: str,
    env: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Prefer the local model for this kind of request when the list is local.

    An explicit VOSI_MODEL_ROUTE_* value still wins. Mixed hosted and local
    lists keep their order unless that route names a provider.
    """
    source = os.environ if env is None else env
    ordered = [dict(item) for item in providers if isinstance(item, Mapping)]
    explicit = str(source.get(_ROUTE_ENV_FOR_CATEGORY.get(category, ""), "") or "").strip()
    if explicit:
        return _move_first(ordered, explicit)
    wanted = f"local-{_ROLE_FOR_CATEGORY[category]}" if category in _ROLE_FOR_CATEGORY else ""
    names = {str(item.get("name") or "").strip().lower() for item in ordered}
    if not wanted or wanted not in names:
        return ordered
    local_only_requested = str(source.get("VOSI_LOCAL_ONLY", "")).strip().lower() in {"1", "true", "yes", "on"}
    only_local = bool(ordered) and all(
        str(item.get("local") or "") == "true" or _managed_local_name(str(item.get("name") or ""))
        for item in ordered
    )
    if not (local_only_requested or only_local):
        return ordered
    return _move_first(ordered, wanted)


def apply_local_provider(providers: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Insert every local model without exposing a non-loopback endpoint."""
    hosted = [dict(item) for item in providers if not _managed_local_name(str(item.get("name") or ""))]
    local_providers = providers_from_env(os.environ)
    if local_only():
        return [dict(item) for item in local_providers]
    if not local_providers:
        return hosted
    chain = [name.strip().lower() for name in os.getenv("VOSI_PROVIDER_CHAIN", "").split(",") if name.strip()]
    local_by_name = {item["name"]: item for item in local_providers}
    if any(name in local_by_name for name in chain):
        hosted_by_name = {str(item.get("name") or ""): item for item in hosted}
        ordered: list[dict[str, Any]] = []
        used: set[str] = set()
        for name in chain:
            if name in local_by_name and name not in used:
                ordered.append(dict(local_by_name[name]))
                used.add(name)
            elif name in hosted_by_name and name not in used:
                ordered.append(hosted_by_name[name])
                used.add(name)
        for item in hosted:
            item_name = str(item.get("name") or "")
            if item_name not in used:
                ordered.append(item)
                used.add(item_name)
        for item in local_providers:
            if item["name"] not in used:
                ordered.append(dict(item))
        return ordered
    if not hosted:
        return [dict(item) for item in local_providers]
    return [*hosted, *[dict(item) for item in local_providers]]


def json_response_format(provider: Mapping[str, Any] | None) -> dict[str, Any]:
    """Local servers often reject forced JSON mode. Decode their text instead."""
    if isinstance(provider, Mapping) and str(provider.get("local") or "") == "true":
        return {}
    return {"response_format": {"type": "json_object"}}


def screen_provider(hosted: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Choose where a screen question goes. Local-only never falls back to a host."""
    providers = providers_from_env(os.environ)
    vision = next((item for item in providers if item["name"] == "local-vision"), None)
    default = next((item for item in providers if item["name"] == "local"), None)
    chosen = vision or default or (providers[0] if providers else None)
    if local_only():
        return dict(chosen) if chosen else None
    if hosted:
        return dict(hosted)
    return dict(chosen) if chosen else None
