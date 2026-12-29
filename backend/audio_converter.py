"""PCM conversion between the verified Exotel rate and PersonaPlex.

Exotel's start event is accepted only when it declares 16000 Hz PCM16.
PersonaPlex's server wraps Opus at ``mimi.sample_rate`` (24 kHz in the
Moshi stack this model ships). This module does not record audio.
"""
from __future__ import annotations

import json
from typing import Any

EXOTEL_SAMPLE_RATE = 16000
PERSONAPLEX_PCM_RATE = 24000
CONTROL_ACTIONS = {
    "start": 0,
    "endTurn": 1,
    "pause": 2,
    "restart": 3,
}


def resample_pcm16(pcm: bytes, source_rate: int, target_rate: int) -> bytes:
    """Linear resample of mono PCM16. Rates must be positive and the length even."""
    if source_rate <= 0 or target_rate <= 0:
        raise ValueError("Sample rate must be positive.")
    if len(pcm) % 2:
        raise ValueError("PCM16 must contain an even number of bytes.")
    if not pcm or source_rate == target_rate:
        return pcm
    samples = [int.from_bytes(pcm[index:index + 2], "little", signed=True) for index in range(0, len(pcm), 2)]
    if len(samples) == 1:
        resized = samples
    else:
        last = len(samples) - 1
        output_length = max(1, round(last * target_rate / source_rate))
        resized = []
        for index in range(output_length):
            position = index * source_rate / target_rate
            left = min(int(position), last)
            right = min(left + 1, last)
            weight = position - left
            value = samples[left] * (1 - weight) + samples[right] * weight
            resized.append(max(-32768, min(32767, int(round(value)))))
    return b"".join(sample.to_bytes(2, "little", signed=True) for sample in resized)


def split_pcm16(pcm: bytes, frame_bytes: int) -> tuple[list[bytes], bytes]:
    if frame_bytes <= 0 or frame_bytes % 2:
        raise ValueError("Frame size must be a positive even number of bytes.")
    frames = []
    offset = 0
    while len(pcm) - offset >= frame_bytes:
        frames.append(pcm[offset:offset + frame_bytes])
        offset += frame_bytes
    return frames, pcm[offset:]


def rms_pcm16(pcm: bytes) -> float:
    if len(pcm) < 2:
        return 0.0
    total = 0
    count = 0
    for index in range(0, len(pcm) - len(pcm) % 2, 2):
        sample = int.from_bytes(pcm[index:index + 2], "little", signed=True)
        total += sample * sample
        count += 1
    if not count:
        return 0.0
    return (total / count) ** 0.5


def barge_in(pcm: bytes, *, model_is_speaking: bool, threshold: float = 900.0) -> bool:
    """Caller speech while the model is playing should clear the phone buffer."""
    return bool(model_is_speaking) and rms_pcm16(pcm) >= threshold


class SphnOpusCodec:
    """Opus at the PersonaPlex Mimi rate. Used only when the sphn package is installed."""

    def __init__(self, sphn_module: Any, sample_rate: int = PERSONAPLEX_PCM_RATE) -> None:
        self._writer = sphn_module.OpusStreamWriter(sample_rate)
        self._reader = sphn_module.OpusStreamReader(sample_rate)

    def encode(self, pcm16: bytes) -> bytes:
        import numpy as np
        if not pcm16:
            return b""
        samples = np.frombuffer(pcm16, dtype="<i2").astype(np.float32) / 32768.0
        self._writer.append_pcm(samples)
        return bytes(self._writer.read_bytes())

    def decode(self, payload: bytes) -> bytes:
        import numpy as np
        if not payload:
            return b""
        self._reader.append_bytes(payload)
        pcm = self._reader.read_pcm()
        clipped = np.clip(np.asarray(pcm, dtype=np.float32), -1.0, 1.0)
        return (clipped * 32767.0).astype("<i2").tobytes()


def opus_codec() -> SphnOpusCodec:
    """Fail closed. Raw PCM must not be labeled as the Opus stream the GPU server expects."""
    from voice_provider import PersonaPlexUnavailable
    try:
        import sphn
    except ImportError as exc:
        raise PersonaPlexUnavailable(
            "The PersonaPlex bridge needs the sphn Opus package. PCM is not sent in its place."
        ) from exc
    return SphnOpusCodec(sphn)

    """Caller speech while the model is playing should clear the phone buffer."""
    return bool(model_is_speaking) and rms_pcm16(pcm) >= threshold


def encode_client_message(kind: str, payload: bytes | str = b"") -> bytes:
    if kind == "audio":
        data = payload if isinstance(payload, (bytes, bytearray)) else b""
        return bytes([0x01, *data])
    if kind == "text":
        text = payload if isinstance(payload, str) else ""
        return bytes([0x02, *text.encode("utf-8")])
    if kind == "control":
        action = CONTROL_ACTIONS.get(str(payload))
        if action is None:
            raise ValueError("Unknown PersonaPlex control action.")
        return bytes([0x03, action])
    if kind == "ping":
        return bytes([0x06])
    raise ValueError("Unknown PersonaPlex client message.")


def decode_server_message(message: bytes) -> dict[str, Any]:
    """Decode one server frame. Audio bytes are returned, never written to disk."""
    if not message:
        raise ValueError("Empty voice frame.")
    kind = message[0]
    payload = message[1:]
    if kind == 0x00:
        return {"type": "handshake"}
    if kind == 0x01:
        return {"type": "audio", "data": payload}
    if kind == 0x02:
        return {"type": "text", "data": payload.decode("utf-8", errors="replace")}
    if kind == 0x03:
        names = {value: name for name, value in CONTROL_ACTIONS.items()}
        if not payload or payload[0] not in names:
            raise ValueError("Unknown control frame.")
        return {"type": "control", "action": names[payload[0]]}
    if kind == 0x04:
        parsed = json.loads(payload.decode("utf-8"))
        return {"type": "metadata", "data": parsed if isinstance(parsed, dict) else {}}
    if kind == 0x05:
        return {"type": "error", "data": payload.decode("utf-8", errors="replace")[:300]}
    if kind == 0x06:
        return {"type": "ping"}
    raise ValueError("Unknown voice frame.")
