"""Local speech endpoints. The model stays on this computer and is not a cloud service."""
from __future__ import annotations

import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from cherry_tts import (
    EMOTION_VERIFIED,
    EMOTIONS,
    IDENTITY_VERIFIED,
    LANGUAGES,
    MODEL_ID,
    CherryTTS,
    VoiceConfigError,
    build_description,
    detect_language,
    normalize_language,
    normalize_voice,
    select_execution_device,
    voice_catalog,
    runtime_resources,
)

router = APIRouter(prefix="/tts", tags=["CHERRY AI TTS"])

_engine: CherryTTS | None = None
_engine_lock = threading.Lock()
_inference = threading.Semaphore(1)
_preference_lock = threading.Lock()


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=800)
    voice: str = Field(default="divya")
    language: str = Field(default="auto")
    emotion: str = Field(default="neutral")
    speaking_rate: str = Field(default="moderate")
    device: str = Field(default="auto")
    # Older callers sent `speaker`. It selects the same voice and never overrides language.
    speaker: str | None = None


class PreferenceRequest(BaseModel):
    voice: str = "divya"
    language: str = "auto"
    speech_enabled: bool = True
    speaking_rate: str = "moderate"
    device: str = "auto"


def _database_path() -> Path:
    configured = os.getenv("VOSI_TTS_PREFERENCE_DB", "").strip()
    path = Path(configured) if configured else Path(__file__).resolve().parent / "data" / "voice_preferences.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _connect() -> sqlite3.Connection:
    connection = sqlite3.connect(_database_path())
    connection.row_factory = sqlite3.Row
    connection.execute(
        """CREATE TABLE IF NOT EXISTS voice_preferences (
            account_id TEXT PRIMARY KEY,
            voice TEXT NOT NULL,
            language TEXT NOT NULL,
            speech_enabled INTEGER NOT NULL,
            speaking_rate TEXT NOT NULL,
            device TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )"""
    )
    return connection


