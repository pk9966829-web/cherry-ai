"""Presentation for a queued task. Approve and reject stay on the origin-approval routes."""
from __future__ import annotations

from typing import Any

from approval_digest import approval_digest


def _next_decision(task: dict[str, Any]) -> dict[str, Any] | None:
    steps = task.get("steps") if isinstance(task.get("steps"), list) else []
    task_id = task.get("task_id")
    if not isinstance(task_id, str) or not task_id:
        return None
    for index, step in enumerate(steps):
        if not isinstance(step, dict) or step.get("state") != "awaiting_approval":
            continue
        if any(not isinstance(previous, dict) or previous.get("state") != "completed" for previous in steps[:index]):
            continue
        step_id = step.get("step_id")
        capability = step.get("capability")
        if not isinstance(step_id, str) or not step_id or not isinstance(capability, str):
            return None
        title = step.get("title") or capability
        return {
            "step_id": step_id,
            "capability": capability,
            "title": title.strip()[:180] if isinstance(title, str) else capability,
            "confirmation_digest": approval_digest(task_id, step),
            "target": _target_marker(step),
        }
    return None


def _target_marker(step: dict[str, Any]) -> dict[str, Any] | None:
    try:
        import sys
        from pathlib import Path
        root = str(Path(__file__).resolve().parents[1])
        if root not in sys.path:
            sys.path.insert(0, root)
        from desktop.target_marker import target_marker
        return target_marker(step)
    except Exception:
        return None


def approval_card(task: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(task, dict):
        return None
    steps_in = task.get("steps") if isinstance(task.get("steps"), list) else []
    steps: list[str] = []
    for step in steps_in[:8]:
        if not isinstance(step, dict):
            continue
        title = step.get("title") or step.get("capability")
        if isinstance(title, str) and title.strip():
            steps.append(title.strip()[:180])
    goal = task.get("goal")
    decision = _next_decision(task)
    if not steps and not (isinstance(goal, str) and goal.strip()) and decision is None:
        return None
    task_id = task.get("task_id") if isinstance(task.get("task_id"), str) else None
    return {
        "kind": "approval",
        "title": "Waiting for your approval",
        "goal": goal.strip()[:300] if isinstance(goal, str) else "CHERRY AI task",
        "task_id": task_id,
        "steps": steps,
        "decision": decision,
        "execution_authorized": False,
        "note": "Approve or reject the next step here. Nothing runs until you approve it.",
    }
