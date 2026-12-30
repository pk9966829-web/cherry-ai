"""Local resource diagnostics. This does not expose account or file data."""
from __future__ import annotations

import ipaddress

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from resource_manager import PROFILES, resources

router = APIRouter(tags=["CHERRY AI resources"])


class ProfileRequest(BaseModel):
    profile: str


def _loopback(request: Request) -> None:
    host = request.client.host if request.client else ""
    if host == "testclient":
        return
    try:
        if ipaddress.ip_address(host).is_loopback:
            return
    except ValueError:
        pass
    raise HTTPException(status_code=403, detail="Resource status is available only on this computer.")


def _tts_status() -> tuple[bool, str]:
    try:
        from tts_api import get_tts

        engine = get_tts()
        return bool(engine.loaded), str(engine.device)
    except Exception:
        return False, "unavailable"


@router.get("/system/resources")
def system_resources(request: Request):
    _loopback(request)
    loaded, device = _tts_status()
    body = resources.snapshot(tts_loaded=loaded, tts_device=device)
    body["profiles"] = list(PROFILES)
    return body


@router.get("/system/telemetry")
def system_telemetry(request: Request):
    """Privacy-safe local performance telemetry snapshot (no keys, screenshots, or prompts)."""
    _loopback(request)
    loaded, device = _tts_status()
    snapshot = resources.snapshot(tts_loaded=loaded, tts_device=device)
    capture: dict = {}
    timings: dict = {}
    try:
        from desktop.live_loop import get_live_loop

        loop = get_live_loop()
        status = loop.status()
        raw_capture = status.get("capture") or {}
        capture = {
            "running": bool(status.get("running")),
            "fps_target": raw_capture.get("fps_target", 0.0),
            "fps_emitted": raw_capture.get("fps_emitted", 0.0),
            "captured": raw_capture.get("captured", 0),
            "emitted": raw_capture.get("emitted", 0),
            "duplicates": raw_capture.get("duplicates", 0),
            "blocked": raw_capture.get("blocked", 0),
            "last_encode_ms": raw_capture.get("last_encode_ms", 0.0),
        }
        timings = status.get("timings") or {}
    except Exception:
        capture = {"running": False}
    return {
        "memory": snapshot.get("memory"),
        "process_cpu_pct": snapshot.get("process_cpu_pct"),
        "pressure": snapshot.get("pressure"),
        "profile": snapshot.get("profile"),
        "active_workers": snapshot.get("active_workers"),
        "queue_depth": snapshot.get("queue_depth"),
        "queue_limit": snapshot.get("queue_limit"),
        "worker_limit": snapshot.get("worker_limit"),
        "capture": capture,
        "timings": timings,
        "dedicated_gpu_required": False,
    }


@router.post("/system/resources/profile")
def set_system_profile(request: Request, payload: ProfileRequest):
    _loopback(request)
    try:
        selected = resources.set_profile(payload.profile.strip().lower())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    loaded, device = _tts_status()
    body = resources.snapshot(tts_loaded=loaded, tts_device=device)
    body["profile"] = selected
    return body
