"""RunPod Serverless Flex handler for CHERRY AI Indic Parler-TTS."""
from __future__ import annotations

import base64
import binascii

import model_loader


MAX_TEXT_LENGTH = 800
ALLOWED_LANGUAGES = {"hindi", "english", "kannada", "tamil", "telugu"}
ALLOWED_SPEAKERS = {"Divya", "Anu", "Kavitha", "Lalitha"}
ALLOWED_STYLES = {"conversational", "warm", "cheerful", "calm", "professional"}


def handler(job: dict) -> dict:
    """Generate a WAV and return base64 JSON-safe output to RunPod."""
    data = job.get("input") if isinstance(job, dict) else None
    if not isinstance(data, dict):
        raise ValueError("Job input must be an object.")

    text = data.get("text")
    language = data.get("language", "hindi")
    speaker = data.get("speaker", "Divya")
    style = data.get("style", "conversational")

    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT_LENGTH:
        raise ValueError("Text must contain 1 to 800 characters.")
    if not isinstance(language, str) or language not in ALLOWED_LANGUAGES:
        raise ValueError("Unsupported language.")
    if not isinstance(speaker, str) or speaker not in ALLOWED_SPEAKERS:
        raise ValueError("Unsupported speaker.")
    if not isinstance(style, str) or style not in ALLOWED_STYLES:
        raise ValueError("Unsupported speaking style.")

    wav_bytes = model_loader.generate_wav(text.strip(), language, speaker, style)
    if not isinstance(wav_bytes, bytes) or not wav_bytes.startswith(b"RIFF"):
        raise RuntimeError("TTS model did not produce a valid WAV response.")

    return {
        "audio_base64": base64.b64encode(wav_bytes).decode("ascii"),
        "content_type": "audio/wav",
        "format": "wav",
    }


if __name__ == "__main__":
    import runpod

    @runpod.serverless.register_prestart_hook
    def load_model_before_accepting_jobs():
        model_loader.warmup()

    runpod.serverless.start({
        "handler": handler,
        "prestart_timeout": 600,
    })
