"""Device-authenticated account synchronization feed.

Background clients authenticate with their paired device token. The registry resolves
that token to its currently linked account; an unlinked or revoked device cannot read
or acknowledge account changes.
"""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field, StrictInt

from agent_runtime import AgentRuntimeError
from device_registry import DeviceRegistry
from device_sync_store import DeviceSyncError, DeviceSyncStore

router = APIRouter(prefix="/identity/sync", tags=["CHERRY AI Device Synchronization"])
_db_path = Path(os.getenv("VOSI_AGENT_DB_PATH", str(Path(__file__).with_name("vosi_agent.db"))))
devices = DeviceRegistry(_db_path)
sync_store = DeviceSyncStore(_db_path)


class SyncAcknowledgeRequest(BaseModel):
    cursor: StrictInt = Field(ge=0)


def _linked_device(token: str | None) -> dict:
    try:
        device = devices.authenticate(token)
    except AgentRuntimeError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    user_id = device.get("user_id")
    if not isinstance(user_id, str) or not user_id:
        raise HTTPException(status_code=403, detail="This device is not linked to an account.")
    return device


def _sync_error(exc: DeviceSyncError):
    message = str(exc)
    status = 409 if "ahead" in message or "backwards" in message else 422
    raise HTTPException(status_code=status, detail=message) from exc


@router.get("/changes")
def get_sync_changes(
    after: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=100),
    x_vosi_device_token: str | None = Header(default=None),
):
    device = _linked_device(x_vosi_device_token)
    try:
        return {"success": True, "account_id": device["user_id"],
                **sync_store.changes(device["user_id"], after, limit),
                "acknowledged_cursor": sync_store.acknowledged_cursor(device["user_id"], device["device_id"])}
    except DeviceSyncError as exc:
        _sync_error(exc)


@router.post("/ack")
def acknowledge_sync(
    request: SyncAcknowledgeRequest,
    x_vosi_device_token: str | None = Header(default=None),
):
    device = _linked_device(x_vosi_device_token)
    try:
        return {"success": True, **sync_store.acknowledge(
            device["user_id"], device["device_id"], request.cursor)}
    except DeviceSyncError as exc:
        _sync_error(exc)
