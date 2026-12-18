"""Deterministic policy gate and recovery guidance for proposed task plans.

Model output remains a proposal. This module does not authorize or dispatch work.
"""
from __future__ import annotations

from typing import Any, Mapping

from task_decomposition import DecomposedPlan


def assess_plan(plan: DecomposedPlan, capability_policy: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Fail closed on unknown or malformed capability policies.

    A model proposal can never weaken registry risk metadata: high-risk and
    irreversible actions must remain approval-gated, and all policy fields
    used by the gate must have explicit, correctly typed values.
    """
    blocked: list[dict[str, str]] = []
    approval_steps: list[str] = []
    low_risk_steps: list[str] = []
    for step in plan.steps:
        policy = capability_policy.get(step.capability)
        if not isinstance(policy, Mapping):
            blocked.append({"step_id": step.step_id, "reason": "unknown_capability"})
            continue
        platforms = policy.get("platforms")
        if not isinstance(platforms, (list, tuple)) or step.target_platform not in platforms:
            blocked.append({"step_id": step.step_id, "reason": "platform_not_supported"})
            continue
        if policy.get("requires_permission") is not True:
            blocked.append({"step_id": step.step_id, "reason": "permission_policy_missing"})
            continue
        risk = policy.get("risk")
        requires_approval = policy.get("requires_approval")
        reversible = policy.get("reversible")
        if not isinstance(risk, str) or risk not in {"low", "medium", "high"}:
            blocked.append({"step_id": step.step_id, "reason": "invalid_risk_policy"})
            continue
        if not isinstance(requires_approval, bool) or not isinstance(reversible, bool):
            blocked.append({"step_id": step.step_id, "reason": "invalid_execution_policy"})
            continue
        if (risk == "high" or not reversible) and not requires_approval:
            blocked.append({"step_id": step.step_id, "reason": "approval_policy_too_permissive"})
            continue
        if requires_approval:
            approval_steps.append(step.step_id)
        else:
            low_risk_steps.append(step.step_id)
    return {
        "decision": "blocked" if blocked else ("approval_required" if approval_steps else "eligible_for_permission_checks"),
        "blocked_steps": blocked,
        "approval_required_steps": approval_steps,
        "low_risk_steps": low_risk_steps,
        "execution_authorized": False,
        "note": "Eligibility assessment only; runtime permissions, live device grants, and user approvals remain mandatory.",
    }


def recovery_guidance(state: str, error_code: str | None, *, action_started: bool = False) -> dict[str, Any]:
    """Provide bounded advice without automatically replaying ambiguous outcomes."""
    normalized = (error_code or "").strip().lower()
    # Terminal task state is authoritative. A stale caller's action_started
    # flag must not turn completed/cancelled work into a new confirmation flow.
    if state in {"completed", "cancelled", "failed", "skipped"}:
        return {"strategy": "surface_failure", "retry": False, "user_confirmation_required": False}
    if action_started or normalized in {"outcome_unknown", "connection_lost_after_dispatch"}:
        return {"strategy": "stop_and_verify", "retry": False, "user_confirmation_required": True}
    if normalized in {"network_timeout", "device_busy", "executor_unavailable", "rate_limited"}:
        return {"strategy": "bounded_backoff", "retry": state not in {"completed", "cancelled", "failed", "skipped"}, "user_confirmation_required": False}
    if state in {"awaiting_approval", "awaiting_verification", "paused"}:
        return {"strategy": "wait_for_user_or_evidence", "retry": False, "user_confirmation_required": True}
    return {"strategy": "surface_failure", "retry": False, "user_confirmation_required": False}
