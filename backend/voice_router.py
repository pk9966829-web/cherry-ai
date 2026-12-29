"""Choose a voice provider without bypassing consent or recording audio."""
from __future__ import annotations

import os

from multilingual_provider import multilingual_choice, personaplex_supports, primary_language
from personaplex_provider import configured as personaplex_configured
from voice_provider import VoiceDecision


def live_ready() -> bool:
    return bool(
        os.getenv("CHERRY_LIVE_API_KEY", "").strip()
        and os.getenv("CHERRY_LIVE_MODEL", "gpt-live-1.1").strip()
        and os.getenv("CHERRY_LIVE_VOICE", "marin").strip()
    )


def select_call_provider(language: str | None, *, consent: bool) -> VoiceDecision:
    code = primary_language(language)
    if not consent:
        return VoiceDecision("unavailable", False, code, "consent_required")
    if personaplex_supports(code) and personaplex_configured():
        return VoiceDecision("personaplex", True, code, "english_full_duplex")
    if personaplex_supports(code) and live_ready():
        return VoiceDecision("gpt-live", True, code, "personaplex_not_configured")
    provider, duplex, reason = multilingual_choice(code, live_ready=live_ready())
    if not personaplex_supports(code) and provider == "gpt-live":
        reason = "persona_plex_is_english_only"
    return VoiceDecision(provider, duplex, code, reason)
