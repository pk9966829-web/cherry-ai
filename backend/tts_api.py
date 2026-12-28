"""Cloud-backed CHERRY AI speech generation API.

Speech synthesis is optional and isolated from the companion intelligence pipeline.
"""
import asyncio

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from tts_client import TTSServiceError, generate_speech, is_tts_configured

router = APIRouter(prefix="/tts", tags=["CHERRY AI TTS"])

SUPPORTED_LANGUAGES = ["hindi", "english", "kannada", "tamil", "telugu"]


class SpeakRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=800)
    language: str = Field(default="hindi", pattern="^(hindi|english|kannada|tamil|telugu)$")
    speaker: str = Field(default="auto", min_length=1, max_length=40)
    style: str = Field(default="neutral", pattern="^(neutral|warm|cheerful|calm|empathetic|curious|expressive)$")


@router.post("/speak")
async def speak(req: SpeakRequest):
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
        "status": "ready" if configured else "not_configured",
        "engine": "ai4bharat/indic-parler-tts",
        "mode": "remote",
        "configured": configured,
        "loaded": None,
        "languages": SUPPORTED_LANGUAGES,
    }
