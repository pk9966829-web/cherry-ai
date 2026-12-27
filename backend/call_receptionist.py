"""Opt-in Exotel PSTN voice bridge for the CHERRY AI call receptionist.

The module does not record calls. English calls can use a PersonaPlex GPU server
when that provider is enabled. Other calls keep the existing GPT-Live path.
PersonaPlex is not used for languages it does not officially support.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import hmac
import json
import os
from typing import Any
from datetime import datetime, timezone

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

router = APIRouter(prefix="/call-receptionist", tags=["CHERRY AI Call Receptionist"])
EXOTEL_SAMPLE_RATE = 16000
EXOTEL_FRAME_BYTES = 3200  # 100 ms of mono PCM16 at 16 kHz.
MAX_MEDIA_BYTES = 128_000


def _enabled() -> bool:
    return os.getenv("CHERRY_CALL_RECEPTIONIST_ENABLED", "").strip().lower() in {"1", "true", "yes"}


def _configuration() -> tuple[str, str, str, str, str]:
    return (
        os.getenv("CHERRY_EXOTEL_STREAM_USER", "").strip(),
        os.getenv("CHERRY_EXOTEL_STREAM_PASSWORD", "").strip(),
        os.getenv("CHERRY_LIVE_API_KEY", "").strip(),
        os.getenv("CHERRY_LIVE_MODEL", "gpt-live-1.1").strip(),
        os.getenv("CHERRY_LIVE_VOICE", "marin").strip(),
    )


def _live_ready() -> bool:
    _, _, api_key, model, voice = _configuration()
    return bool(api_key and model and voice)


def _configured() -> bool:
    username, password, _, _, _ = _configuration()
    from personaplex_provider import configured as personaplex_ready
    return _enabled() and bool(username and len(password) >= 32) and (_live_ready() or personaplex_ready())


def _authorized_websocket(websocket: WebSocket) -> bool:
    username, password, _, _, _ = _configuration()
    supplied = websocket.headers.get("authorization", "")
    expected = "Basic " + base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    return bool(username and password) and hmac.compare_digest(supplied, expected)


def _exotel_stream_id(message: dict[str, Any]) -> str:
    return str(message.get("stream_sid") or message.get("stream sid") or "")

def _outcome_from_task_errors(tasks: set[asyncio.Task[Any]], default: str = "completed") -> str:
    """Classify a completed bridge task group without losing a partial call record."""
    for task in tasks:
        if task.cancelled():
            continue
        try:
            if task.exception() is not None:
                return "interrupted"
        except asyncio.CancelledError:
            continue
    return default


def has_caller_consent(start: dict[str, Any]) -> bool:
    """Require the Exotel call flow to collect DTMF consent before opening AI audio."""
    custom = start.get("custom_parameters") or start.get("custom parameters") or {}
    if not isinstance(custom, dict):
        return False
    consent = custom.get("consent")
    return isinstance(consent, str) and consent.strip().lower() == "granted"


def decode_exotel_media(message: dict[str, Any]) -> bytes:
    media = message.get("media")
    if not isinstance(media, dict):
        return b""
    payload = media.get("payload")
    if not isinstance(payload, str) or not payload or len(payload) > 4 * MAX_MEDIA_BYTES // 3 + 8:
        return b""
    try:
        decoded = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        return b""
    if not decoded or len(decoded) > MAX_MEDIA_BYTES or len(decoded) % 2:
        return b""
    return decoded


def exotel_media_messages(stream_sid: str, pcm: bytes, first_chunk: int = 1) -> list[dict[str, Any]]:
    """Split PCM into Exotel's documented 100 ms minimum chunks."""
    if not stream_sid or not pcm or len(pcm) % 2:
        return []
    messages = []
    offset = 0
    chunk = first_chunk
    while len(pcm) - offset >= EXOTEL_FRAME_BYTES:
        payload = pcm[offset:offset + EXOTEL_FRAME_BYTES]
        messages.append({
            "event": "media",
            "sequence_number": chunk,
            "stream_sid": stream_sid,
            "media": {
                "chunk": chunk,
                "timestamp": int((chunk - first_chunk) * 100),
                "payload": base64.b64encode(payload).decode("ascii"),
            },
        })
        offset += EXOTEL_FRAME_BYTES
        chunk += 1
    return messages


