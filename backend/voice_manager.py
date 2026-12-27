"""Isolated voice sessions and the PersonaPlex phone relay.

Inference stays on the GPU server. This module never writes caller audio.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import threading
import time
import uuid
from typing import Any, Awaitable, Callable

from audio_converter import (
    EXOTEL_SAMPLE_RATE,
    PERSONAPLEX_PCM_RATE,
    barge_in,
    decode_server_message,
    encode_client_message,
    resample_pcm16,
)
from personaplex_provider import (
    max_sessions,
    resolve_identity,
    session_timeout_seconds,
    session_websocket,
)
from voice_provider import IdentityCodec, PcmCodec, PersonaPlexUnavailable, VoiceSessionRecord

Connect = Callable[[str], Awaitable[Any]]


class VoiceSessionBook:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, VoiceSessionRecord] = {}

    def open(self, *, account_id: str, stream_sid: str, provider: str, now: float | None = None) -> VoiceSessionRecord:
        stamp = time.monotonic() if now is None else now
        with self._lock:
            self._reap(stamp)
            active = [item for item in self._sessions.values() if item.expires_at > stamp]
            if len(active) >= max_sessions():
                raise PersonaPlexUnavailable("PersonaPlex session limit reached.")
            record = VoiceSessionRecord(
                session_id=str(uuid.uuid4()),
                account_id=account_id or "call",
                stream_sid=stream_sid,
                provider=provider,
                opened_at=stamp,
                expires_at=stamp + session_timeout_seconds(),
            )
            self._sessions[record.session_id] = record
            return record

    def add_text(self, session_id: str, account_id: str, line: str) -> None:
        with self._lock:
            record = self._sessions.get(session_id)
            if record is None or record.account_id != account_id:
                return
            if line.strip():
                record.transcript.append(line.strip()[:500])

    def transcript(self, session_id: str, account_id: str) -> str | None:
        with self._lock:
            record = self._sessions.get(session_id)
            if record is None or record.account_id != account_id:
                return None
            return "\n".join(record.transcript)

    def close(self, session_id: str) -> None:
        with self._lock:
            self._sessions.pop(session_id, None)

    def _reap(self, now: float) -> None:
        expired = [key for key, item in self._sessions.items() if item.expires_at <= now]
        for key in expired:
            self._sessions.pop(key, None)


SESSIONS = VoiceSessionBook()


async def relay_personaplex_call(
    websocket: Any,
    *,
    stream_sid: str,
    caller: str,
    destination: str,
    language: str,
    connect: Connect,
    voice: str | None = None,
    persona: str | None = None,
    style: str | None = None,
    note: str | None = None,
    codec: PcmCodec | None = None,
    account_id: str | None = None,
    record: Callable[[str, str], None] | None = None,
) -> str:
    """Bridge one consented call. Raises PersonaPlexUnavailable before any fallback."""
    from call_receptionist import EXOTEL_FRAME_BYTES, decode_exotel_media
    from fastapi import WebSocketDisconnect

    identity = resolve_identity(voice=voice, persona=persona, style=style, note=note)
    owner = account_id or os.getenv("CHERRY_CALL_OWNER_USER_ID", "").strip() or "call"
    session = SESSIONS.open(account_id=owner, stream_sid=stream_sid, provider="personaplex")
    audio_codec = codec or IdentityCodec()
    call_outcome = "completed"
    sequence = 1
    model_speaking = False
    output_buffer = bytearray()
    socket: Any = None
    try:
        try:
            url = session_websocket(identity.voice_file, identity.prompt)
        except ValueError as exc:
            raise PersonaPlexUnavailable(str(exc)) from exc
        socket = await connect(url)
        handshake = await asyncio.wait_for(socket.recv(), timeout=15)
        if not isinstance(handshake, (bytes, bytearray)) or handshake[:1] != b"\x00":
            raise PersonaPlexUnavailable("PersonaPlex did not send the session handshake.")

        async def caller_to_model() -> None:
            nonlocal call_outcome, model_speaking
            try:
                while True:
                    incoming = json.loads(await websocket.receive_text())
                    event_type = incoming.get("event")
                    if event_type == "stop":
                        call_outcome = "completed"
                        return
                    if event_type == "dtmf":
                        continue
                    if event_type != "media":
                        continue
                    audio = decode_exotel_media(incoming)
                    if not audio:
                        continue
                    if barge_in(audio, model_is_speaking=model_speaking):
                        model_speaking = False
                        output_buffer.clear()
                        await websocket.send_text(json.dumps({"event": "clear", "stream_sid": stream_sid}))
                    pcm = resample_pcm16(audio, EXOTEL_SAMPLE_RATE, PERSONAPLEX_PCM_RATE)
                    await socket.send(encode_client_message("audio", audio_codec.encode(pcm)))
            except WebSocketDisconnect:
                call_outcome = "interrupted"
                return

        async def model_to_caller() -> None:
            nonlocal sequence, call_outcome, model_speaking
            while True:
                raw = await socket.recv()
                if not isinstance(raw, (bytes, bytearray)):
                    continue
                frame = decode_server_message(bytes(raw))
                if frame["type"] == "text" and str(frame.get("data") or "").strip():
                    SESSIONS.add_text(session.session_id, owner, f"CHERRY AI: {frame['data']}")
                elif frame["type"] == "audio" and frame.get("data"):
                    model_speaking = True
                    pcm = audio_codec.decode(frame["data"])
                    phone = resample_pcm16(pcm, PERSONAPLEX_PCM_RATE, EXOTEL_SAMPLE_RATE)
                    output_buffer.extend(phone)
                    while len(output_buffer) >= EXOTEL_FRAME_BYTES:
                        chunk = bytes(output_buffer[:EXOTEL_FRAME_BYTES])
                        del output_buffer[:EXOTEL_FRAME_BYTES]
                        await websocket.send_text(json.dumps({
                            "event": "media",
                            "sequence_number": sequence,
                            "stream_sid": stream_sid,
                            "media": {
                                "chunk": sequence,
                                "timestamp": (sequence - 1) * 100,
                                "payload": base64.b64encode(chunk).decode("ascii"),
                            },
                        }))
                        sequence += 1
                elif frame["type"] == "error":
                    call_outcome = "interrupted"
                    return

        inbound = asyncio.create_task(caller_to_model())
        outbound = asyncio.create_task(model_to_caller())
        done, pending = await asyncio.wait({inbound, outbound}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for task in done:
            if not task.cancelled() and task.exception() is not None:
                call_outcome = "interrupted"
        return call_outcome
    except PersonaPlexUnavailable:
        raise
    except Exception as exc:
        raise PersonaPlexUnavailable("PersonaPlex session failed.") from exc
    finally:
        text = SESSIONS.transcript(session.session_id, owner) or ""
        SESSIONS.close(session.session_id)
        if socket is not None:
            closer = getattr(socket, "close", None)
            if closer is not None:
                result = closer()
                if asyncio.iscoroutine(result):
                    await result
        if record is not None:
            record(call_outcome, text)
        elif text or call_outcome:
            try:
                from call_summary_store import store_call
                from datetime import datetime, timezone
                ended = datetime.now(timezone.utc)
                store_call(
                    ended.isoformat(), ended.isoformat(), caller, destination,
                    call_outcome, 0, text,
                )
            except Exception:
                pass
