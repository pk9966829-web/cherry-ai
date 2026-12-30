"""Non-secret live-loop settings.

Secrets stay in backend/.env and are never returned. Writable fields are
stored in backend/data/live_settings.json and applied to the process env.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

SETTINGS_PATH = Path(__file__).resolve().parent / "data" / "live_settings.json"
ALLOWED = {
    "VOSI_PROVIDER_CHAIN",
    "VOSI_NVIDIA_MODEL",
    "VOSI_NVIDIA_VISION_MODEL",
    "VOSI_NVIDIA_BASE_URL",
    "VOSI_GROQ_MODEL",
    "VOSI_ASR_PROVIDER",
    "VOSI_TTS_DEVICE",
    "VOSI_LIVE_FPS",
    "VOSI_PLANNER_STREAM",
    "VOSI_LITE_MODE",
}
SECRET_MARKERS = ("KEY", "TOKEN", "SECRET", "PASSWORD")


def _read_file() -> dict[str, str]:
    if not SETTINGS_PATH.exists():
        return {}
    try:
        payload = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(payload, dict):
        return {}
    return {str(key): str(value) for key, value in payload.items() if key in ALLOWED}


def apply_saved_settings() -> None:
    for key, value in _read_file().items():
        os.environ[key] = value


def public_settings() -> dict[str, Any]:
    apply_saved_settings()
    values = {key: os.getenv(key, "") for key in sorted(ALLOWED)}
    return {
        "settings": values,
        "secrets": {
            "nvidia_api_key_configured": bool(os.getenv("VOSI_NVIDIA_API_KEY", "").strip()),
            "groq_api_key_configured": bool(os.getenv("VOSI_GROQ_API_KEY", "").strip()),
        },
        "execution_authorized": False,
    }


def save_settings(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("Settings must be an object.")
    current = _read_file()
    for key, value in payload.items():
        name = str(key)
        if any(marker in name.upper() for marker in SECRET_MARKERS) or name not in ALLOWED:
            raise ValueError(f"{name} cannot be changed from the live settings panel.")
        text = str(value).strip()
        if len(text) > 200:
            raise ValueError(f"{name} is too long.")
        current[name] = text
        os.environ[name] = text
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
    return public_settings()
