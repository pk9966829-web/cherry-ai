"""Local Indic Parler-TTS for CHERRY AI.

Speaker names are conditioning text for ai4bharat/indic-parler-tts. They are not
proof that the four voices stay distinct, or that an emotion word changes the
recording. Those claims need listening tests.
"""
from __future__ import annotations

import io
import os
import threading
import wave
from typing import Any

MODEL_ID = "ai4bharat/indic-parler-tts"
# Measured from the Hugging Face file listing for model.safetensors. Not a listening result.
WEIGHT_FILE_MB = 3751
CPU_HEADROOM_MB = 1200

VOICES: dict[str, dict[str, str]] = {
    "divya": {
        "name": "Divya",
        "summary": "Natural conversational voice",
        "conditioning": "Divya's voice is clear and moderately paced, with a very close recording and almost no background noise.",
    },
    "anu": {
        "name": "Anu",
        "summary": "Natural conversational voice",
        "conditioning": "Anu's voice is clear and moderately paced, with a very close recording and almost no background noise.",
    },
    "kavitha": {
        "name": "Kavitha",
        "summary": "Natural conversational voice",
        "conditioning": "Kavitha's voice is clear and moderately paced, with a very close recording and almost no background noise.",
    },
    "lalitha": {
        "name": "Lalitha",
        "summary": "Natural conversational voice",
        "conditioning": "Lalitha's voice is clear and moderately paced, with a very close recording and almost no background noise.",
    },
}

LANGUAGES = {
    "english": "English",
    "hindi": "Hindi",
    "kannada": "Kannada",
    "tamil": "Tamil",
    "telugu": "Telugu",
}

REQUIRED_LANGUAGES = ("english", "hindi", "kannada", "tamil")

EMOTIONS = {
    "neutral": "",
    "happy": " The delivery sounds pleased.",
    "excited": " The delivery sounds energetic.",
    "curious": " The delivery sounds interested.",
    "calm": " The delivery sounds calm.",
    "empathetic": " The delivery sounds gentle.",
    "sad": " The delivery sounds subdued.",
    "confident": " The delivery sounds steady.",
}

RATES = {
    "slow": "slightly slow",
    "moderate": "moderate",
    "fast": "slightly fast",
}

# Prompt hints only. Indic Parler-TTS does not expose a verified emotion control.
EMOTION_VERIFIED = False
IDENTITY_VERIFIED = False


class VoiceConfigError(ValueError):
    """The requested voice, language, emotion, or device is not usable."""


def normalize_voice(value: str | None) -> str:
    key = str(value or "").strip().lower()
    if key not in VOICES:
        raise VoiceConfigError("Choose Divya, Anu, Kavitha, or Lalitha.")
    return key


def normalize_language(value: str | None) -> str:
    key = str(value or "").strip().lower()
    if key not in LANGUAGES:
        raise VoiceConfigError("Choose English, Hindi, Kannada, Tamil, or Telugu.")
    return key


def detect_language(text: str) -> str:
    """Detect the response script. Devanagari is reported as Hindi, which also covers other Devanagari languages."""
    counts = {"hindi": 0, "kannada": 0, "tamil": 0, "telugu": 0}
    for char in text or "":
        code = ord(char)
        if 0x0900 <= code <= 0x097F:
            counts["hindi"] += 1
        elif 0x0C80 <= code <= 0x0CFF:
            counts["kannada"] += 1
        elif 0x0B80 <= code <= 0x0BFF:
            counts["tamil"] += 1
        elif 0x0C00 <= code <= 0x0C7F:
            counts["telugu"] += 1
    best = max(counts, key=counts.get)
    if counts[best] > 0:
        return best
    return "english"


def build_description(voice: str, language: str, emotion: str = "neutral", speaking_rate: str = "moderate") -> str:
    voice_key = normalize_voice(voice)
    language_key = normalize_language(language)
    emotion_key = str(emotion or "neutral").strip().lower()
    rate_key = str(speaking_rate or "moderate").strip().lower()
    if emotion_key not in EMOTIONS:
        raise VoiceConfigError("That speaking style is not available.")
    if rate_key not in RATES:
        raise VoiceConfigError("Choose a slow, moderate, or fast speaking rate.")
    base = VOICES[voice_key]["conditioning"]
    pace = RATES[rate_key]
    if pace != "moderate":
        base = base.replace("moderately paced", pace)
    return f"{base} The speaker is speaking {LANGUAGES[language_key]}.{EMOTIONS[emotion_key]}"


