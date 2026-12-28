"""Structured lifecycle events for the desktop Dynamic Island.

The island is a view. These records are the only success, failure, and
cancellation facts it is allowed to render.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


LIFECYCLE_STATUSES = {
    "CREATED",
    "STARTED",
    "IN_PROGRESS",
    "WAITING",
    "APPROVAL_REQUIRED",
    "APPROVED",
    "REJECTED",
    "PAUSE_REQUESTED",
    "PAUSED",
    "RESUME_REQUESTED",
    "CANCELLATION_REQUESTED",
    "COMPLETED",
    "FAILED",
    "CANCELLED",
}

VISUAL_STATES = {
    "IDLE",
    "LISTENING",
    "SPEAKING",
    "THINKING",
    "PLANNING",
    "WORKING",
    "OBSERVING",
    "MULTI_AGENT",
    "WAITING",
    "APPROVAL_REQUIRED",
    "PAUSED",
    "SUCCESS",
    "ERROR",
    "CANCELLED",
    "NOTIFICATION",
}

# Client-reported actions. Ledger capabilities are published by the runtime,
# not accepted from the desktop window.
LOCAL_ACTIONS = {
    "device.app.launch",
    "device.browser.open",
    "device.browser.search",
    "device.files.open",
    "device.audio.volume",
    "device.alarm.set",
    "device.timer.set",
    "device.pc.lock",
    "device.pc.shutdown",
    "device.pc.restart",
    "device.keyboard.shortcut",
    "device.keyboard.type_text",
    "device.mouse.action",
    "voice.listen",
    "voice.speak",
    "voice.think",
    "desktop.observation.session",
}

LOCAL_STATUSES = {"STARTED", "IN_PROGRESS", "COMPLETED", "FAILED", "CANCELLED"}

ANDROID_ACTIONS = {
    "android.device.connected",
    "android.device.disconnected",
    "android.voice.started",
    "android.voice.completed",
    "android.speech.completed",
    "android.speech.cancelled",
    "android.tts.started",
    "android.tts.completed",
    "android.operation.started",
    "android.operation.completed",
    "android.operation.failed",
    "android.notification.received",
}

TERMINAL_STATUSES = {"COMPLETED", "FAILED", "CANCELLED", "REJECTED"}


@dataclass(frozen=True)
class ActionEvent:
    event_id: str
    sequence: int
    task_id: str | None
    parent_task_id: str | None
    step_id: str | None
    agent_id: str | None
    action_name: str
    application: str | None
    description: str
    status: str
    visual_state: str
    progress: None
    steps_completed: int | None
    steps_total: int | None
    timestamp: str
    duration_ms: int | None
    result: str | None
    error: str | None
    approval_required: bool
    resumable: bool
    cancellable: bool
    source: str

    def public_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["duration"] = payload.pop("duration_ms")
        return payload
