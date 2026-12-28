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
