"""Cloud-backed CHERRY AI speech generation API.

Speech synthesis is optional and isolated from the companion intelligence pipeline.
Only paired companion devices may request synthesis, preventing public abuse of the
billable cloud inference worker.
"""
import asyncio

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from companion_core_api import _paired_account_device
from tts_client import TTSServiceError, generate_speech, is_tts_configured
from voice_api import _authenticate_voice_device

router = APIRouter(prefix="/tts", tags=["CHERRY AI TTS"])

SUPPORTED_LANGUAGES = ["hindi", "english", "kannada", "tamil", "telugu"]


class SpeakRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=800)
    language: str = Field(default="hindi", pattern="^(hindi|english|kannada|tamil|telugu)$")
    speaker: str = Field(default="auto", min_length=1, max_length=40)
    style: str = Field(default="neutral", pattern="^(neutral|warm|cheerful|calm|empathetic|curious|expressive)$")


def _authorize_tts_device(authorization: str | None, account_token: str | None):
    if account_token:
        _paired_account_device(authorization, f"Bearer {account_token.strip()}")
    else:
        _authenticate_voice_device(authorization)


@router.post("/speak")
async def speak(
    req: SpeakRequest,
    authorization: str | None = Header(default=None),
    x_vosi_account_token: str | None = Header(default=None),
):
    _authorize_tts_device(authorization, x_vosi_account_token)
    if not req.text.strip():
        raise HTTPException(status_code=422, detail="Speech text cannot be empty.")
    try:
        audio_bytes = await asyncio.to_thread(
            generate_speech, req.text.strip(), req.language, req.speaker.strip(), req.style
        )
        return Response(
            content=audio_bytes,
            media_type="audio/wav",
            headers={"Cache-Control": "no-store"},
        )
    except TTSServiceError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Speech generation is temporarily unavailable.",
        ) from exc


@router.get("/health")
async def health():
    configured = is_tts_configured()
    return {
        "status": "configured" if configured else "not_configured",
        "engine": "ai4bharat/indic-parler-tts",
        "mode": "remote",
        "configured": configured,
        "loaded": None,
        "languages": SUPPORTED_LANGUAGES,
    }
