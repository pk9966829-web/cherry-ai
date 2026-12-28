"""RunPod Serverless worker for CHERRY AI Indic Parler-TTS."""
from __future__ import annotations

import base64
import io
import os
import threading

import runpod
import soundfile as sf
import torch
from parler_tts import ParlerTTSForConditionalGeneration
from transformers import AutoTokenizer

MODEL_ID = os.getenv("CHERRY_TTS_MODEL_ID", "ai4bharat/indic-parler-tts")
MAX_TEXT_CHARS = 800
_model = None
_tokenizer = None
_description_tokenizer = None
_sample_rate = None
_generation_lock = threading.BoundedSemaphore(1)

LANGUAGE_SPEAKERS = {
    "hindi": {"Divya", "Rohit", "Aman", "Rani"},
    "english": {"Thoma", "Mary", "Swapna", "Dinesh", "Meera", "Jatin", "Aakash", "Sneha", "Kabir", "Tisha", "Priya", "Tarun", "Gauri", "Nisha", "Raghav", "Kavya", "Ravi", "Vikas", "Riya"},
    "kannada": {"Suresh", "Anu", "Chetan", "Vidya"},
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


@runpod.serverless.register_prestart_hook
def load_model():
    """Load the gated model once per worker, before the worker accepts jobs."""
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


def generate_audio(text: str, language: str, speaker: str, style: str) -> bytes:
    description = (
        f"{speaker} speaks {language} with {STYLE_PROMPTS[style]}. "
        "The recording is very clear, close-sounding and has no background noise."
    )
    description_inputs = _description_tokenizer(description, return_tensors="pt").to("cuda:0")
    prompt_inputs = _tokenizer(text, return_tensors="pt").to("cuda:0")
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


def handler(job):
    """RunPod queue handler. Return base64 WAV in a JSON-compatible result."""
    if _model is None:
        return {"error": "Speech model is not ready."}
    data = job.get("input") if isinstance(job, dict) else None
    if not isinstance(data, dict):
        return {"error": "Invalid speech request."}

    text = data.get("text")
    language = data.get("language", "hindi")
    speaker = data.get("speaker", "auto")
    style = data.get("style", "neutral")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT_CHARS:
        return {"error": "Text must contain 1 to 800 characters."}
    if language not in LANGUAGE_SPEAKERS:
        return {"error": "Unsupported language."}
    if not isinstance(speaker, str) or not isinstance(style, str) or style not in STYLE_PROMPTS:
        return {"error": "Invalid speaker or speaking style."}
    if speaker.lower() == "auto":
        speaker = DEFAULT_SPEAKERS[language]
    if speaker not in LANGUAGE_SPEAKERS[language]:
        return {"error": "Speaker is not available for the selected language."}

    if not _generation_lock.acquire(blocking=False):
        return {"error": "Speech worker is busy; retry the request."}
    try:
        audio = generate_audio(text.strip(), language, speaker, style)
        return {
            "audio_base64": base64.b64encode(audio).decode("ascii"),
            "content_type": "audio/wav",
            "sample_rate": _sample_rate,
            "language": language,
            "speaker": speaker,
            "style": style,
        }
    except Exception:
        # Provider logs remain server-side; never return stack traces to callers.
        return {"error": "Speech generation failed."}
    finally:
        _generation_lock.release()


if __name__ == "__main__":
    runpod.serverless.start({"handler": handler, "prestart_timeout": 600})
