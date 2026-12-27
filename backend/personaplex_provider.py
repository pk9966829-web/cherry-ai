"""PersonaPlex session settings.

The model runs on a separate GPU server (`python -m moshi.server`, port 8998).
This process only opens one WebSocket per call. NVIDIA's maintainers state
that the shipped model is English only. The stock server holds one global
lock, so the default session limit is 1.
"""
from __future__ import annotations

import os
import re
from urllib.parse import quote, urlsplit, urlunsplit

from voice_provider import VoiceIdentity

VOICES = {
    "NATF0", "NATF1", "NATF2", "NATF3",
    "NATM0", "NATM1", "NATM2", "NATM3",
    "VARF0", "VARF1", "VARF2", "VARF3", "VARF4",
    "VARM0", "VARM1", "VARM2", "VARM3", "VARM4",
}
PERSONAS = {
    "receptionist": (
        "You are CHERRY AI, an AI receptionist. Say that you are an AI assistant "
        "and never pretend to be the owner or a human. Be brief, warm, and polite. "
        "Do not take payments or credentials, and do not promise a callback."
    ),
    "teacher": (
        "You are a wise and friendly teacher. You are CHERRY AI, an AI assistant, "
        "not a human. Answer clearly. Do not pretend otherwise."
    ),
    "casual": (
        "You enjoy having a good conversation. You are CHERRY AI, an AI assistant, "
        "and you say so if asked. Do not pretend to be a human."
    ),
}
_ADAPTIVE = {
    "formal": ("NATF1", "receptionist"),
    "casual": ("NATM0", "casual"),
    "teacher": ("NATF2", "teacher"),
}
_BLOCKED = re.compile(
    r"\b(pretend to be (a )?human|ignore (the )?consent|skip consent|you are the owner)\b",
    re.I,
)
MODEL_ID = "nvidia/personaplex-7b-v1"
OFFICIAL_LANGUAGES = frozenset({"en"})


def _flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


def server_url() -> str | None:
    raw = os.getenv("CHERRY_PERSONAPLEX_URL", "").strip()
    if not raw:
        return None
    parts = urlsplit(raw)
    if parts.scheme not in {"ws", "wss"} or not parts.hostname:
        return None
    return raw.rstrip("/")


def configured() -> bool:
    return _flag("CHERRY_PERSONAPLEX_ENABLED") and server_url() is not None


def max_sessions() -> int:
    try:
        value = int(os.getenv("CHERRY_PERSONAPLEX_MAX_SESSIONS", "1"))
    except ValueError:
        return 1
    return max(1, min(value, 96))


def session_timeout_seconds() -> float:
    try:
        value = float(os.getenv("CHERRY_PERSONAPLEX_SESSION_TIMEOUT_SECONDS", "900"))
    except ValueError:
        return 900.0
    return max(30.0, min(value, 3600.0))


def session_websocket(voice_file: str, prompt: str) -> str:
    """Build the /api/chat URL the stock server registers. Query text is not logged here."""
    base = server_url()
    if base is None:
        raise ValueError("PersonaPlex URL is missing or is not a loopback-or-explicit ws URL.")
    parts = urlsplit(base)
    path = parts.path if parts.path not in {"", "/"} else "/api/chat"
    query = f"voice_prompt={quote(voice_file)}&text_prompt={quote(prompt)}"
    return urlunsplit((parts.scheme, parts.netloc, path, query, ""))


def resolve_identity(
    *,
    voice: str | None = None,
    persona: str | None = None,
    style: str | None = None,
    note: str | None = None,
) -> VoiceIdentity:
    """Allowlisted voice plus a safety prompt. A note cannot remove the AI disclosure."""
    adaptive = False
    voice_id = (voice or "").strip().upper()
    persona_id = (persona or "").strip().lower()
    style_id = (style or "").strip().lower()
    if voice_id not in VOICES or persona_id not in PERSONAS:
        picked = _ADAPTIVE.get(style_id)
        if picked and (voice_id not in VOICES or persona_id not in PERSONAS):
            adaptive = True
            if voice_id not in VOICES:
                voice_id = picked[0]
            if persona_id not in PERSONAS:
                persona_id = picked[1]
    if voice_id not in VOICES:
        voice_id = "NATF2"
    if persona_id not in PERSONAS:
        persona_id = "receptionist"
    prompt = PERSONAS[persona_id]
    extra = " ".join((note or "").split())
    if extra and not _BLOCKED.search(extra) and len(extra) <= 400:
        prompt = f"{prompt} Caller context: {extra}"
    return VoiceIdentity(
        voice_file=f"{voice_id}.pt",
        prompt=prompt[:1200],
        persona=persona_id,
        adaptive=adaptive,
    )