def live_session_start(model: str, voice: str, caller: str, destination: str) -> dict[str, Any]:
    caller_label = caller if caller else "unavailable"
    destination_label = destination if destination else "unavailable"
    instructions = (
        "You are CHERRY AI, an AI receptionist answering a call forwarded to the owner's "
        "receptionist line because the owner could not take the call. Identify yourself clearly "
        "as an AI assistant; never pretend to be the owner or a human. The Exotel call flow "
        "has already disclosed AI audio processing and routed this call here only after the "
        "caller pressed 1 to consent. Start with a brief, warm greeting, then ask the caller's "
        "name and what they are calling "
        "about. Ask for a callback number only if it is not available or they offer a different "
        "one. Clarify urgency and the best time to call back. Be concise and polite. Do not promise that the owner will "
        "call, do not claim a message was delivered, and do not take payments or sensitive "
        "credentials. Caller ID supplied by the phone network: " + caller_label +
        ". Called number: " + destination_label +
        ". The caller may withhold or spoof caller ID; ask them to confirm details."
    )
    return {
        "type": "session.start",
        "event_id": "cherry_call_start",
        "session": {
            "model": model,
            "instructions": instructions,
            "audio": {
                "input": {"transcription": {"model": "gpt-4o-mini-transcribe"}},
                "format": {"type": "audio/pcm", "rate": EXOTEL_SAMPLE_RATE},
                "output": {"voice": voice},
            },
            "delegation": {"type": "client"},
        },
    }


@router.get("/status")
def receptionist_status():
    username, password, api_key, model, voice = _configuration()
    from personaplex_provider import configured as personaplex_ready
    from voice_router import select_call_provider
    preferred = select_call_provider("en", consent=True)
    return {
        "success": True,
        "enabled": _enabled(),
        "configured": _configured(),
        "telephony_provider": "exotel",
        "voice_provider": preferred.provider if preferred.provider != "unavailable" else "gpt-live",
        "fallback_provider": "gpt-live" if _live_ready() else None,
        "personaplex_enabled": personaplex_ready(),
        "personaplex_languages": ["en"],
        "missing": [
            name for name, ready in (
                ("CHERRY_CALL_RECEPTIONIST_ENABLED", _enabled()),
                ("CHERRY_EXOTEL_STREAM_USER", bool(username)),
                ("CHERRY_EXOTEL_STREAM_PASSWORD (32+ characters)", len(password) >= 32),
                ("CHERRY_LIVE_API_KEY or CHERRY_PERSONAPLEX_URL", _live_ready() or personaplex_ready()),
                ("CHERRY_LIVE_MODEL", bool(model) or personaplex_ready()),
                ("CHERRY_LIVE_VOICE", bool(voice) or personaplex_ready()),
            ) if not ready
        ],
        "call_recording": False,
    }


