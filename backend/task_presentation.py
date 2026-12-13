"""Stable, privacy-safe task status vocabulary shared by CHERRY AI clients.

This is a presentation contract only: it never changes task execution authority,
approval state, receipts, or persisted task records.
"""
from __future__ import annotations

from typing import Any


_STATUS_LABELS = {
    "pending_approval": "Waiting for your approval",
    "awaiting_verification": "Verifying result",
    "running": "In progress",
    "scheduled": "Scheduled",
    "queued": "Queued",
    "partially_completed": "Partially completed",
    "failed": "Failed",
    "cancelled": "Cancelled",
    "verified_complete": "Completed and verified",
    "completed_unverified": "Completed — verification pending",
    "paused": "Paused",
}


def task_presentation(task: dict[str, Any]) -> dict[str, Any]:
    """Return canonical UI status fields without upgrading uncertain work to success."""
    state = str(task.get("state") or "queued").strip().lower()
    steps = task.get("steps") if isinstance(task.get("steps"), list) else []
    waiting = bool(task.get("waiting_for_approval")) or state == "awaiting_approval" or any(
        isinstance(step, dict) and step.get("state") == "awaiting_approval"
        for step in steps
    )

    if waiting:
        status = "pending_approval"
    elif state == "awaiting_verification" or any(
        isinstance(step, dict) and step.get("state") == "awaiting_verification"
        for step in steps
    ):
        status = "awaiting_verification"
    elif state == "completed":
        # A terminal runtime state alone is not proof that the requested outcome
        # was independently verified. Only an explicit runtime verification flag
        # earns the verified-complete label.
        status = "verified_complete" if task.get("verified") is True else "completed_unverified"
    elif state == "failed":
        completed = sum(
            1 for step in steps
            if isinstance(step, dict) and step.get("state") == "completed"
        )
        status = "partially_completed" if completed else "failed"
    elif state in {"cancelled", "paused", "scheduled", "running", "ready", "planned"}:
        status = "running" if state in {"ready", "planned"} else state
    elif state == "queued":
        status = "queued"
    else:
        status = "queued"

    return {
        "display_status": status,
        "status_label": _STATUS_LABELS[status],
        "terminal": status in {"failed", "cancelled", "verified_complete", "completed_unverified"},
        "verified": status == "verified_complete",
    }
