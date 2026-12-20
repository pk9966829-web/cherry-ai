"""Explicit, opt-in microphone and speaker smoke checks.

Audio is processed in memory only. This utility never writes or uploads recordings.
Install optional dependencies with: py -3.12 -m pip install sounddevice numpy
"""
from __future__ import annotations

import argparse
import math
import sys
from array import array
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scripts.selftest_evidence import (
    environment_metadata, make_run_id, write_report_atomic,
)

ROOT = Path(__file__).resolve().parents[1]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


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
            "Optional audio dependency missing. Install sounddevice and numpy."
        ) from exc
    try:
        import numpy  # noqa: F401
    except ImportError as exc:
        raise RuntimeError(
            "Optional NumPy dependency missing. Install sounddevice and numpy."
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
        "failure_code": None if level > 0.0001 else "LOW_INPUT_LEVEL",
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
        "failure_code": "MANUAL_CONFIRMATION_REQUIRED",
        "note": "Confirm the tone was audible; software playback cannot verify physical speaker output.",
    }


def failure_code_for(exc: BaseException) -> str:
    if isinstance(exc, ImportError) or (
        isinstance(exc, RuntimeError) and "dependency missing" in str(exc).lower()
    ):
        return "AUDIO_BACKEND_MISSING"
    if isinstance(exc, PermissionError):
        return "MICROPHONE_PERMISSION_OR_DEVICE"
    if isinstance(exc, OSError):
        return "MICROPHONE_PERMISSION_OR_DEVICE"
    if isinstance(exc, ValueError):
        return "INVALID_TEST_CONFIGURATION"
    if isinstance(exc, RuntimeError):
        return "MICROPHONE_PERMISSION_OR_DEVICE"
    return "AUDIO_TEST_ERROR"


def build_evidence(steps: list[dict[str, Any]], status: str) -> dict[str, Any]:
    finished_at = utc_now()
    safe_steps: list[dict[str, Any]] = []
    for raw in steps:
        step_started = raw.get("started_at", finished_at)
        safe_step: dict[str, Any] = {
            "name": str(raw.get("name") or "audio-hardware-check")[:120],
            "status": raw.get("status", "BLOCKED"),
            "started_at": step_started,
            "finished_at": raw.get("finished_at", finished_at),
        }
        failure_code = raw.get("failure_code")
        if failure_code:
            safe_step["failure_code"] = failure_code
        summary = raw.get("output_summary") or raw.get("summary") or raw.get("note")
        if summary:
            safe_step["output_summary"] = str(summary)[:2000]
        duration = raw.get("duration_seconds")
        if duration is not None:
            safe_step["duration_seconds"] = duration
        safe_steps.append(safe_step)
    started_at = safe_steps[0]["started_at"] if safe_steps else finished_at
    return {
        "schema_version": 2,
        "run_id": make_run_id(),
        "product": "CHERRY AI",
        "profile": "voice-hardware",
        "description": "Explicit local microphone and/or speaker smoke checks.",
        "status": status,
        "environment": environment_metadata(ROOT),
        "started_at": started_at,
        "finished_at": finished_at,
        "steps": safe_steps,
        "limitations": [
            "Audio samples are processed in memory and are never included in evidence.",
            "Speaker playback remains MANUAL REQUIRED until a person confirms audibility.",
            "A microphone PASS proves only that a non-silent sample was captured; it does not certify speech recognition quality.",
            "Device names, audio samples, credentials and environment variables are not stored in this report.",
        ],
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
    parser.add_argument("--report", type=Path,
                        help="Optional JSON evidence path (defaults to artifacts/selftest/voice-hardware.json).")
    args = parser.parse_args(argv)

    if not (args.list_devices or args.allow_microphone or args.allow_speaker):
        parser.error("Choose --list-devices, --allow-microphone, or --allow-speaker.")
    if args.list_devices and not (args.allow_microphone or args.allow_speaker):
        try:
            sd = load_audio_backend()
            for item in list_devices(sd):
                print(f"[{item['index']}] {item['name']} (in={item['inputs']}, out={item['outputs']})")
            return 0
        except (RuntimeError, ValueError, OSError) as exc:
            print(f"BLOCKED: {exc}", file=sys.stderr)
            return 2

    steps: list[dict[str, Any]] = []
    started = utc_now()
    exit_code = 0
    try:
        sd = load_audio_backend()
        if args.list_devices:
            for item in list_devices(sd):
                print(f"[{item['index']}] {item['name']} (in={item['inputs']}, out={item['outputs']})")
        if args.allow_microphone:
            started_at = utc_now()
            result = check_microphone(sd, args.seconds, args.device)
            steps.append({
                "name": "microphone-capture",
                "started_at": started_at,
                **result,
                "summary": "Short sample captured in memory; audio bytes discarded.",
            })
            print(f"Microphone: {result['status']} (RMS={result['rms_level']})")
            if result["status"] != "PASS":
                exit_code = 1
        if args.allow_speaker:
            started_at = utc_now()
            result = check_speaker(sd, min(args.seconds, 3), args.device)
            steps.append({
                "name": "speaker-playback",
                "started_at": started_at,
                **result,
                "summary": "Synthetic tone played; human audibility confirmation is still required.",
            })
            print(f"Speaker: {result['status']} — {result['note']}")
    except Exception as exc:
        code = failure_code_for(exc)
        steps.append({
            "name": "audio-hardware-check",
            "started_at": started,
            "status": "BLOCKED",
            "failure_code": code,
            "error": "Audio check could not complete; inspect the local console for details.",
            "summary": "Audio check could not complete; inspect local device permissions and dependencies.",
        })
        print(f"BLOCKED [{code}]: {exc}", file=sys.stderr)
        exit_code = 2

    statuses = {step["status"] for step in steps}
    if exit_code == 2:
        overall = "BLOCKED"
    elif exit_code == 1 or "FAIL" in statuses:
        overall = "FAIL"
    elif "MANUAL REQUIRED" in statuses:
        overall = "MANUAL REQUIRED"
    else:
        overall = "PASS"

    report = build_evidence(steps, overall)
    destination = args.report or (ROOT / "artifacts" / "selftest" / "voice-hardware.json")
    try:
        written = write_report_atomic(report, destination)
        print(f"Evidence: {written}")
    except (OSError, ValueError) as exc:
        print(f"Could not write evidence report: {type(exc).__name__}", file=sys.stderr)
        return 2
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