def save_preferences(account_id: str, payload: PreferenceRequest) -> dict[str, Any]:
    account = str(account_id or "").strip()
    if not account or len(account) > 128:
        raise VoiceConfigError("An account is required for voice preferences.")
    voice = normalize_voice(payload.voice)
    language = payload.language.strip().lower()
    if language != "auto":
        language = normalize_language(language)
    rate = payload.speaking_rate.strip().lower()
    if rate not in {"slow", "moderate", "fast"}:
        raise VoiceConfigError("Choose a slow, moderate, or fast speaking rate.")
    device = payload.device.strip().lower()
    if device not in {"auto", "cpu", "gpu"}:
        raise VoiceConfigError("Choose Automatic, CPU, or a compatible GPU.")
    record = {
        "voice": voice,
        "language": language,
        "speech_enabled": bool(payload.speech_enabled),
        "speaking_rate": rate,
        "device": device,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    with _preference_lock, _connect() as connection:
        connection.execute(
            """INSERT INTO voice_preferences
               (account_id, voice, language, speech_enabled, speaking_rate, device, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(account_id) DO UPDATE SET
                 voice = excluded.voice,
                 language = excluded.language,
                 speech_enabled = excluded.speech_enabled,
                 speaking_rate = excluded.speaking_rate,
                 device = excluded.device,
                 updated_at = excluded.updated_at""",
            (account, record["voice"], record["language"], int(record["speech_enabled"]), record["speaking_rate"], record["device"], record["updated_at"]),
        )
    return record


def read_preferences(account_id: str) -> dict[str, Any] | None:
    with _preference_lock, _connect() as connection:
        row = connection.execute(
            "SELECT voice, language, speech_enabled, speaking_rate, device, updated_at FROM voice_preferences WHERE account_id = ?",
            (account_id,),
        ).fetchone()
    if row is None:
        return None
    return {
        "voice": row["voice"],
        "language": row["language"],
        "speech_enabled": bool(row["speech_enabled"]),
        "speaking_rate": row["speaking_rate"],
        "device": row["device"],
        "updated_at": row["updated_at"],
    }


def _account_id(authorization: str | None, account_token: str | None) -> str:
    if not account_token:
        raise HTTPException(status_code=401, detail="Sign in before saving a voice preference.")
    try:
        from companion_core_api import _paired_account_device

        _device, account = _paired_account_device(authorization, f"Bearer {account_token.strip()}")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Sign in before saving a voice preference.") from exc
    return str(account["user_id"])


def _allow_local_or_paired_device(request: Request, authorization: str | None) -> None:
    host = request.client.host if request.client else ""
    if host in {"127.0.0.1", "::1", "testclient"}:
        return
    scheme, separator, token = (authorization or "").partition(" ")
    if not separator or scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(status_code=401, detail="Pair this device before requesting speech.")
    try:
        import agent_api
        from agent_runtime import AgentRuntimeError

        device = agent_api.devices.authenticate(token.strip())
    except Exception as exc:
        raise HTTPException(status_code=401, detail="The paired-device credential is invalid or revoked.") from exc
    if device.get("platform") not in {"android", "desktop"}:
        raise HTTPException(status_code=403, detail="Speech is available only to paired CHERRY AI devices.")


def get_tts() -> CherryTTS:
    global _engine
    with _engine_lock:
        if _engine is None:
            _engine = CherryTTS(device_preference=os.getenv("VOSI_TTS_DEVICE", "auto"))
        return _engine


def shutdown_tts() -> None:
    global _engine
    with _engine_lock:
        if _engine is not None:
            _engine.close()
            _engine = None


def _resolve_language(text: str, requested: str) -> str:
    if requested.strip().lower() == "auto":
        return detect_language(text)
    return normalize_language(requested)


def _cuda_available() -> bool:
    try:
        import torch
        return bool(torch.cuda.is_available())
    except Exception:
        return False


@router.get("/health")
def health():
    engine = _engine
    cuda = _cuda_available()
    preference = os.getenv("VOSI_TTS_DEVICE", "auto")
    try:
        selected = select_execution_device(preference, cuda)
        device_error = None
    except VoiceConfigError as exc:
        selected = "unavailable"
        device_error = str(exc)
    return {
        "status": "ready" if engine and engine.loaded else "not_loaded",
        "engine": MODEL_ID,
        "model_availability": "loaded" if engine and engine.loaded else "not_checked",
        "loaded": bool(engine and engine.loaded),
        "device": engine.device if engine else selected,
        "cuda_available": cuda,
        "cpu_fallback": selected == "cpu" or (engine.device == "cpu" if engine else False),
        "languages": list(LANGUAGES),
        "voices": [item["id"] for item in voice_catalog()],
        "error": (engine.load_error if engine else None) or device_error,
        "identity_verified": IDENTITY_VERIFIED,
        "emotion_verified": EMOTION_VERIFIED,
        "loading": False,
        "resources": runtime_resources(cuda),
    }


@router.get("/voices")
def voices():
    return {
        "voices": voice_catalog(),
        "languages": [{"id": key, "name": name} for key, name in LANGUAGES.items()],
        "default_voice": "divya",
        "identity_verified": IDENTITY_VERIFIED,
        "emotion_verified": EMOTION_VERIFIED,
        "emotions": list(EMOTIONS),
        "note": "Voice names condition Indic Parler-TTS. Distinct identity and emotion have not been confirmed by listening tests.",
    }


@router.post("/speak")
def speak(request: Request, body: SpeakRequest, authorization: str | None = Header(default=None)):
    _allow_local_or_paired_device(request, authorization)
    try:
        voice = normalize_voice(body.speaker or body.voice)
        language = _resolve_language(body.text, body.language)
        build_description(voice, language, body.emotion, body.speaking_rate)
        engine = get_tts()
        if body.device != "auto" and not engine.loaded:
            engine.device_preference = body.device
        if not _inference.acquire(timeout=0.01):
            raise HTTPException(status_code=429, detail="CHERRY AI is already generating speech. Wait for it to finish.")
        try:
            audio = engine.speak(
                body.text,
                voice=voice,
                language=language,
                emotion=body.emotion,
                speaking_rate=body.speaking_rate,
            )
        finally:
            _inference.release()
    except VoiceConfigError as exc:
        status = 409 if "GPU" in str(exc) else 422
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Local speech could not be generated.") from exc
    return Response(content=audio, media_type="audio/wav", headers={"X-Cherry-Voice": voice, "X-Cherry-Language": language})


@router.get("/preferences")
def get_voice_preferences(
    authorization: str | None = Header(default=None),
    x_vosi_account_token: str | None = Header(default=None),
):
    account_id = _account_id(authorization, x_vosi_account_token)
    return {"preferences": read_preferences(account_id)}


@router.put("/preferences")
def put_voice_preferences(
    body: PreferenceRequest,
    authorization: str | None = Header(default=None),
    x_vosi_account_token: str | None = Header(default=None),
):
    account_id = _account_id(authorization, x_vosi_account_token)
    try:
        saved = save_preferences(account_id, body)
    except VoiceConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"preferences": saved}
