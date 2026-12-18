"""Deterministic policy gate and recovery guidance for proposed task plans.

Model output remains a proposal. This module does not authorize or dispatch work.
"""
from __future__ import annotations

from typing import Any, Mapping

from task_decomposition import DecomposedPlan


def assess_plan(plan: DecomposedPlan, capability_policy: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Fail closed on unknown capabilities; mark consequential steps approval-gated."""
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
        if policy.get("requires_approval") is True:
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
    if action_started or normalized in {"outcome_unknown", "connection_lost_after_dispatch"}:
        return {"strategy": "stop_and_verify", "retry": False, "user_confirmation_required": True}
    if normalized in {"network_timeout", "device_busy", "executor_unavailable", "rate_limited"}:
        return {"strategy": "bounded_backoff", "retry": state not in {"completed", "cancelled", "failed"}, "user_confirmation_required": False}
    if state in {"awaiting_approval", "awaiting_verification", "paused"}:
        return {"strategy": "wait_for_user_or_evidence", "retry": False, "user_confirmation_required": True}
    return {"strategy": "surface_failure", "retry": False, "user_confirmation_required": False}



def evaluate_plan_quality(plan: DecomposedPlan, user_goal: str) -> dict[str, Any]:
    """Score plan completeness and goal coverage without authorizing execution.

    The score is an explainable heuristic for review/repair prompts, never a
    substitute for schema validation, capability policy, permissions or approval.
    """
    goal_terms = {term for term in str(user_goal or "").casefold().split()
                  if len(term) >= 4 and term.isalnum()}
    step_texts = [
        f"{step.title} {step.expected_outcome}".casefold()
        for step in plan.steps
    ]
    covered = set()
    for text in step_texts:
        covered.update(term for term in goal_terms if term in text)

    issues: list[dict[str, str]] = []
    if not plan.steps:
        issues.append({"code": "empty_plan", "message": "Plan has no actionable steps."})
    if len({step.title.casefold() for step in plan.steps}) != len(plan.steps):
        issues.append({"code": "duplicate_steps", "message": "Plan contains duplicate step titles."})
    for step in plan.steps:
        if len(step.expected_outcome.strip()) < 8:
            issues.append({"code": "weak_outcome", "step_id": step.step_id,
                           "message": "Expected outcome is not sufficiently observable."})
        if not step.capability.strip() or not step.target_platform.strip():
            issues.append({"code": "missing_execution_contract", "step_id": step.step_id,
                           "message": "Step is missing capability or target platform."})
    coverage = len(covered) / max(1, len(goal_terms))
    completeness = 1.0 if plan.steps and all(
        step.title.strip() and step.expected_outcome.strip()
        for step in plan.steps
    ) else 0.0
    score = round(max(0.0, min(100.0, 65.0 * coverage + 35.0 * completeness)), 1)
    return {
        "score": score,
        "goal_term_coverage": round(coverage, 3),
        "step_count": len(plan.steps),
        "issues": issues,
        "recommendation": "review" if issues or score < 60 else "acceptable_for_policy_checks",
        "execution_authorized": False,
    }


def evaluate_execution_evidence(step_results: list[Mapping[str, Any]]) -> dict[str, Any]:
    """Summarize explicit step evidence; never infer success from attempted actions."""
    normalized = [item for item in step_results if isinstance(item, Mapping)]
    verified = sum(1 for item in normalized
                   if item.get("status") == "completed" and item.get("verified") is True)
    failed = sum(1 for item in normalized if item.get("status") in {"failed", "rejected"})
    pending = len(normalized) - verified - failed
    if not normalized:
        state = "no_evidence"
    elif failed:
        state = "needs_attention"
    elif pending:
        state = "incomplete_or_unverified"
    else:
        state = "verified_complete"
    return {
        "state": state,
        "total_steps": len(normalized),
        "verified_steps": verified,
        "failed_steps": failed,
        "pending_or_unverified_steps": pending,
        "completion_ratio": round(verified / len(normalized), 3) if normalized else 0.0,
        "success_claim_allowed": bool(normalized) and state == "verified_complete",
    }
