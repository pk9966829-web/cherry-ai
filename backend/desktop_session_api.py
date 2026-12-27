"""Local desktop session helpers. These routes never execute a desktop action."""
from __future__ import annotations

import hmac
import os
import sys
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, HTTPException

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from desktop.app_notes import NOTES, AppNoteError
from desktop.capture_scope import ProviderConsent
from desktop.readiness import readiness_report
from local_model import local_model_status
from desktop.session_control import INPUT_CAPABILITIES, SessionControl, _KIND
from desktop.target_marker import target_marker

router = APIRouter(prefix="/agent/desktop", tags=["CHERRY desktop session"])
CONSENT = ProviderConsent()


def _authorize(authorization: str | None) -> None:
    expected = os.getenv("VOSI_AGENT_TOKEN", "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="VOSI agent API is disabled until VOSI_AGENT_TOKEN is configured.")
    scheme, separator, supplied = (authorization or "").partition(" ")
    token = supplied.strip() if separator and scheme.lower() == "bearer" else ""
    if not token or not hmac.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Invalid VOSI agent token.")


@router.post("/preview")
def preview_step(body: dict[str, Any], authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Show the target and whether this mode would post input. Nothing is executed."""
    _authorize(authorization)
    step = body.get("step") if isinstance(body, dict) else None
    if not isinstance(step, dict):
        raise HTTPException(status_code=422, detail="A step object is required.")
    mode = body.get("mode") or "dry_run"
    drive_enabled = bool(body.get("drive_enabled"))
    try:
        control = SessionControl(mode=str(mode), drive_enabled=drive_enabled)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    capability = str(step.get("capability") or "")
    decision = control.decide(_KIND.get(capability, capability))
    marker = target_marker(step)
    return {
        "posted": False,
        "execution_authorized": False,
        "would_post": bool(decision["post"]) and capability in INPUT_CAPABILITIES,
        "decision": decision,
        "target": marker,
    }


@router.post("/readiness")
def readiness(body: dict[str, Any], authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _authorize(authorization)
    probes = dict(body) if isinstance(body, dict) else {}
    status = local_model_status()
    probes["local_model_configured"] = status["usable"] is True
    report = readiness_report(probes)
    report["local_model"] = {
        "usable": status["usable"],
        "configured": status["configured"],
        "loopback": status["loopback"],
        "model": status["model"],
        "reason": status["reason"],
    }
    return report


@router.post("/consent")
def consent(body: dict[str, Any], authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _authorize(authorization)
    account_id = body.get("account_id") if isinstance(body, dict) else None
    provider = body.get("provider") if isinstance(body, dict) else None
    try:
        statement = CONSENT.statement(str(provider or ""))
        if body.get("accept") is True:
            CONSENT.accept(str(account_id or ""), str(provider or ""))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "statement": statement,
        "accepted": CONSENT.allows(str(account_id or ""), str(provider or "")),
        "execution_authorized": False,
    }


@router.post("/notes")
def add_note(body: dict[str, Any], authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _authorize(authorization)
    try:
        NOTES.add(str(body.get("account_id") or ""), str(body.get("app") or ""), str(body.get("note") or ""))
    except AppNoteError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    app = str(body.get("app") or "")
    return {
        "notes": NOTES.for_target(str(body.get("account_id") or ""), app),
        "execution_authorized": False,
    }
