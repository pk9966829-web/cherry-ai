"""Voice provider contracts. None of these types execute a desktop action."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


class VoiceProviderError(RuntimeError):
    """The selected provider cannot take this session."""


class PersonaPlexUnavailable(VoiceProviderError):
    """The GPU voice server is not usable. Callers may fall back."""


@dataclass(frozen=True)
class VoiceDecision:
    provider: str
    duplex: bool
    language: str
    reason: str
    records_audio: bool = False


@dataclass
class VoiceIdentity:
    voice_file: str
    prompt: str
    persona: str
    adaptive: bool = False


class PcmCodec(Protocol):
    def encode(self, pcm16: bytes) -> bytes: ...

    def decode(self, payload: bytes) -> bytes: ...


@dataclass
class IdentityCodec:
    """Test codec. Production uses Opus on the GPU server, not this."""

    label: str = "identity"

    def encode(self, pcm16: bytes) -> bytes:
        return pcm16

    def decode(self, payload: bytes) -> bytes:
        return payload


@dataclass
class VoiceSessionRecord:
    session_id: str
    account_id: str
    stream_sid: str
    provider: str
    transcript: list[str] = field(default_factory=list)
    opened_at: float = 0.0
    expires_at: float = 0.0
