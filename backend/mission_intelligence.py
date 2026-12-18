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

    # Build and validate the complete dependency graph before deriving readiness.
    # Never trust cached/model-supplied dependencies_satisfied flags: the durable
    # step states and successful execution receipts are the source of truth.
    step_by_id: dict[str, Mapping[str, Any]] = {}
    step_position: dict[str, int] = {}
    for index, step in enumerate(steps):
        if not isinstance(step, Mapping):
            raise ValueError("Mission step data is invalid.")
        step_id = step.get("step_id")
        if not isinstance(step_id, str) or not step_id.strip() or len(step_id) > 100:
            raise ValueError("Mission step ID is invalid.")
        if step_id in step_by_id:
            raise ValueError("Mission step IDs must be unique.")
        step_by_id[step_id] = step
        step_position[step_id] = index

    dependencies_by_id: dict[str, list[str]] = {}
    for step_id, step in step_by_id.items():
        dependencies = step.get("depends_on", [])
        if (not isinstance(dependencies, list) or len(dependencies) > 5
                or any(not isinstance(dep, str) or not dep.strip() for dep in dependencies)
                or len(set(dependencies)) != len(dependencies)):
            raise ValueError("Mission step dependencies are invalid.")
        for dependency in dependencies:
            if dependency not in step_by_id or step_position[dependency] >= step_position[step_id]:
                raise ValueError("Mission step dependency graph is inconsistent.")
        dependencies_by_id[step_id] = dependencies

    for step in steps:
        state = step.get("state")
        if state not in step_counts:
            raise ValueError("Mission step has an unsupported state.")
        step_counts[state] += 1
        receipt = step.get("receipt")
        receipt_verified = state == "completed" and isinstance(receipt, Mapping) and receipt.get("execution_success") is True
        if receipt_verified:
            completed_with_receipts += 1
        step_id = str(step.get("step_id"))
        dependencies_satisfied = all(
            step_by_id[dependency].get("state") == "completed"
            and isinstance(step_by_id[dependency].get("receipt"), Mapping)
            and step_by_id[dependency]["receipt"].get("execution_success") is True
            for dependency in dependencies_by_id[step_id]
        )
        if state in {"pending", "ready"} and dependencies_satisfied:
            ready_step_ids.append(step_id)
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
    allowed_task_states = {"scheduled", "planned", "awaiting_approval", "awaiting_verification", "ready", "running", "paused", "completed", "failed", "cancelled"}
    if state not in allowed_task_states:
        raise ValueError("Mission task has an unsupported state.")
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
    elif state not in _TERMINAL_TASKS and ready_step_ids:
        next_action = "execute_dependency_ready_steps"
    elif state not in _TERMINAL_TASKS and step_counts["pending"] + step_counts["ready"]:
        next_action = "resolve_dependency_blockers"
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
    schedule_invalid = False
    if scheduled_at is not None:
        try:
            if not isinstance(scheduled_at, str) or not scheduled_at.strip():
                raise ValueError("Scheduled timestamp must be a non-empty ISO datetime.")
            scheduled = datetime.fromisoformat(scheduled_at.strip().replace("Z", "+00:00"))
            if scheduled.tzinfo is None:
                scheduled = scheduled.replace(tzinfo=timezone.utc)
            schedule_is_future = scheduled > datetime.now(timezone.utc)
        except (TypeError, ValueError):
            schedule_invalid = True
            blockers.append({"type": "invalid_schedule", "step_id": "", "title": "Stored schedule requires integrity review."})
    if schedule_invalid:
        next_action = "resolve_schedule_integrity"
    # A terminal "completed" task is trustworthy only when every durable step
    # is completed with a successful execution receipt. A mismatch is an
    # integrity problem, not ordinary terminal completion or a retry signal.
    completion_integrity_error = (
        state == "completed"
        and (
            step_counts["completed"] != total
            or completed_with_receipts != total
        )
    )
    if completion_integrity_error:
        blockers.append({
            "type": "completion_integrity",
            "step_id": "",
            "title": "Task is marked completed but its step ledger lacks successful receipts for every step.",
        })
        next_action = "resolve_completion_integrity"
    # A step can be independently dependency-ready while its parent task is
    # awaiting owner action. Do not publish runnable IDs unless the task itself
    # is in an execution-capable lifecycle state.
    if schedule_invalid or completion_integrity_error or schedule_is_future or state not in {"planned", "ready", "running"}:
        ready_step_ids = []
    recovery = task.get("recovery")
    safe_retry_ids = recovery.get("safe_retry_step_ids", []) if isinstance(recovery, Mapping) else []
    if (not isinstance(safe_retry_ids, list) or len(safe_retry_ids) > 30
            or any(not isinstance(item, str) or not item.strip() or len(item) > 100 for item in safe_retry_ids)
            or len(set(safe_retry_ids)) != len(safe_retry_ids)):
        raise ValueError("Mission safe-retry identifiers are invalid.")
    if any(item not in step_by_id or step_by_id[item].get("state") != "running" for item in safe_retry_ids):
        raise ValueError("Mission safe-retry identifiers must reference currently claimed steps.")
    # Recovery is a capability, not a general task action. Never advertise it
    # for terminal, paused, approval-gated, or not-yet-scheduled missions.
    if schedule_invalid or schedule_is_future or state != "running":
        safe_retry_ids = []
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
        "safe_retry_step_ids": safe_retry_ids[:10],
        "blockers": blockers[:60],
        "next_action": next_action,
        "scheduled_wait": schedule_is_future,
        "schedule_invalid": schedule_invalid,
        "completion_integrity_error": completion_integrity_error,
        "completion_claim_verified": state == "completed" and not completion_integrity_error,
        "execution_authority": "none",
        "read_only": True,
    }
