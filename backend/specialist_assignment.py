"""Deterministic, bounded specialist assignment for validated parent tasks.

Role selection uses the user's request and validated task metadata only. Model
suggestions never choose roles, grants, or execution authority.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
from typing import Any, Mapping

from specialist_work_orders import (
    SPECIALIST_ROLES,
    SpecialistWorkOrderStore,
    WorkOrderValidationError,
    create_work_order,
)

MAX_AUTO_SPECIALISTS = 3
AUTO_ORDER_TTL = timedelta(minutes=15)
_TERMINAL = {"completed", "failed", "cancelled", "skipped"}

# Keywords are intentionally explicit and conservative. This is routing, not
# natural-language interpretation or permission granting.
_ROLE_RULES = (
    ("software_engineer", (
        "code", "coding", "repository", "repo", "bug", "debug", "implement",
        "build", "compile", "test", "refactor", "pull request", "github",
    )),
    ("researcher", (
        "research", "find information", "look up", "compare", "comparison",
        "investigate", "analyze", "analysis", "sources", "latest",
    )),
    ("writer", (
        "write", "draft", "rewrite", "proofread", "summarize", "document",
        "proposal", "report", "blog", "description",
    )),
    ("productivity", (
        "plan my", "organize", "organise", "schedule", "prioritize",
        "prioritise", "routine", "checklist", "weekly plan", "daily plan",
    )),
    ("device_operator", (
        "open ", "launch ", "close ", "turn on", "turn off", "volume",
        "brightness", "alarm", "timer", "desktop", "phone", "android",
        "windows", "file explorer",
    )),
)

_ROLE_DELIVERABLES = {
    "software_engineer": ["implementation_review", "test_recommendations"],
    "researcher": ["research_findings", "source_summary"],
    "writer": ["draft_or_written_output"],
    "productivity": ["action_plan", "prioritized_steps"],
    "device_operator": ["device_execution_plan", "verification_checklist"],
}
_ROLE_CAPABILITIES = {
    "software_engineer": set(),
    "researcher": {"browser.search_products"},
    "writer": set(),
    "productivity": {"device.alarm.create", "device.timer.create"},
    "device_operator": {
        "device.volume.set", "device.alarm.create", "device.timer.create",
        "device.app.launch", "device.android.app.launch",
        "device.explorer.open_known_folder", "device.browser.open_url",
    },
}


def select_specialist_roles(request_text: str, *, limit: int = MAX_AUTO_SPECIALISTS) -> list[str]:
    """Return at most three allow-listed roles in stable policy order."""
    if not isinstance(request_text, str) or not request_text.strip():
        return []
    if not isinstance(limit, int) or isinstance(limit, bool) or not 0 <= limit <= MAX_AUTO_SPECIALISTS:
        raise ValueError("Specialist assignment limit must be between 0 and 3.")
    normalized = " ".join(request_text.casefold().split())
    def matches_keyword(keyword: str) -> bool:
        # Match whole words/phrases so e.g. "repo" cannot match "report".
        parts = [re.escape(part) for part in keyword.casefold().split()]
        if not parts:
            return False
        pattern = r"(?<![a-z0-9])" + r"\s+".join(parts) + r"(?![a-z0-9])"
        return re.search(pattern, normalized) is not None

    selected = [
        role for role, keywords in _ROLE_RULES
        if any(matches_keyword(keyword) for keyword in keywords)
    ]
    return [role for role in selected if role in SPECIALIST_ROLES][:limit]


def auto_assign_specialists(
    task: Mapping[str, Any],
    request_text: str,
    store: SpecialistWorkOrderStore,
    *,
    now: datetime | None = None,
    limit: int = MAX_AUTO_SPECIALISTS,
) -> list[dict[str, Any]]:
    """Create idempotent, short-lived, proposal-only work orders for a live task."""
    if not isinstance(task, Mapping):
        return []
    account_id = task.get("owner_user_id")
    task_id = task.get("task_id")
    if (not isinstance(account_id, str) or not account_id.strip()
            or not isinstance(task_id, str) or not task_id.strip()
            or task.get("state") in _TERMINAL):
        return []

    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("Specialist assignment time must include a timezone.")
    current = current.astimezone(timezone.utc)
    expiry = (current + AUTO_ORDER_TTL).isoformat()

    existing = store.list_for_task(task_id, account_id=account_id)
    existing_roles = {
        item.get("specialist") for item in existing
        if item.get("status") in {"assigned", "claimed", "completed", "blocked", "failed"}
    }
    parent_capabilities = {
        step.get("capability") for step in task.get("steps", [])
        if isinstance(step, Mapping) and isinstance(step.get("capability"), str)
    }

    assigned = []
    for role in select_specialist_roles(request_text, limit=limit):
        if role in existing_roles:
            continue
        requested = sorted(_ROLE_CAPABILITIES[role] & parent_capabilities)
        try:
            order = create_work_order(
                task,
                specialist=role,
                requested_capabilities=requested,
                deliverables=_ROLE_DELIVERABLES[role],
                expires_at=expiry,
                max_steps=2,
                max_attempts=1,
                now=current,
            )
            assigned.append(store.assign(order, task=task, now=current))
            existing_roles.add(role)
        except WorkOrderValidationError:
            # Invalid or stale parent metadata must not block parent task creation.
            continue
    return assigned