def available_memory_mb() -> int | None:
    """Best-effort free RAM. None means this computer did not report it."""
    try:
        import ctypes

        if hasattr(ctypes, "windll"):
            class MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = MemoryStatus()
            status.dwLength = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.ullAvailPhys / (1024 * 1024))
    except Exception:
        pass
    try:
        for line in open("/proc/meminfo", encoding="utf-8"):
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except Exception:
        return None
    return None


def runtime_resources(cuda_available: bool = False) -> dict[str, Any]:
    available = available_memory_mb()
    cpu_fits = available is None or available >= WEIGHT_FILE_MB + CPU_HEADROOM_MB
    return {
        "cuda_available": bool(cuda_available),
        "gpu_tested": False,
        "memory_available_mb": available,
        "weight_file_mb": WEIGHT_FILE_MB,
        "cpu_headroom_mb": CPU_HEADROOM_MB,
        "cpu_load_possible": bool(cpu_fits),
        "identity_verified": IDENTITY_VERIFIED,
        "emotion_verified": EMOTION_VERIFIED,
    }


def ensure_cpu_memory() -> None:
    available = available_memory_mb()
    if available is None:
        return
    needed = WEIGHT_FILE_MB + CPU_HEADROOM_MB
    if available < needed:
        raise VoiceConfigError(
            f"This computer has about {available} MB free. Indic Parler-TTS weights are {WEIGHT_FILE_MB} MB and need about {needed} MB free before CPU speech can start."
        )


def select_execution_device(preference: str, cuda_available: bool) -> str:
    choice = str(preference or "auto").strip().lower()
    if choice not in {"auto", "cpu", "gpu"}:
        raise VoiceConfigError("Choose Automatic, CPU, or a compatible GPU.")
    if choice == "cpu":
        return "cpu"
    if choice == "gpu":
        if not cuda_available:
            raise VoiceConfigError("No compatible GPU is available. Choose CPU or Automatic.")
        return "cuda"
    return "cuda" if cuda_available else "cpu"


def wav_bytes_from_samples(samples: list[int], sample_rate: int) -> bytes:
    if sample_rate < 8000 or not samples:
        raise VoiceConfigError("Generated audio was empty.")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        frames = bytearray()
        for sample in samples:
            bounded = max(-32767, min(32767, int(sample)))
            frames += int(bounded).to_bytes(2, "little", signed=True)
        handle.writeframes(frames)
    return buffer.getvalue()


def validate_wav(payload: bytes) -> dict[str, int]:
    if not payload or len(payload) < 44:
        raise VoiceConfigError("Generated audio was empty.")
    with wave.open(io.BytesIO(payload), "rb") as handle:
        rate = handle.getframerate()
        frames = handle.getnframes()
        channels = handle.getnchannels()
        width = handle.getsampwidth()
    if channels != 1 or width != 2 or rate < 8000 or frames < 1:
        raise VoiceConfigError("Generated audio was not a valid speech recording.")
    return {"sample_rate": rate, "frames": frames, "duration_ms": int(frames * 1000 / rate)}


