"""GPU-backed Indic Parler-TTS inference service for CHERRY AI.

Run one model instance per worker. This service is intended for a GPU container,
not the lightweight CHERRY AI desktop/backend process.
"""
from __future__ import annotations

import asyncio
import hmac
import io
import os
import threading
from contextlib import asynccontextmanager

import soundfile as sf
import torch
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from parler_tts import ParlerTTSForConditionalGeneration
from transformers import AutoTokenizer

MODEL_ID = os.getenv("CHERRY_TTS_MODEL_ID", "ai4bharat/indic-parler-tts")
SERVICE_TOKEN = os.getenv("CHERRY_TTS_SERVICE_TOKEN", "").strip()
MAX_TEXT_CHARS = 800
MAX_CONCURRENT_GENERATIONS = max(1, min(2, int(os.getenv("CHERRY_TTS_MAX_CONCURRENCY", "1"))))

LANGUAGE_SPEAKERS = {
    "hindi": {"Divya", "Rohit", "Aman", "Rani"},
    "english": {"Mary", "Thoma", "Swapna", "Dinesh", "Meera", "Jatin", "Aakash", "Sneha", "Kabir", "Tisha", "Priya", "Tarun", "Gauri", "Nisha", "Raghav", "Kavya", "Ravi", "Vikas", "Riya"},
    "kannada": {"Anu", "Suresh", "Chetan", "Vidya"},
    "tamil": {"Kavitha", "Jaya"},
    "telugu": {"Lalitha", "Prakash", "Kiran"},
}
DEFAULT_SPEAKERS = {
    "hindi": "Divya", "english": "Mary", "kannada": "Anu",
    "tamil": "Kavitha", "telugu": "Lalitha",
}
STYLE_PROMPTS = {
    "neutral": "natural conversational delivery, balanced pitch and moderate speaking speed",
    "warm": "warm, friendly and reassuring delivery, gently expressive, moderate speaking speed",
    "cheerful": "cheerful and upbeat delivery, bright expressive tone, moderate speaking speed",
    "calm": "calm and composed delivery, soft expressive tone, slightly slower speaking speed",
    "empathetic": "empathetic and caring delivery, gentle tone, measured speaking speed",
    "curious": "curious and engaged delivery, lightly animated tone, natural speaking speed",
    "expressive": "highly expressive but natural delivery, varied intonation and conversational pacing",
}

_model = None
_tokenizer = None
_description_tokenizer = None
_sample_rate = None
_generation_lock = threading.BoundedSemaphore(MAX_CONCURRENT_GENERATIONS)


def load_model():
    global _model, _tokenizer, _description_tokenizer, _sample_rate
    if _model is not None:
        return
    if not torch.cuda.is_available():
        raise RuntimeError("A CUDA GPU is required for the cloud TTS worker.")
    hf_token = os.getenv("HF_TOKEN", "").strip() or None
    _model = ParlerTTSForConditionalGeneration.from_pretrained(
        MODEL_ID, torch_dtype=torch.float16, token=hf_token
    ).to("cuda:0")
    _model.eval()
    _tokenizer = AutoTokenizer.from_pretrained(MODEL_ID, token=hf_token)
    _description_tokenizer = AutoTokenizer.from_pretrained(
        _model.config.text_encoder._name_or_path, token=hf_token
    )
    _sample_rate = _model.config.sampling_rate


def _authorize(authorization: str | None):
    scheme, _, supplied = (authorization or "").partition(" ")
    if not SERVICE_TOKEN or scheme.lower() != "bearer" or not hmac.compare_digest(supplied, SERVICE_TOKEN):
        raise HTTPException(status_code=401, detail="Unauthorized.")


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    language: str = Field(pattern="^(hindi|english|kannada|tamil|telugu)$")
    speaker: str = Field(default="auto", min_length=1, max_length=40)
    style: str = Field(default="neutral", pattern="^(neutral|warm|cheerful|calm|empathetic|curious|expressive)$")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not SERVICE_TOKEN:
        raise RuntimeError("CHERRY_TTS_SERVICE_TOKEN must be configured.")
    await asyncio.to_thread(load_model)
    yield


app = FastAPI(title="CHERRY AI Cloud TTS", lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ready" if _model is not None else "starting", "model": MODEL_ID, "loaded": _model is not None}


@app.post("/speak")
async def speak(request: SpeakRequest, authorization: str | None = Header(default=None)):
    _authorize(authorization)
    if _model is None:
        raise HTTPException(status_code=503, detail="Speech model is not ready.")
    speaker = DEFAULT_SPEAKERS[request.language] if request.speaker.lower() == "auto" else request.speaker
    if speaker not in LANGUAGE_SPEAKERS[request.language]:
        raise HTTPException(status_code=422, detail="The selected speaker is not available for this language.")

    description = (
        f"{speaker} speaks {request.language} with {STYLE_PROMPTS[request.style]}. "
        "The recording is very clear, close-sounding and has no background noise."
    )

    acquired = await asyncio.to_thread(_generation_lock.acquire, True, 120)
    if not acquired:
        raise HTTPException(status_code=503, detail="Speech service is busy. Please retry.")
    try:
        def generate():
            description_inputs = _description_tokenizer(description, return_tensors="pt").to("cuda:0")
            prompt_inputs = _tokenizer(request.text.strip(), return_tensors="pt").to("cuda:0")
            with torch.inference_mode():
                generated = _model.generate(
                    input_ids=description_inputs.input_ids,
                    attention_mask=description_inputs.attention_mask,
                    prompt_input_ids=prompt_inputs.input_ids,
                    prompt_attention_mask=prompt_inputs.attention_mask,
                )
            audio = generated.float().cpu().numpy().squeeze()
            output = io.BytesIO()
            sf.write(output, audio, _sample_rate, format="WAV", subtype="PCM_16")
            return output.getvalue()
        audio_bytes = await asyncio.to_thread(generate)
        return Response(content=audio_bytes, media_type="audio/wav", headers={"Cache-Control": "no-store"})
    except HTTPException:
        raise
    except Exception as exc:
        # Do not expose model/provider internals to the calling backend.
        raise HTTPException(status_code=503, detail="Speech generation failed.") from exc
    finally:
        _generation_lock.release()
