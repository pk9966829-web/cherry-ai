"""Explicit, opt-in microphone and speaker smoke checks.

Audio is processed in memory only. This utility never writes or uploads recordings.
Install optional dependencies with: py -3.12 -m pip install sounddevice
"""
from __future__ import annotations

import argparse
import math
import sys
from array import array
from typing import Any


def rms_level(samples: Any) -> float:
    """Return root-mean-square amplitude for an iterable of numeric samples."""
    values = [float(value) for value in samples]
    if not values:
        return 0.0
    return math.sqrt(sum(value * value for value in values) / len(values))


def load_audio_backend():
    try:
        import sounddevice as sd
    except ImportError as exc:
        raise RuntimeError(
            "Optional dependency missing. Install with: py -3.12 -m pip install sounddevice"
        ) from exc
    return sd


def list_devices(sd) -> list[dict[str, Any]]:
    devices = []
    for index, device in enumerate(sd.query_devices()):
        devices.append({
            "index": index,
            "name": str(device.get("name", "Unknown device")),
            "inputs": int(device.get("max_input_channels", 0)),
            "outputs": int(device.get("max_output_channels", 0)),
        })
    return devices


def check_microphone(sd, seconds: float, device: int | None = None) -> dict[str, Any]:
    """Capture a short sample in memory; return metrics only, never audio bytes."""
    import numpy as np

    if not 1 <= seconds <= 5:
        raise ValueError("Microphone sample duration must be between 1 and 5 seconds.")
    recording = sd.rec(
        int(seconds * 16000), samplerate=16000, channels=1,
        dtype="float32", device=device,
    )
    sd.wait()
    level = rms_level(np.asarray(recording).reshape(-1))
    return {
        "status": "PASS" if level > 0.0001 else "FAIL",
        "rms_level": round(level, 7),
        "sample_rate": 16000,
        "duration_seconds": seconds,
        "audio_saved": False,
    }


def check_speaker(sd, seconds: float, device: int | None = None) -> dict[str, Any]:
    """Play a quiet synthetic reference tone; no voice or external media is used."""
    import numpy as np

    if not 1 <= seconds <= 3:
        raise ValueError("Speaker test duration must be between 1 and 3 seconds.")
    sample_rate = 16000
    count = int(seconds * sample_rate)
    samples = array("f", (
        0.08 * math.sin(2 * math.pi * 440 * index / sample_rate)
        for index in range(count)
    ))
    sd.play(np.asarray(samples), samplerate=sample_rate, device=device)
    sd.wait()
    return {
        "status": "MANUAL REQUIRED",
        "tone_hz": 440,
        "duration_seconds": seconds,
        "amplitude": 0.08,
        "audio_saved": False,
        "note": "Confirm the tone was audible; software playback cannot verify physical speaker output.",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list-devices", action="store_true")
    parser.add_argument("--allow-microphone", action="store_true",
                        help="Explicitly authorize a short in-memory microphone sample.")
    parser.add_argument("--allow-speaker", action="store_true",
                        help="Explicitly authorize playback of a quiet synthetic 440 Hz tone.")
    parser.add_argument("--seconds", type=float, default=2.0)
    parser.add_argument("--device", type=int)
    args = parser.parse_args(argv)

    if not (args.list_devices or args.allow_microphone or args.allow_speaker):
        parser.error("Choose --list-devices, --allow-microphone, or --allow-speaker.")
    try:
        sd = load_audio_backend()
        if args.list_devices:
            for item in list_devices(sd):
                print(f"[{item['index']}] {item['name']} (in={item['inputs']}, out={item['outputs']})")
        if args.allow_microphone:
            result = check_microphone(sd, args.seconds, args.device)
            print(f"Microphone: {result['status']} (RMS={result['rms_level']})")
            if result["status"] != "PASS":
                return 1
        if args.allow_speaker:
            result = check_speaker(sd, min(args.seconds, 3), args.device)
            print(f"Speaker: {result['status']} — {result['note']}")
        return 0
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