class CherryTTS:
    """One shared local model. Construction does not load weights."""

    def __init__(self, model_id: str = MODEL_ID, device_preference: str = "auto", generator: Any = None, sample_rate: int = 44100):
        self.model_id = model_id
        self.device_preference = device_preference
        self._generator = generator
        self.sample_rate = sample_rate
        self.device = "unloaded"
        self.load_error: str | None = None
        self._model = None
        self._tokenizer = None
        self._desc_tokenizer = None
        self._lock = threading.Lock()
        self._loaded = generator is not None

    @property
    def loaded(self) -> bool:
        return self._loaded

    def configure_device(self, preference: str) -> None:
        select_execution_device(preference, False if preference == "cpu" else preference == "gpu")
        with self._lock:
            if self._model is not None and preference != self.device_preference:
                raise VoiceConfigError("Restart CHERRY AI before changing the voice device. The model is already loaded.")
            self.device_preference = preference

    def load(self) -> None:
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return
            try:
                if str(self.device_preference or "auto").strip().lower() == "cpu":
                    ensure_cpu_memory()
                import torch
                from parler_tts import ParlerTTSForConditionalGeneration
                from transformers import AutoTokenizer

                thread_limit = max(1, min(4, (os.cpu_count() or 4) // 2 or 1))
                torch.set_num_threads(thread_limit)

                cuda_ok = False
                try:
                    cuda_ok = bool(torch.cuda.is_available())
                except Exception:
                    cuda_ok = False
                device = select_execution_device(self.device_preference, cuda_ok)
                if device == "cpu":
                    ensure_cpu_memory()
                dtype = torch.float16 if device == "cuda" else torch.float32
                try:
                    model = ParlerTTSForConditionalGeneration.from_pretrained(self.model_id, torch_dtype=dtype).to(device)
                except Exception:
                    if device != "cuda" or self.device_preference == "gpu":
                        raise
                    device = "cpu"
                    model = ParlerTTSForConditionalGeneration.from_pretrained(self.model_id, torch_dtype=torch.float32).to("cpu")
                self._model = model
                self._tokenizer = AutoTokenizer.from_pretrained(self.model_id)
                encoder_name = self._model.config.text_encoder._name_or_path
                self._desc_tokenizer = AutoTokenizer.from_pretrained(encoder_name)
                self.sample_rate = int(self._model.config.sampling_rate)
                self.device = device
                self._loaded = True
                self.load_error = None
            except VoiceConfigError:
                raise
            except Exception as exc:
                self.load_error = str(exc)
                raise VoiceConfigError("The local voice model could not be loaded. CHERRY AI can continue without speech.") from exc

    def speak(self, text: str, voice: str = "divya", language: str = "hindi", emotion: str = "neutral", speaking_rate: str = "moderate") -> bytes:
        cleaned = " ".join(str(text or "").split())
        if not cleaned or len(cleaned) > 800:
            raise VoiceConfigError("Speech text must be between 1 and 800 characters.")
        description = build_description(voice, language, emotion, speaking_rate)
        if self._generator is not None:
            samples = self._generator(cleaned, description)
            return wav_bytes_from_samples(list(samples), self.sample_rate)
        self.load()
        import torch

        with self._lock:
            desc_inputs = self._desc_tokenizer(description, return_tensors="pt").to(self.device)
            prompt_inputs = self._tokenizer(cleaned, return_tensors="pt").to(self.device)
            with torch.inference_mode():
                generation = self._model.generate(
                    input_ids=desc_inputs.input_ids,
                    attention_mask=desc_inputs.attention_mask,
                    prompt_input_ids=prompt_inputs.input_ids,
                    prompt_attention_mask=prompt_inputs.attention_mask,
                )
            audio = generation.detach().cpu().numpy().squeeze()
        return _encode_float_audio(audio, self.sample_rate)

    def close(self) -> None:
        with self._lock:
            self._model = None
            self._tokenizer = None
            self._desc_tokenizer = None
            self._loaded = self._generator is not None
            if self._generator is None:
                self.device = "unloaded"


def _encode_float_audio(audio: Any, sample_rate: int) -> bytes:
    import numpy as np
    import soundfile as sf

    array = np.asarray(audio, dtype="float32").reshape(-1)
    if array.size < 1:
        raise VoiceConfigError("Generated audio was empty.")
    buffer = io.BytesIO()
    sf.write(buffer, array, sample_rate, format="WAV")
    buffer.seek(0)
    payload = buffer.read()
    validate_wav(payload)
    return payload


def voice_catalog() -> list[dict[str, Any]]:
    voices = []
    for key, item in VOICES.items():
        voices.append({
            "id": key,
            "name": item["name"],
            "description": item["summary"],
            "languages": list(LANGUAGES),
            "verified_languages": [],
            "identity_verified": IDENTITY_VERIFIED,
            "preview_available": True,
            "default": key == "divya",
        })
    return voices
