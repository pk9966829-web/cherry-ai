"""Run one real Indic Parler-TTS check when this computer can actually load the model.

This file does not invent audio results. If the weights cannot be downloaded or
do not fit in memory, it prints the measured blocker and exits with status 2.
"""
from __future__ import annotations

import json
import time
import traceback

from cherry_tts import (
    REQUIRED_LANGUAGES,
    VOICES,
    WEIGHT_FILE_MB,
    available_memory_mb,
    build_description,
    validate_wav,
)


SAMPLES = {
    "english": "Hello, this is a short test.",
    "hindi": "नमस्ते, यह एक छोटा परीक्षण है।",
    "kannada": "ನಮಸ್ಕಾರ, ಇದು ಒಂದು ಚಿಕ್ಕ ಪರೀಕ್ಷೆ.",
    "tamil": "வணக்கம், இது ஒரு சிறிய சோதனை.",
}


def _model_access() -> str:
    try:
        import urllib.request

        request = urllib.request.Request(
            "https://huggingface.co/ai4bharat/indic-parler-tts/resolve/main/config.json",
            method="GET",
        )
        with urllib.request.urlopen(request, timeout=20) as response:
            return f"metadata {response.status}"
    except Exception as exc:
        return str(exc)


def main() -> int:
    cuda = False
    torch_version = None
    try:
        import torch

        torch_version = torch.__version__
        cuda = bool(torch.cuda.is_available())
    except Exception as exc:
        torch_version = f"unavailable: {exc}"
    available = available_memory_mb()
    report: dict[str, object] = {
        "model": "ai4bharat/indic-parler-tts",
        "weight_file_mb": WEIGHT_FILE_MB,
        "memory_available_mb": available,
        "torch": torch_version,
        "cuda_available": cuda,
        "gpu_test": "NOT TESTED",
        "cpu_test": "NOT RUN",
        "load_seconds": None,
        "combinations": {},
        "emotion": "NOT TESTED",
        "identity_listening_test": "NOT TESTED",
    }
    report["model_access"] = _model_access()
    needed = WEIGHT_FILE_MB + 1200
    if not cuda and available is not None and available < needed:
        report["cpu_test"] = "BLOCKED"
        report["blocker"] = (
            f"CPU inference was not started. Free RAM is {available} MB and the weights need about {needed} MB."
        )
        print(json.dumps(report, indent=2))
        return 2
    try:
        from cherry_tts import CherryTTS

        engine = CherryTTS(device_preference="gpu" if cuda else "cpu")
        started = time.perf_counter()
        engine.load()
        report["load_seconds"] = round(time.perf_counter() - started, 2)
        report["device"] = engine.device
        report["memory_after_load_mb"] = available_memory_mb()
        for voice in VOICES:
            for language in REQUIRED_LANGUAGES:
                key = f"{voice}/{language}"
                sample_started = time.perf_counter()
                payload = engine.speak(SAMPLES[language], voice=voice, language=language)
                info = validate_wav(payload)
                info["seconds"] = round(time.perf_counter() - sample_started, 2)
                info["description_has_voice"] = VOICES[voice]["name"] in build_description(voice, language)
                report["combinations"][key] = info
        report["cpu_test" if engine.device == "cpu" else "gpu_test"] = "GENERATED"
        if engine.device == "cuda":
            report["gpu_test"] = "GENERATED"
        else:
            report["gpu_test"] = "NOT TESTED"
        report["identity_listening_test"] = "NOT TESTED"
        report["emotion"] = "NOT TESTED"
        report["note"] = "WAV files were generated. They were not played to a listener, so voice difference and emotion are not claimed."
    except Exception as exc:
        report["cpu_test"] = "FAILED"
        report["blocker"] = str(exc)
        report["traceback"] = traceback.format_exc(limit=4)
        print(json.dumps(report, indent=2))
        return 2
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
