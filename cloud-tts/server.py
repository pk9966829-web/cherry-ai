"""Authenticated HTTP inference service for CHERRY AI Indic Parler-TTS."""
from __future__ import annotations

import hmac
import os

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

import model_loader

app = FastAPI(title="CHERRY AI Cloud TTS", docs_url=None, redoc_url=None)


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=800)
    language: str = Field(default="hindi", pattern="^(hindi|english|kannada|tamil|telugu)$")
    speaker: str = Field(default="Divya", pattern="^(Divya|Anu|Kavitha|Lalitha)$")
    style: str = Field(
        default="conversational",
        pattern="^(conversational|warm|cheerful|calm|professional)$",
    )


def _authorize(authorization: str | None) -> None:
    expected = os.getenv("CHERRY_TTS_SERVICE_TOKEN", "").strip()
    scheme, _, supplied = (authorization or "").partition(" ")
    if not expected or scheme.lower() != "bearer" or not hmac.compare_digest(
        supplied.strip(), expected
    ):
        raise HTTPException(status_code=401, detail="Unauthorized TTS service request.")


@app.get("/health")
def health():
    return {"status": "ok", **model_loader.model_status()}


@app.post("/v1/speak")
def speak(
    request: SpeakRequest,
    authorization: str | None = Header(default=None),
):
    _authorize(authorization)
    try:
        audio = model_loader.generate_wav(
            request.text.strip(), request.language, request.speaker, request.style
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except model_loader.WorkerBusy as exc:
        raise HTTPException(status_code=429, detail="TTS worker is busy. Retry shortly.") from exc
    except Exception as exc:
        # Do not leak model paths, provider details, or credentials to callers.
        raise HTTPException(status_code=503, detail="TTS generation is temporarily unavailable.") from exc
    return Response(
        content=audio,
        media_type="audio/wav",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )
