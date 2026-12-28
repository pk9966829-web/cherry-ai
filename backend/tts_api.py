from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from cherry_tts import CherryTTS

router = APIRouter(prefix="/tts", tags=["CHERRY AI TTS"])

# Load once at startup
tts = CherryTTS()

class SpeakRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=800)
    language: str = Field(default="hindi", pattern="^(hindi|english|kannada|tamil|telugu)$")
    speaker: str = Field(default="Divya")

@router.post("/speak")
async def speak(req: SpeakRequest):
    try:
        audio_bytes = tts.speak(req.text, language=req.language, speaker=req.speaker)
        return Response(content=audio_bytes, media_type="audio/wav")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"TTS generation failed: {str(e)}")

@router.get("/health")
async def health():
    return {"status": "ok", "engine": "ai4bharat/indic-parler-tts", "languages": ["hindi", "english", "kannada", "tamil", "telugu"]}
