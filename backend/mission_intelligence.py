"""Unified, deterministic mission progress and next-action intelligence.

This is a read-only projection over the durable AgentRuntime ledger and specialist
queue. It never advances tasks, approves work, dispatches providers, or executes
actions; receipts and the runtime remain authoritative.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping

_TERMINAL_TASKS = {"completed", "failed", "cancelled"}
_TERMINAL_STEPS = {"completed", "failed", "skipped"}


def build_mission_snapshot(
    *, task: Mapping[str, Any], work_orders: list[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    if not isinstance(task, Mapping):
        raise ValueError("Mission task must be an object.")
    steps = task.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ValueError("Mission task must contain its durable step list.")
    orders = work_orders or []
    if not isinstance(orders, list) or any(not isinstance(item, Mapping) for item in orders):
        raise ValueError("Mission work orders must be a list of objects.")

    step_counts = {key: 0 for key in (
        "pending", "ready", "running", "awaiting_approval",
        "awaiting_verification", "completed", "failed", "skipped",
    )}
    blockers: list[dict[str, str]] = []
    completed_with_receipts = 0
    ready_step_ids: list[str] = []
    for step in steps:
        if not isinstance(step, Mapping):
            raise ValueError("Mission step data is invalid.")
        state = step.get("state")
        if state not in step_counts:
            raise ValueError("Mission step has an unsupported state.")
        step_counts[state] += 1
        receipt = step.get("receipt")
        receipt_verified = state == "completed" and isinstance(receipt, Mapping) and receipt.get("execution_success") is True
        if receipt_verified:
            completed_with_receipts += 1
        dependencies_satisfied = step.get("dependencies_satisfied") is True or (not step.get("depends_on") and not step.get("blocked_by"))
        if state in {"pending", "ready"} and dependencies_satisfied:
            ready_step_ids.append(str(step.get("step_id", "")))
        if state == "awaiting_approval":
            blockers.append({"type": "approval", "step_id": str(step.get("step_id", "")), "title": str(step.get("title", ""))[:200]})
        elif state == "awaiting_verification":
            blockers.append({"type": "verification", "step_id": str(step.get("step_id", "")), "title": str(step.get("title", ""))[:200]})
        elif state == "failed":
            blockers.append({"type": "failed_step", "step_id": str(step.get("step_id", "")), "title": str(step.get("title", ""))[:200]})
        for dependency in step.get("blocked_by", []) if isinstance(step.get("blocked_by"), list) else []:
            blockers.append({"type": "dependency", "step_id": str(step.get("step_id", "")), "title": f"Waiting for {str(dependency)[:100]}"})

    order_counts = {key: 0 for key in ("assigned", "claimed", "completed", "blocked", "failed")}
    for order in orders:
        state = order.get("status")
        if state in order_counts:
            order_counts[state] += 1

    state = task.get("state")
    if state == "paused":
        next_action = "owner_checkpoint_confirmation"
    elif state == "scheduled":
        next_action = "wait_until_scheduled"
    elif state not in _TERMINAL_TASKS and step_counts["awaiting_approval"]:
        next_action = "owner_approval_required"
    elif state not in _TERMINAL_TASKS and step_counts["awaiting_verification"]:
        next_action = "verify_step_outcomes"
    elif state not in _TERMINAL_TASKS and step_counts["running"]:
        next_action = "wait_for_execution_receipt"
    elif state not in _TERMINAL_TASKS and step_counts["failed"]:
        next_action = "parent_recovery_decision"
    elif state not in _TERMINAL_TASKS and step_counts["pending"] + step_counts["ready"]:
        next_action = "execute_dependency_ready_steps"
    elif state not in _TERMINAL_TASKS and (order_counts["assigned"] or order_counts["claimed"]):
        next_action = "wait_for_specialist_results"
    elif state == "completed" and completed_with_receipts == len(steps):
        next_action = "review_verified_completion"
    elif state in _TERMINAL_TASKS:
        next_action = "review_terminal_outcome"
    else:
        next_action = "parent_review_required"

    total = len(steps)
    scheduled_at = task.get("scheduled_at")
    schedule_is_future = False
    if isinstance(scheduled_at, str) and scheduled_at:
        try:
            scheduled = datetime.fromisoformat(scheduled_at.replace("Z", "+00:00"))
            if scheduled.tzinfo is None:
                scheduled = scheduled.replace(tzinfo=timezone.utc)
            schedule_is_future = scheduled > datetime.now(timezone.utc)
        except ValueError:
            blockers.append({"type": "invalid_schedule", "step_id": "", "title": "Stored schedule requires integrity review."})
    if schedule_is_future:
        ready_step_ids = []
    return {
        "task_id": task.get("task_id"),
        "goal": str(task.get("goal", ""))[:2000],
        "task_state": state,
        "progress": {
            "completed_steps": step_counts["completed"],
            "verified_execution_receipts": completed_with_receipts,
            "verified_percent": round(completed_with_receipts * 100 / total),
            "total_steps": total,
            "percent": round(step_counts["completed"] * 100 / total),
            "steps": step_counts,
        },
        "specialists": order_counts,
        "ready_step_ids": ready_step_ids[:10] if state not in _TERMINAL_TASKS | {"paused", "scheduled"} else [],
        "safe_retry_step_ids": list((task.get("recovery") or {}).get("safe_retry_step_ids", []))[:10] if isinstance(task.get("recovery"), Mapping) else [],
        "blockers": blockers[:60],
        "next_action": next_action,
        "completion_claim_verified": state == "completed" and completed_with_receipts == total,
        "execution_authority": "none",
        "read_only": True,
    }
