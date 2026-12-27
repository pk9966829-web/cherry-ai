"""Drop advertised desktop tasks whose remaining steps fail the plan guard.

The executor still runs one claimed step at a time. This filter refuses to
surface a task when the unfinished desktop batch is not safe, so a caller that
skipped the planner cannot get that batch claimed.
"""
from __future__ import annotations

from typing import Any


def task_is_claimable(task: dict[str, Any], allowed_capabilities: Any = None) -> bool:
    plan = task.get("desktop_plan")
    if not isinstance(plan, list) or not plan:
        return True
    from desktop.plan_guard import validate_desktop_plan
    return validate_desktop_plan(plan, allowed_capabilities=allowed_capabilities).ok


def install_executor_plan_gate(executor_module: Any) -> bool:
    cls = getattr(executor_module, "DesktopExecutor", None)
    if cls is None or getattr(cls, "_cherry_plan_gate_installed", False):
        return False
    original = cls.__dict__.get("list_available_tasks")
    if original is None:
        return False
    original_fn = getattr(original, "__func__", original)
    allowed = getattr(executor_module, "SUPPORTED_CAPABILITIES", None)

    def wrapped(self):
        tasks = original_fn(self)
        if not isinstance(tasks, list):
            return tasks
        return [task for task in tasks if isinstance(task, dict) and task_is_claimable(task, allowed)]

    cls.list_available_tasks = wrapped
    cls._cherry_plan_gate_installed = True
    return True
