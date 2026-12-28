"""Authenticated delivery of action events to the paired desktop island."""
from __future__ import annotations

import asyncio
import queue
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from action_event_engine import get_engine
from action_event_models import LOCAL_STATUSES
from agent_api import _authorize_device, runtime
from agent_runtime import AgentRuntimeError


router = APIRouter(prefix="/agent", tags=["CHERRY AI Action Events"])


class LocalActionReport(BaseModel):
    action_name: str = Field(min_length=1, max_length=80)
    status: str = Field(min_length=1, max_length=32)
    description: str = Field(min_length=1, max_length=180)
    application: str | None = Field(default=None, max_length=80)
    result: str | None = Field(default=None, max_length=180)
    error: str | None = Field(default=None, max_length=180)
    task_id: str | None = Field(default=None, max_length=100)
    step_id: str | None = Field(default=None, max_length=100)
    progress: None = None


def _account(device: dict[str, Any]) -> str:
    account_id = str(device.get("user_id") or "").strip()
    if not account_id:
        raise HTTPException(status_code=403, detail="An account-linked paired device is required.")
    return account_id


def _format_sse(event) -> str:
    import json
    return f"id: {event.sequence}\ndata: {json.dumps(event.public_dict(), ensure_ascii=False)}\n\n"


@router.get("/action-events")
def list_action_events(limit: int = 50, authorization: str | None = Header(default=None)):
    device = _authorize_device(authorization)
    events = get_engine().history(_account(device), limit=limit)
    return {"success": True, "events": [event.public_dict() for event in events]}


@router.post("/action-events")
def report_local_action(report: LocalActionReport, authorization: str | None = Header(default=None)):
    """Record a finished or started local command. The client cannot approve work here."""
    device = _authorize_device(authorization)
    account_id = _account(device)
    engine = get_engine()
    if report.progress is not None:
        raise HTTPException(status_code=422, detail="Progress percentages cannot be supplied by the client.")
    if report.status not in LOCAL_STATUSES:
        raise HTTPException(status_code=422, detail="This endpoint cannot approve, reject, or invent a task result.")
    android_action = engine.allows_android_action(report.action_name)
    local_action = engine.allows_local_action(report.action_name)
    if android_action and device.get("platform") != "android":
        raise HTTPException(status_code=403, detail="Android activity events are accepted only from a paired Android device.")
    if not android_action and not local_action:
        raise HTTPException(status_code=422, detail="This action is not reportable.")
    if android_action and report.action_name == "android.notification.received" and (report.result or report.error):
        raise HTTPException(status_code=422, detail="Notification contents are not accepted.")
    if report.task_id:
        try:
            task = runtime.get_task(report.task_id)
        except AgentRuntimeError as exc:
            if str(exc) != "Task not found.":
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            task = None
        if task is not None and task.get("owner_user_id") != account_id:
            raise HTTPException(status_code=404, detail="Task not found for this account.")
    quiet = report.action_name in {
        "device.keyboard.type_text", "device.keyboard.shortcut", "voice.listen", "voice.speak",
        "android.notification.received", "android.speech.completed", "android.voice.completed",
    } or android_action
    event = engine.publish(
        account_id=account_id,
        task_id=report.task_id,
        step_id=report.step_id,
        agent_id=str(device.get("device_id") or ""),
        action_name=report.action_name,
        application="Android" if android_action or device.get("platform") == "android" else (report.application or "Windows"),
        description=report.description,
        status=report.status,
        source="android" if android_action else ("voice" if report.action_name.startswith("voice.") else "desktop"),
        result=None if quiet else report.result,
        error=None if report.action_name == "android.notification.received" else report.error,
        cancellable=False,
    )
    if event is None:
        raise HTTPException(status_code=429, detail="Action events are temporarily limited for this account.")
    return {"success": True, "event": event.public_dict()}


@router.get("/action-events/stream")
async def stream_action_events(request: Request, authorization: str | None = Header(default=None)):
    device = _authorize_device(authorization)
    account_id = _account(device)
    engine = get_engine()
    subscriber = engine.subscribe(account_id)
    history = engine.history(account_id, limit=30)

    async def events():
        try:
            for event in history:
                if await request.is_disconnected():
                    return
                yield _format_sse(event)
            while True:
                if await request.is_disconnected():
                    return
                try:
                    event = await asyncio.to_thread(subscriber.get, True, 15)
                except queue.Empty:
                    yield ": keepalive\n\n"
                    continue
                yield _format_sse(event)
        finally:
            engine.unsubscribe(account_id, subscriber)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
