from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

router = APIRouter(prefix="/tts", tags=["CHERRY AI TTS"])

_tts = None
_load_error = None

def get_tts():
    global _tts, _load_error
    if _tts is not None:
        return _tts
    try:
        from cherry_tts import CherryTTS
        _tts = CherryTTS()
        _load_error = None
        return _tts
    except Exception as exc:
        _load_error = str(exc)
        raise

class SpeakRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=800)
    language: str = Field(default="hindi", pattern="^(hindi|english|kannada|tamil|telugu)$")
    speaker: str = Field(default="Divya")

@router.post("/speak")
async def speak(req: SpeakRequest):
    try:
        engine = get_tts()
        audio_bytes = engine.speak(req.text, language=req.language, speaker=req.speaker)
        return Response(content=audio_bytes, media_type="audio/wav")
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"TTS generation failed: {str(e)}")

@router.get("/health")
async def health():
    return {
        "status": "ok" if _tts is not None else "not_loaded",
        "engine": "ai4bharat/indic-parler-tts",
        "loaded": _tts is not None,
        "error": _load_error,
        "languages": ["hindi", "english", "kannada", "tamil", "telugu"],
    }
