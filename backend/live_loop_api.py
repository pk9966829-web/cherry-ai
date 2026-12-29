"""HTTP control plane for the live observe-act loop.

These routes never skip plan_guard, approvals, or consent. They expose status
for the floating panel and overlay.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from desktop.live_capture import LiveCaptureError, LiveCapturePipeline, default_frame_source
from desktop.live_loop import LiveObserveActLoop, RecordingActionSink, get_live_loop, reset_live_loop
from nemotron_client import FallbackPlanner, NemotronClient

router = APIRouter(prefix="/live", tags=["CHERRY live loop"])


def _ensure_loop() -> LiveObserveActLoop:
    loop = get_live_loop()
    if loop.planner is None:
        loop.planner = FallbackPlanner(NemotronClient())
    return loop


@router.get("/status")
def live_status() -> dict[str, Any]:
    loop = get_live_loop()
    payload = loop.status()
    client = NemotronClient()
    payload["nemotron"] = client.status()
    payload["execution_authorized"] = False
    return payload


@router.post("/start")
def live_start(body: dict[str, Any] | None = None) -> dict[str, Any]:
    body = body or {}
    if body.get("consent") is not True:
        raise HTTPException(status_code=403, detail="Live capture requires explicit session consent.")
    fps = body.get("fps", 8)
    try:
        fps_value = float(fps)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="fps must be a number.") from exc
    loop = reset_live_loop(
        LiveObserveActLoop(
            capture=LiveCapturePipeline(default_frame_source(), target_fps=fps_value),
            planner=FallbackPlanner(NemotronClient()),
            sink=RecordingActionSink(),
        )
    )
    loop.mode = "preview"
    try:
        status = loop.start(consent=True)
    except (LiveCaptureError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    status["nemotron"] = NemotronClient().status()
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


@router.post("/transcript")
def live_transcript(body: dict[str, Any] | None = None) -> dict[str, Any]:
    body = body or {}
    text = body.get("text")
    if not isinstance(text, str):
        raise HTTPException(status_code=422, detail="text is required.")
    loop = get_live_loop()
    snapshot = loop.update_transcript(text, final=body.get("final") is True)
    return {"success": True, "transcript": snapshot, "execution_authorized": False}


@router.get("/overlay")
def live_overlay() -> dict[str, Any]:
    status = get_live_loop().status()
    return {
        "watching": status.get("watching") or [],
        "pending_target": status.get("pending_target"),
        "held": status.get("held") or [],
        "speak": status.get("speak") or "",
        "paused": status.get("paused"),
        "running": status.get("running"),
        "execution_authorized": False,
    }
