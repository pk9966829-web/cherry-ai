"""Lazy, process-local Indic Parler-TTS model loader for the cloud GPU worker."""
from __future__ import annotations

import io
import os
import threading

_MODEL_ID = os.getenv("CHERRY_TTS_MODEL_ID", "ai4bharat/indic-parler-tts")
_model = None
_tokenizer = None
_description_tokenizer = None
_sample_rate = None
_device = None
_load_lock = threading.Lock()
_generation_lock = threading.BoundedSemaphore(value=max(1, int(os.getenv("CHERRY_TTS_MAX_CONCURRENCY", "1"))))


class WorkerBusy(RuntimeError):
    """Raised only when the worker has reached its configured generation limit."""


LANGUAGE_NAMES = {
    "hindi": "Hindi",
    "english": "English",
    "kannada": "Kannada",
    "tamil": "Tamil",
    "telugu": "Telugu",
}
SPEAKERS_BY_LANGUAGE = {
    "hindi": {"Divya", "Rohit"},
    "english": {"Mary", "Thoma"},
    "kannada": {"Anu", "Suresh"},
    "tamil": {"Jaya", "Kavitha"},
    "telugu": {"Lalitha", "Prakash"},
}
DEFAULT_SPEAKERS = {
    "hindi": "Divya",
    "english": "Mary",
    "kannada": "Anu",
    "tamil": "Jaya",
    "telugu": "Lalitha",
}
STYLE_DESCRIPTORS = {
    "conversational": "natural, clear, friendly conversational delivery at a moderate pace",
    "warm": "warm, reassuring, gentle delivery with natural phrasing",
    "cheerful": "bright, upbeat, expressive delivery without sounding exaggerated",
    "calm": "calm, composed, soft delivery with measured pacing",
    "professional": "polished, clear, confident professional delivery",
}


def _load():
    global _model, _tokenizer, _description_tokenizer, _sample_rate, _device
    if _model is not None:
        return
    with _load_lock:
        if _model is not None:
            return
        import torch
        from parler_tts import ParlerTTSForConditionalGeneration
        from transformers import AutoTokenizer

        if not torch.cuda.is_available() and os.getenv("CHERRY_TTS_ALLOW_CPU", "false").strip().lower() not in {"1", "true", "yes"}:
            raise RuntimeError("A CUDA GPU is required for cloud TTS inference.")
        _device = "cuda" if torch.cuda.is_available() else "cpu"
        dtype = torch.float16 if _device == "cuda" else torch.float32
        model = ParlerTTSForConditionalGeneration.from_pretrained(
            _MODEL_ID, torch_dtype=dtype
        ).to(_device)
        tokenizer = AutoTokenizer.from_pretrained(_MODEL_ID)
        description_tokenizer = AutoTokenizer.from_pretrained(
            model.config.text_encoder._name_or_path
        )
        _model = model
        _tokenizer = tokenizer
        _description_tokenizer = description_tokenizer
        _sample_rate = model.config.sampling_rate


def model_status():
    return {
        "model_id": _MODEL_ID,
        "loaded": _model is not None,
        "device": _device,
        "languages": sorted(LANGUAGE_NAMES),
    }


def generate_wav(text: str, language: str, speaker: str, style: str) -> bytes:
    if language not in LANGUAGE_NAMES:
        raise ValueError("Unsupported language.")
    if speaker not in SPEAKERS_BY_LANGUAGE[language]:
        raise ValueError("Speaker is not supported for the selected language.")
    if style not in STYLE_DESCRIPTORS:
        raise ValueError("Unsupported speaking style.")

    _load()
    if not _generation_lock.acquire(blocking=False):
        raise WorkerBusy("TTS worker is busy; retry shortly.")
    try:
        import soundfile as sf
        import torch

        description = (
            f"{speaker} speaks {LANGUAGE_NAMES[language]} in a {STYLE_DESCRIPTORS[style]}. "
            "The voice is intelligible and consistent, with very clear audio "
            "and no background noise."
        )
        desc_inputs = _description_tokenizer(description, return_tensors="pt").to(_device)
        prompt_inputs = _tokenizer(text, return_tensors="pt").to(_device)
        with torch.inference_mode():
            generation = _model.generate(
                input_ids=desc_inputs.input_ids,
                attention_mask=desc_inputs.attention_mask,
                prompt_input_ids=prompt_inputs.input_ids,
                prompt_attention_mask=prompt_inputs.attention_mask,
            )
        audio = generation.detach().cpu().numpy().squeeze()
        output = io.BytesIO()
        sf.write(output, audio, _sample_rate, format="WAV")
        return output.getvalue()
    finally:
        _generation_lock.release()


def warmup() -> None:
    """Load weights once during worker startup, before it receives a job."""
    _load()
