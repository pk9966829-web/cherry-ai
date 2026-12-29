"""Language routing for speech providers.

PersonaPlex is English only. This module does not claim otherwise.
Fish Audio is an optional text-to-speech fallback for an already written
reply. It is not full duplex and it is not used unless the operator sets
its key. No Fish client existed in this repository before this file.
"""
from __future__ import annotations

import os

from personaplex_provider import OFFICIAL_LANGUAGES

FISH_TTS_URL = "https://api.fish.audio/v1/tts"


def primary_language(value: str | None) -> str:
    text = (value or "").strip().lower().replace("_", "-")
    if not text:
        return "en"
    return text.split("-", 1)[0]


def personaplex_supports(language: str | None) -> bool:
    return primary_language(language) in OFFICIAL_LANGUAGES


def fish_configured() -> bool:
    return bool(os.getenv("CHERRY_FISH_AUDIO_API_KEY", "").strip() and os.getenv("CHERRY_FISH_REFERENCE_ID", "").strip())


def fish_tts_request(text: str) -> dict[str, object] | None:
    """Build the documented Fish TTS request. The caller decides whether to send it."""
    key = os.getenv("CHERRY_FISH_AUDIO_API_KEY", "").strip()
    reference = os.getenv("CHERRY_FISH_REFERENCE_ID", "").strip()
    spoken = " ".join((text or "").split())
    if not key or not reference or not spoken:
        return None
    return {
        "method": "POST",
        "url": FISH_TTS_URL,
        "headers": {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "model": os.getenv("CHERRY_FISH_AUDIO_MODEL", "s3-pro").strip() or "s3-pro",
        },
        "json": {
            "text": spoken[:2000],
            "reference_id": reference,
            "format": "wav",
        },
        "duplex": False,
        "stores_caller_audio": False,
    }


def multilingual_choice(language: str | None, *, live_ready: bool) -> tuple[str, bool, str]:
    """Return provider, duplex, reason for a language PersonaPlex must not take."""
    if live_ready:
        return "gpt-live", True, "non_english_uses_existing_live_provider"
    if fish_configured():
        return "fish", False, "text_to_speech_only"
    return "unavailable", False, "no_multilingual_provider"
