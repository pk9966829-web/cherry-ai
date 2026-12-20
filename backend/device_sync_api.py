"""Authenticated account/device synchronization feed."""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field, StrictInt

from device_registry import DeviceRegistry
from device_sync_store import DeviceSyncError, DeviceSyncStore
from identity_api import _account

router = APIRouter(prefix="/identity/sync", tags=["CHERRY AI Device Synchronization"])
_db_path = Path(os.getenv("VOSI_AGENT_DB_PATH", str(Path(__file__).with_name("vosi_agent.db"))))
devices = DeviceRegistry(_db_path)
sync_store = DeviceSyncStore(_db_path)


class SyncAcknowledgeRequest(BaseModel):
    cursor: StrictInt = Field(ge=0)


def _sync_error(exc: DeviceSyncError):
    raise HTTPException(status_code=409 if "ahead" in str(exc) or "backwards" in str(exc) else 422,
                        detail=str(exc)) from exc


@router.get("/changes")
def get_sync_changes(after: int = Query(default=0, ge=0),
                     limit: int = Query(default=100, ge=1, le=100),
                     authorization: str | None = Header(default=None)):
    account = _account(authorization)
    try:
        return {"success": True, **sync_store.changes(account["user_id"], after, limit)}
    except DeviceSyncError as exc:
        _sync_error(exc)


@router.post("/ack")
def acknowledge_sync(request: SyncAcknowledgeRequest,
                     authorization: str | None = Header(default=None),
                     x_vosi_device_token: str | None = Header(default=None)):
    account = _account(authorization)
    try:
        device = devices.authenticate(x_vosi_device_token)
    except Exception as exc:
        from agent_runtime import AgentRuntimeError
        if isinstance(exc, AgentRuntimeError):
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        raise
    if device.get("user_id") != account["user_id"]:
        raise HTTPException(status_code=403, detail="This device is not linked to the authenticated account.")
    try:
        return {"success": True, **sync_store.acknowledge(
            account["user_id"], device["device_id"], request.cursor)}
    except DeviceSyncError as exc:
        _sync_error(exc)
