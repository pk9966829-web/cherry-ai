"""Translate existing task and browser records into island events.

Publish failures are ignored by callers. A display event must never change
whether a task was stored, approved, or executed.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from action_event_engine import get_engine
from action_event_models import TERMINAL_STATUSES


_TASK_STATUS = {
    "scheduled": "WAITING",
    "planned": "CREATED",
    "awaiting_approval": "APPROVAL_REQUIRED",
    "awaiting_verification": "WAITING",
    "ready": "APPROVED",
    "running": "IN_PROGRESS",
    "paused": "WAITING",
    "completed": "COMPLETED",
    "failed": "FAILED",
    "cancelled": "CANCELLED",
    "skipped": "CANCELLED",
}

_BROWSER_STATUS = {
    "queued": "CREATED",
    "running": "IN_PROGRESS",
    "waiting_approval": "APPROVAL_REQUIRED",
    "completed": "COMPLETED",
    "failed": "FAILED",
    "cancelled": "CANCELLED",
}


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed


def _duration_ms(step: dict[str, Any] | None) -> int | None:
    if not step:
        return None
    started = _parse_time(step.get("claimed_at"))
    finished = _parse_time(step.get("finished_at"))
    if not started or not finished:
        return None
    elapsed = int((finished - started).total_seconds() * 1000)
    if elapsed < 0 or elapsed > 86_400_000:
        return None
    return elapsed


def publish_task_transition(
    task: dict[str, Any],
    *,
    step_id: str | None = None,
    phase: str | None = None,
) -> None:
    account_id = str(task.get("owner_user_id") or "").strip()
    if not account_id:
        return
    steps = task.get("steps") if isinstance(task.get("steps"), list) else []
    focused = next((step for step in steps if step.get("step_id") == step_id), None)
    if focused is None:
        focused = next((step for step in steps if step.get("state") == "running"), None)
    if focused is None:
        focused = next((step for step in steps if step.get("state") == "awaiting_approval"), None)
    status = phase if phase in _TASK_STATUS.values() or phase in {"REJECTED", "STARTED"} else None
    if status is None:
        status = _TASK_STATUS.get(str(task.get("state") or ""), "IN_PROGRESS")
    running = [step for step in steps if step.get("state") == "running"]
    completed = sum(1 for step in steps if step.get("state") == "completed")
    action_name = str((focused or {}).get("capability") or "task")
    platform = str((focused or {}).get("target_platform") or "")
    application = "Android" if platform == "android" else ("Windows" if platform == "desktop" else None)
    description = str((focused or {}).get("title") or task.get("goal") or "CHERRY AI task")
    agent_id = (focused or {}).get("claimed_by") or task.get("origin_device_id")
    get_engine().publish(
        account_id=account_id,
        task_id=str(task.get("task_id") or "") or None,
        step_id=(focused or {}).get("step_id"),
        agent_id=str(agent_id) if agent_id else None,
        action_name=action_name,
        application=application,
        description=description,
        status=status,
        source="ledger",
        result=None,
        error=task.get("error") if status in {"FAILED", "CANCELLED", "REJECTED"} else None,
        approval_required=bool((focused or {}).get("approval_required")),
        resumable=task.get("state") == "paused",
        cancellable=status not in TERMINAL_STATUSES and bool(task.get("task_id")),
        steps_completed=completed,
        steps_total=len(steps) or None,
        duration_ms=_duration_ms(focused if isinstance(focused, dict) else None),
        concurrent=len(running) > 1,
        timestamp=str(task.get("updated_at") or "") or None,
    )


def publish_browser_task(task: dict[str, Any] | None) -> None:
    if not isinstance(task, dict):
        return
    account_id = str(task.get("owner_id") or "").strip()
    status = _BROWSER_STATUS.get(str(task.get("status") or ""))
    if not account_id or not status:
        return
    steps = task.get("steps") if isinstance(task.get("steps"), list) else []
    latest = steps[-1] if steps else {}
    get_engine().publish(
        account_id=account_id,
        task_id=str(task.get("task_id") or "") or None,
        step_id=latest.get("step_id") if isinstance(latest, dict) else None,
        action_name=str(latest.get("action") or "browser.task") if isinstance(latest, dict) else "browser.task",
        application="Browser",
        description=str(task.get("goal") or "Browser task"),
        status=status,
        source="browser",
        approval_required=status == "APPROVAL_REQUIRED",
        cancellable=status not in TERMINAL_STATUSES,
        steps_completed=sum(1 for step in steps if isinstance(step, dict) and step.get("status") == "completed"),
        steps_total=len(steps) or None,
        timestamp=str(task.get("updated_at") or "") or None,
    )


def publish_observed_action(**kwargs: Any) -> None:
    get_engine().publish(**kwargs)
