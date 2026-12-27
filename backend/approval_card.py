"""Presentation-only approval card for a queued task. This does not approve or run it."""
from __future__ import annotations

from typing import Any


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
    if not steps and not (isinstance(goal, str) and goal.strip()):
        return None
    return {
        "kind": "approval",
        "title": "Waiting for your approval",
        "goal": goal.strip()[:300] if isinstance(goal, str) else "CHERRY AI task",
        "steps": steps,
        "execution_authorized": False,
        "note": "Nothing runs until you approve this on the paired device.",
    }
