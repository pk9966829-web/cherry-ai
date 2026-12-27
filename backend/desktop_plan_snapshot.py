"""Bounded desktop step list for the executor plan guard.

This is a snapshot of unfinished desktop steps. It does not approve or run them.
"""
from __future__ import annotations

from typing import Any

_DONE = {"completed", "failed", "cancelled", "skipped"}
_MAX_STEPS = 12


def desktop_plan_snapshot(task: dict[str, Any] | None) -> list[dict[str, Any]]:
    steps = task.get("steps") if isinstance(task, dict) else None
    if not isinstance(steps, list):
        return []
    plan: list[dict[str, Any]] = []
    for step in steps:
        if not isinstance(step, dict) or step.get("target_platform") != "desktop":
            continue
        if step.get("state") in _DONE:
            continue
        arguments = step.get("arguments") if isinstance(step.get("arguments"), dict) else {}
        plan.append({
            "step_id": step.get("step_id"),
            "capability": step.get("capability"),
            "arguments": arguments,
        })
        if len(plan) >= _MAX_STEPS:
            break
    return plan
