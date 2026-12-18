"""Deterministic parent-task orchestration decisions after specialist review.

This module recommends bounded follow-up work only. It never creates assignments,
dispatches providers, approves proposals, or executes device actions.
"""
from __future__ import annotations

from typing import Any, Mapping

MAX_FOLLOW_UP_RECOMMENDATIONS = 2
_TERMINAL_TASK_STATES = {"completed", "failed", "cancelled"}

_DELIVERABLE_ROLE_RULES = (
    ("researcher", ("research", "source", "evidence", "fact", "data", "reference", "citation")),
    ("software_engineer", ("code", "implementation", "test", "bug", "build", "technical")),
    ("writer", ("write", "writing", "copy", "text", "report", "summary", "document")),
    ("productivity", ("plan", "schedule", "priority", "workflow", "timeline")),
    ("device_operator", ("device", "action", "desktop", "android", "browser", "execution")),
)
_ALTERNATE_ROLE = {
    "researcher": "writer",
    "software_engineer": "researcher",
    "writer": "researcher",
    "productivity": "writer",
    "device_operator": "software_engineer",
}


def _role_for_deliverable(name: str) -> str:
    normalized = name.casefold()
    for role, keywords in _DELIVERABLE_ROLE_RULES:
        if any(keyword in normalized for keyword in keywords):
            return role
    return "researcher"


def build_parent_follow_up_plan(
    *,
    task: Mapping[str, Any],
    work_orders: list[Mapping[str, Any]],
    review: Mapping[str, Any],
) -> dict[str, Any]:
    """Recommend next parent decisions from validated queue metadata and review."""
    if not isinstance(task, Mapping) or not isinstance(work_orders, list) or not isinstance(review, Mapping):
        raise ValueError("Parent follow-up inputs are invalid.")

    task_state = task.get("state")
    used_roles = {
        item.get("specialist") for item in work_orders
        if isinstance(item, Mapping) and isinstance(item.get("specialist"), str)
    }
    pending = int(review.get("counts", {}).get("assigned", 0)) + int(review.get("counts", {}).get("claimed", 0))
    recommendations: list[dict[str, str]] = []
    seen_roles: set[str] = set()

    if task_state in _TERMINAL_TASK_STATES:
        status = "parent_task_terminal"
        reason = "The parent task is terminal; no further specialist work should be assigned."
    elif pending:
        status = "waiting_for_specialists"
        reason = "Existing specialist work is still assigned or claimed; wait for its result before branching."
    elif not work_orders:
        status = "no_specialist_work"
        reason = "No specialist work orders exist; there is no specialist output to review or branch from."
    else:
        conflicts = review.get("deliverable_conflicts", [])
        for conflict in conflicts[:MAX_FOLLOW_UP_RECOMMENDATIONS]:
            if not isinstance(conflict, Mapping) or not isinstance(conflict.get("deliverable"), str):
                continue
            deliverable = conflict["deliverable"]
            role = _role_for_deliverable(deliverable)
            if role in used_roles or role in seen_roles:
                role = next(
                    (candidate for candidate in ("researcher", "software_engineer", "writer", "productivity", "device_operator")
                     if candidate not in used_roles and candidate not in seen_roles),
                    "",
                )
            if not role:
                continue
            seen_roles.add(role)
            recommendations.append({
                "specialist": role,
                "focus": deliverable[:200],
                "reason": "Resolve conflicting specialist outputs with an independent, narrowly scoped review.",
            })

        if recommendations:
            status = "follow_up_recommended"
            reason = "Conflicting deliverables need an independent specialist review before the parent task is finalized."
        elif review.get("review_status") in {"contains_failures", "blocked"}:
            status = "parent_decision_required"
            reason = "One or more specialists failed or were blocked; the parent should revise scope or decide whether to reassign."
        elif review.get("review_status") == "ready_for_parent_review":
            status = "ready_for_parent_review"
            reason = "Specialist work is complete; the parent can reconcile findings and decide the next task step."
        else:
            status = "no_follow_up"
            reason = "There is not enough validated specialist output to recommend more work."

    return {
        "status": status,
        "reason": reason,
        "recommendations": recommendations[:MAX_FOLLOW_UP_RECOMMENDATIONS],
        "automatic_assignment": False,
        "automatic_dispatch": False,
        "execution_authority": "none",
        "parent_decision_required": True,
    }