@router.websocket("/exotel/media")
async def exotel_media_bridge(websocket: WebSocket):
    _, _, api_key, model, voice = _configuration()
    if not _configured() or not _authorized_websocket(websocket):
        await websocket.close(code=4403)
        return

    await websocket.accept()
    try:
        # Exotel sends connected and then start before media. Do not open a model
        # session until the call metadata and configured media format are known.
        start: dict[str, Any] | None = None
        for _ in range(3):
            raw = await asyncio.wait_for(websocket.receive_text(), timeout=10)
            event = json.loads(raw)
            if event.get("event") == "stop":
                return
            if event.get("event") == "start":
                start = event.get("start") if isinstance(event.get("start"), dict) else {}
                stream_sid = _exotel_stream_id(event) or _exotel_stream_id(start)
                break
        if start is None:
            await websocket.close(code=4400)
            return
        if not has_caller_consent(start):
            await websocket.close(code=4403)
            return
        media_format = start.get("media_format") or start.get("media format") or {}
        sample_rate = int(media_format.get("sample_rate") or media_format.get("sample rate") or 0)
        encoding = str(media_format.get("encoding") or "").lower()
        if sample_rate != EXOTEL_SAMPLE_RATE or encoding not in {"", "base64", "raw", "slin"}:
            await websocket.close(code=4406)
            return

        if not stream_sid:
            stream_sid = str(start.get("stream_sid") or start.get("stream sid") or "")
        if not stream_sid:
            await websocket.close(code=4400)
            return
        custom = start.get("custom_parameters") or start.get("custom parameters") or {}
        language = custom.get("language") if isinstance(custom, dict) else None
        from voice_provider import PersonaPlexUnavailable
        from voice_router import select_call_provider
        decision = select_call_provider(str(language) if language else "en", consent=True)
        if decision.provider == "personaplex":
            from voice_manager import relay_personaplex_call

            async def _connect(url: str):
                from websockets.asyncio.client import connect as websocket_connect
                context = websocket_connect(url, max_size=2_000_000, open_timeout=15, close_timeout=3)
                socket = await context.__aenter__()

                class _Socket:
                    async def send(self, data: bytes) -> None:
                        await socket.send(data)

                    async def recv(self) -> bytes:
                        return await socket.recv()

                    async def close(self) -> None:
                        await context.__aexit__(None, None, None)

                return _Socket()

            try:
                from audio_converter import opus_codec
                await relay_personaplex_call(
                    websocket,
                    stream_sid=stream_sid,
                    caller=str(start.get("from") or start.get("callfrom") or ""),
                    destination=str(start.get("to") or start.get("callto") or ""),
                    language=decision.language,
                    connect=_connect,
                    voice=str(custom.get("voice") or "") if isinstance(custom, dict) else None,
                    persona=str(custom.get("persona") or "") if isinstance(custom, dict) else None,
                    style=str(custom.get("style") or "") if isinstance(custom, dict) else None,
                    note=str(custom.get("note") or "") if isinstance(custom, dict) else None,
                    codec=opus_codec(),
                )
                return
            except PersonaPlexUnavailable:
                if not _live_ready():
                    await websocket.close(code=1011)
                    return
        elif decision.provider == "unavailable":
            await websocket.close(code=1011)
            return
        if not _live_ready():
            await websocket.close(code=1011)
            return

        # Imported lazily so backend text/API features work without the optional
        # telephony dependency being loaded at module import time.
        from websockets.asyncio.client import connect as websocket_connect

        async with websocket_connect(
            "wss://api.openai.com/v1/live/sessions",
            additional_headers={"Authorization": f"Bearer {api_key}"},
            max_size=2_000_000,
            open_timeout=15,
            close_timeout=3,
        ) as live:
            caller = str(start.get("from") or start.get("callfrom") or "")
            destination = str(start.get("to") or start.get("callto") or "")
            call_started = datetime.now(timezone.utc)
            call_outcome = "completed"
            transcript_parts: list[str] = []
            await live.send(json.dumps(live_session_start(model, voice, caller, destination)))
            ready = False
            for _ in range(12):
                event = json.loads(await asyncio.wait_for(live.recv(), timeout=15))
                if event.get("type") == "session.started":
                    ready = True
                    break
                if event.get("type") == "error":
                    await websocket.close(code=1011)
                    return
            if not ready:
                await websocket.close(code=1011)
                return

            if not stream_sid:
                stream_sid = str(start.get("stream_sid") or start.get("stream sid") or "")
            if not stream_sid:
                await websocket.close(code=4400)
                return

            await live.send(json.dumps({"type": "response.create"}))
            output_buffer = bytearray()
            sequence = 1

            async def caller_to_model():
                nonlocal call_outcome
                try:
                    while True:
                        incoming = json.loads(await websocket.receive_text())
                        event_type = incoming.get("event")
                        if event_type == "stop":
                            call_outcome = "completed"
                            return
                        if event_type == "media":
                            audio = decode_exotel_media(incoming)
                            if audio:
                                await live.send(json.dumps({
                                    "type": "session.input_audio.append",
                                    "audio": base64.b64encode(audio).decode("ascii"),
                                }))
                        elif event_type == "dtmf":
                            # Do not interpret keypad input as authorization or payment.
                            continue
                except WebSocketDisconnect:
                    # Treat a transport disconnect as an interrupted call, but return
                    # normally so the shared finalizer can persist the partial transcript.
                    call_outcome = "interrupted"
                    return

            async def model_to_caller():
                nonlocal sequence, call_outcome
                while True:
                    message = json.loads(await live.recv())
                    event_type = message.get("type")
                    # Collect text-only transcript events for the call record; never save audio.
                    transcript = message.get("transcript")
                    if isinstance(transcript, str) and transcript.strip() and event_type in {
                        "session.input_audio.transcription.completed",
                        "session.input_audio.transcription.done",
                        "session.output_audio_transcription.done",
                        "session.output_audio.transcription.done",
                        "session.output_text.done",
                    }:
                        speaker = "Caller" if event_type.startswith("session.input_audio") else "CHERRY AI"
                        transcript_parts.append(f"{speaker}: {transcript.strip()}")
                    if event_type == "session.output_audio.delta":
                        try:
                            output_buffer.extend(base64.b64decode(message.get("delta", ""), validate=True))
                        except (binascii.Error, ValueError):
                            continue
                        while len(output_buffer) >= EXOTEL_FRAME_BYTES:
                            chunk = bytes(output_buffer[:EXOTEL_FRAME_BYTES])
                            del output_buffer[:EXOTEL_FRAME_BYTES]
                            outgoing = {
                                "event": "media",
                                "sequence_number": sequence,
                                "stream_sid": stream_sid,
                                "media": {
                                    "chunk": sequence,
                                    "timestamp": (sequence - 1) * 100,
                                    "payload": base64.b64encode(chunk).decode("ascii"),
                                },
                            }
                            await websocket.send_text(json.dumps(outgoing))
                            sequence += 1
                    elif event_type == "session.input_audio.speech_started":
                        await websocket.send_text(json.dumps({"event": "clear", "stream_sid": stream_sid}))
                    elif event_type in {"session.closed", "error"}:
                        # A model-side close before Exotel's explicit stop is not a
                        # successful call completion; preserve the partial transcript.
                        call_outcome = "interrupted"
                        return

            inbound = asyncio.create_task(caller_to_model())
            outbound = asyncio.create_task(model_to_caller())
            done, pending = await asyncio.wait({inbound, outbound}, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            call_outcome = _outcome_from_task_errors(done, call_outcome)
            # Store a partial text transcript even if a caller disconnects or the
            # live provider closes unexpectedly. Never propagate task exception text.
            try:
                from call_summary_store import store_call
                call_ended = datetime.now(timezone.utc)
                store_call(call_started.isoformat(), call_ended.isoformat(), caller, destination, call_outcome, int((call_ended-call_started).total_seconds()), '\n'.join(transcript_parts))
            except Exception:
                pass
            if output_buffer:
                # Exotel's voicebot stream expects at least 100 ms (3.2 KB) per frame.
                output_buffer.extend(b"\x00" * (EXOTEL_FRAME_BYTES - len(output_buffer) % EXOTEL_FRAME_BYTES))
                while output_buffer:
                    chunk = bytes(output_buffer[:EXOTEL_FRAME_BYTES])
                    del output_buffer[:EXOTEL_FRAME_BYTES]
                    await websocket.send_text(json.dumps({
                        "event": "media", "sequence_number": sequence, "stream_sid": stream_sid,
                        "media": {"chunk": sequence, "timestamp": (sequence - 1) * 100,
                                  "payload": base64.b64encode(chunk).decode("ascii")},
                    }))
                    sequence += 1
    except (WebSocketDisconnect, asyncio.TimeoutError, json.JSONDecodeError, ValueError):
        return
    except Exception:
        # Do not leak provider keys, caller audio, or exception text to the phone.
        try:
            await websocket.close(code=1011)
        except Exception:
            pass
