"""Paired-device API for cloud-hosted CHERRY AI speech synthesis.

The application backend never imports PyTorch or loads the Parler-TTS model.
"""
import asyncio
import os

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from tts_client import RunPodTTSClient, TTSUnavailable
from voice_api import _authenticate_voice_device

router = APIRouter(prefix="/tts", tags=["CHERRY AI TTS"])

_client = None


def get_tts():
    global _client
    if _client is None:
        _client = RunPodTTSClient()
    return _client


class SpeakRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=800)
    language: str = Field(default="hindi", pattern="^(hindi|english|kannada|tamil|telugu)$")
    speaker: str = Field(default="Divya", pattern="^(Divya|Anu|Kavitha|Lalitha)$")
    style: str = Field(
        default="conversational",
        pattern="^(conversational|warm|cheerful|calm|professional)$",
    )


@router.post("/speak")
async def speak(
    req: SpeakRequest,
    authorization: str | None = Header(default=None),
):
    # Reuse the same paired Android/desktop device authentication as voice turns.
    _authenticate_voice_device(authorization)
    try:
        audio_bytes = await asyncio.to_thread(
            get_tts().speak,
            req.text.strip(),
            language=req.language,
            speaker=req.speaker,
            style=req.style,
        )
    except TTSUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Speech generation is temporarily unavailable.",
        ) from exc
    return Response(
        content=audio_bytes,
        media_type="audio/wav",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/health")
async def health():
    return {
        "status": "configured" if (
            os.getenv("RUNPOD_API_KEY", "").strip()
            and os.getenv("RUNPOD_TTS_ENDPOINT_ID", "").strip()
        ) else "not_configured",
        "engine": "ai4bharat/indic-parler-tts",
        "execution": "runpod_serverless_flex",
        "languages": ["hindi", "english", "kannada", "tamil", "telugu"],
        "loaded_locally": False,
    }
