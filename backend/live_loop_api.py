"""HTTP control plane for the live observe-act loop.

These routes never skip plan_guard, approvals, or consent. They expose status
for the floating panel and overlay.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from desktop.live_capture import LiveCaptureError, LiveCapturePipeline, default_frame_source
from desktop.live_loop import LiveObserveActLoop, RecordingActionSink, get_live_loop, reset_live_loop
from live_asr import asr_config, transcribe_wav_chunk
from live_settings import apply_saved_settings, public_settings, save_settings

apply_saved_settings()
from nemotron_client import FallbackPlanner, NemotronClient

router = APIRouter(prefix="/live", tags=["CHERRY live loop"])
_PROBE_CACHE: dict[str, Any] = {"at": 0.0, "payload": None}
_SHARED_CLIENT: NemotronClient | None = None


def _get_client() -> NemotronClient:
    global _SHARED_CLIENT
    if _SHARED_CLIENT is None:
        _SHARED_CLIENT = NemotronClient()
    return _SHARED_CLIENT


def _ensure_loop() -> LiveObserveActLoop:
    loop = get_live_loop()
    if loop.planner is None:
        loop.planner = FallbackPlanner(_get_client())
    return loop


@router.get("/status")
def live_status() -> dict[str, Any]:
    loop = get_live_loop()
    payload = loop.status()
    import time

    now = time.monotonic()
    if _PROBE_CACHE["payload"] is None or now - float(_PROBE_CACHE["at"]) >= 12.0:
        _PROBE_CACHE["payload"] = _get_client().status()
        _PROBE_CACHE["at"] = now
    payload["nemotron"] = dict(_PROBE_CACHE["payload"])
    asr = asr_config()
    payload["asr"] = {k: v for k, v in asr.items() if k != "api_key"}
    payload["execution_authorized"] = False
    return payload


@router.post("/start")
def live_start(body: dict[str, Any] | None = None) -> dict[str, Any]:
    body = body or {}
    if body.get("consent") is not True:
        raise HTTPException(status_code=403, detail="Live capture requires explicit session consent.")
    lite = os.getenv("VOSI_LITE_MODE", "true").strip().lower() not in {"0", "false", "no", "off"}
    fps = body.get("fps", 4 if lite else 8)
    try:
        fps_value = float(fps)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="fps must be a number.") from exc
    mode = str(body.get("mode") or "preview").strip().lower()
    loop = reset_live_loop(
        LiveObserveActLoop(
            capture=LiveCapturePipeline(default_frame_source(), target_fps=fps_value),
            planner=FallbackPlanner(_get_client()),
            sink=RecordingActionSink(),
        )
    )
    loop.mode = "preview"
    if mode == "drive":
        if body.get("drive_enabled") is not True:
            raise HTTPException(status_code=403, detail="Drive mode requires drive_enabled=true.")
        binding = loop.bind_drive()
        if not binding.get("bound"):
            raise HTTPException(status_code=409, detail=binding.get("reason") or "Drive executor is unavailable.")
    try:
        status = loop.start(consent=True)
    except (LiveCaptureError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    status["nemotron"] = _get_client().status()
    return status


@router.post("/pause")
def live_pause() -> dict[str, Any]:
    return _ensure_loop().pause()


@router.post("/resume")
def live_resume() -> dict[str, Any]:
    try:
        return _ensure_loop().resume()
    except LiveCaptureError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/stop")
def live_stop() -> dict[str, Any]:
    return get_live_loop().stop()


@router.post("/approve")
def live_approve(body: dict[str, Any] | None = None) -> dict[str, Any]:
    body = body or {}
    try:
        return _ensure_loop().approve(str(body.get("step_id") or ""))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/audio")
def live_audio(body: dict[str, Any] | None = None) -> dict[str, Any]:
    body = body or {}
    raw = body.get("wav_base64")
    if not isinstance(raw, str) or not raw.strip():
        raise HTTPException(status_code=422, detail="wav_base64 is required.")
    import base64

    try:
        wav = base64.b64decode(raw, validate=True)
    except Exception as exc:
        raise HTTPException(status_code=422, detail="wav_base64 is invalid.") from exc
    result = transcribe_wav_chunk(wav)
    get_live_loop().remember_audio(wav)
    snapshot = None
    if result.get("ok") and result.get("text"):
        snapshot = get_live_loop().update_transcript(str(result["text"]), final=body.get("final") is True)
    return {
        "success": bool(result.get("ok")),
        "asr": {k: v for k, v in result.items() if k != "api_key"},
        "transcript": snapshot,
        "execution_authorized": False,
    }


@router.post("/transcript")
def live_transcript(body: dict[str, Any] | None = None) -> dict[str, Any]:
    body = body or {}
    text = body.get("text")
    if not isinstance(text, str):
        raise HTTPException(status_code=422, detail="text is required.")
    loop = get_live_loop()
    snapshot = loop.update_transcript(text, final=body.get("final") is True)
    return {"success": True, "transcript": snapshot, "execution_authorized": False}


@router.get("/selfcheck")
def live_selfcheck() -> dict[str, Any]:
    import time

    checks: list[dict[str, Any]] = []
    client = NemotronClient()
    started = time.perf_counter()
    probe = client.probe()
    latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
    checks.append({
        "name": "model",
        "ok": bool(probe.get("reachable")),
        "detail": f"{client.provider} {client.model} {probe.get('reason')} in {latency_ms} ms",
    })
    vision = client.vision_model or ""
    vision_listed = False
    if probe.get("reachable") and vision:
        try:
            models = client.session.get(client.base_url + "/models", headers=client._headers(), timeout=4.0)
            payload = models.json() if models.ok else {}
            ids = [str(item.get("id") or "") for item in payload.get("data") or [] if isinstance(item, dict)]
            vision_listed = vision in ids or not ids
        except Exception:
            vision_listed = False
    checks.append({
        "name": "vision_model",
        "ok": bool(vision) and (vision_listed or not probe.get("reachable")),
        "detail": (
            f"{vision} is configured"
            + (" and listed by the provider." if vision_listed else ".")
            if vision
            else "No vision model is configured; frames will use OCR plus the text model."
        ),
    })
    loop = get_live_loop()
    fps = loop.capture.stats.fps() if loop.capture.stats.started_at else 0.0
    if loop.started:
        capture_ok = fps >= 1.0
        capture_detail = f"Capture is running at {fps} FPS."
    else:
        capture_ok = False
        capture_detail = "Capture is idle. Start the live loop with consent, then run self-check again to measure FPS."
    checks.append({"name": "capture", "ok": capture_ok, "detail": capture_detail})
    pairing = _executor_pairing()
    checks.append(pairing)
    asr = asr_config()
    checks.append({
        "name": "asr",
        "ok": asr.get("provider") == "browser" or bool(asr.get("api_key_configured") or asr.get("provider") == "local"),
        "detail": f"ASR provider {asr.get('provider')}.",
    })
    try:
        import cherry_tts  # noqa: F401
        tts_ok = True
        tts_detail = "cherry_tts import succeeded. Playback still needs the local voice weights."
    except Exception as exc:
        tts_ok = False
        tts_detail = f"cherry_tts unavailable: {type(exc).__name__}. The panel can fall back to browser speech."
    checks.append({"name": "tts", "ok": tts_ok, "detail": tts_detail})
    return {
        "ok": all(item["ok"] for item in checks),
        "checks": checks,
        "execution_authorized": False,
    }


def _executor_pairing() -> dict[str, Any]:
    import os

    if os.name != "nt" or os.getenv("PYTEST_CURRENT_TEST") or os.getenv("VOSI_LIVE_DRIVE_FAKE", "").strip().lower() in {"1", "true", "yes"}:
        return {
            "name": "executor",
            "ok": True,
            "detail": "This environment uses the fake drive executor. Pair the Windows desktop before Start drive on the owner's PC.",
        }
    try:
        from desktop.executor import DesktopExecutor

        real = DesktopExecutor(base_url=os.getenv("CHERRY_BACKEND_URL", "http://127.0.0.1:8001"))
    except Exception as exc:
        return {"name": "executor", "ok": False, "detail": f"Desktop executor could not start: {type(exc).__name__}."}
    if not real.device_token or not real.device_id:
        return {"name": "executor", "ok": False, "detail": "Desktop executor is not paired."}
    return {"name": "executor", "ok": True, "detail": "Desktop executor is paired."}


@router.get("/timeline")
def live_timeline() -> dict[str, Any]:
    loop = get_live_loop()
    return {"events": loop.timeline(), "execution_authorized": False}


@router.get("/timeline/export")
def live_timeline_export() -> dict[str, Any]:
    return get_live_loop().export_timeline()


@router.get("/settings")
def live_settings_get() -> dict[str, Any]:
    return public_settings()


@router.post("/settings")
def live_settings_set(body: dict[str, Any] | None = None) -> dict[str, Any]:
    global _SHARED_CLIENT
    try:
        saved = save_settings(body or {})
        _SHARED_CLIENT = None
        _PROBE_CACHE["payload"] = None
        _PROBE_CACHE["at"] = 0.0
        return saved
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/overlay")
def live_overlay() -> dict[str, Any]:
    status = get_live_loop().status()
    return {
        "watching": status.get("watching") or [],
        "pending_target": status.get("pending_target"),
        "highlight": status.get("highlight"),
        "held": status.get("held") or [],
        "speak": status.get("speak") or "",
        "paused": status.get("paused"),
        "running": status.get("running"),
        "execution_authorized": False,
    }
