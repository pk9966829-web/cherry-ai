"""Deterministic parent decision synthesis for unified mission state.

This is advisory only: it does not approve, dispatch, retry, or execute work.
"""
from __future__ import annotations

from typing import Any, Mapping


def build_parent_mission_decision(
    *, mission: Mapping[str, Any], specialist_next_steps: Mapping[str, Any] | None = None,
    specialist_review: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if not isinstance(mission, Mapping):
        raise ValueError("Mission decision requires a mission snapshot.")
    if specialist_next_steps is not None and not isinstance(specialist_next_steps, Mapping):
        raise ValueError("Specialist next steps must be an object.")
    if specialist_review is not None and not isinstance(specialist_review, Mapping):
        raise ValueError("Specialist review must be an object.")

    state = mission.get("task_state")
    next_action = mission.get("next_action")
    blockers = mission.get("blockers", [])
    progress = mission.get("progress", {})
    specialists = mission.get("specialists", {})
    ready_ids = mission.get("ready_step_ids", [])
    if not isinstance(blockers, list) or not isinstance(progress, Mapping):
        raise ValueError("Mission snapshot structure is invalid.")
    if not isinstance(specialists, Mapping) or not isinstance(ready_ids, list):
        raise ValueError("Mission readiness data is invalid.")
    if len(ready_ids) > 30 or any(not isinstance(item, str) or not item.strip() or len(item) > 100 for item in ready_ids):
        raise ValueError("Mission ready-step identifiers are invalid.")
    if any(not isinstance(item, Mapping) for item in blockers):
        raise ValueError("Mission blockers are invalid.")

    status, action, reason, step_ids = "owner_decision_required", "review_mission", "Review the mission state before continuing.", []
    if mission.get("schedule_invalid") is True or next_action == "resolve_schedule_integrity" or any(item.get("type") == "invalid_schedule" for item in blockers if isinstance(item, Mapping)):
        status, action, reason = "integrity_review", "review_schedule_integrity", "Stored scheduling data is invalid; do not continue automatically."
    elif mission.get("completion_integrity_error") is True or next_action == "resolve_completion_integrity" or any(item.get("type") == "completion_integrity" for item in blockers if isinstance(item, Mapping)):
        status, action, reason = "integrity_review", "review_completion_integrity", "The completed task conflicts with its durable step receipts; do not report success or replay work."
    elif state == "paused":
        status, action, reason = "paused", "confirm_resume", "The mission is paused and needs owner confirmation."
    elif state == "scheduled" or next_action == "wait_until_scheduled" or mission.get("scheduled_wait") is True:
        status, action, reason = "scheduled", "wait_until_scheduled", "The scheduled start time has not arrived."
    elif next_action == "wait_for_execution_receipt":
        status, action, reason = "execution_in_progress", "wait_for_execution_receipt", "A step is running; wait for its durable execution receipt."
    elif next_action == "owner_approval_required":
        status, action, reason = "approval_required", "request_owner_approval", "A consequential step is waiting for explicit owner approval."
    elif next_action == "verify_step_outcomes":
        status, action, reason = "verification_required", "verify_step_outcomes", "A completed action still needs outcome verification."
    elif next_action == "parent_recovery_decision":
        status, action, reason = "recovery_review", "review_unknown_or_failed_outcomes", "A failed or interrupted step needs review; replay is not authorized."
    elif state in {"completed", "failed", "cancelled"}:
        if state == "completed" and mission.get("completion_claim_verified") is True:
            status, action, reason = "verified_complete", "present_verified_completion", "Every mission step has a successful durable execution receipt."
        else:
            status, action, reason = "terminal_review", "review_terminal_outcome", "The mission is terminal; inspect its outcome without replaying work."
    elif specialists.get("assigned", 0) or specialists.get("claimed", 0):
        status, action, reason = "waiting_for_specialists", "wait_for_specialist_results", "Existing specialist work is active; wait before creating follow-up work."
    elif specialist_next_steps and specialist_next_steps.get("status") == "parent_decision_required":
        status, action, reason = "specialist_failure_review", "review_specialist_failures", "Specialist work failed or was blocked and needs a parent decision."
    elif specialist_next_steps and specialist_next_steps.get("status") == "follow_up_recommended":
        status, action, reason = "specialist_follow_up_review", "review_follow_up_recommendations", "Conflicting specialist deliverables need owner review before any reassignment."
    elif specialist_next_steps and specialist_next_steps.get("status") == "ready_for_parent_review":
        status, action, reason = "specialist_parent_review", "reconcile_specialist_findings", "Specialist outputs are ready for parent reconciliation."
    elif ready_ids:
        status, action, reason = "steps_ready", "review_ready_steps", "Dependency-ready steps are available; an authorized executor and any required approvals remain necessary."
        step_ids = [item for item in ready_ids[:10] if isinstance(item, str)]
    elif next_action == "resolve_dependency_blockers":
        status, action, reason = "dependency_blocked", "resolve_dependency_blockers", "No step is dependency-ready; resolve the dependency chain."
    elif next_action == "review_verified_completion":
        status, action, reason = "verified_complete", "present_verified_completion", "The completed mission has verified execution receipts."
    elif next_action == "review_terminal_outcome":
        status, action, reason = "terminal_review", "review_terminal_outcome", "Review the terminal mission outcome."

    return {
        "status": status,
        "recommended_action": action,
        "reason": reason,
        "ready_step_ids": step_ids,
        "completion_verified": mission.get("completion_claim_verified") is True,
        "automatic_execution": False,
        "automatic_approval": False,
        "automatic_retry": False,
        "automatic_dispatch": False,
        "execution_authority": "none",
        "owner_decision_required": status not in {
            "scheduled", "execution_in_progress", "waiting_for_specialists",
            "verified_complete",
        },
    }
