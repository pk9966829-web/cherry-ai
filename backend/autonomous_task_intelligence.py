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



def evaluate_plan_quality(
    plan: DecomposedPlan,
    capability_policy: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Score plan clarity and execution readiness without granting authority.

    The result is advisory: it never changes the validated actions, grants
    permissions, suppresses approvals, or dispatches work.
    """
    import json
    import re

    stop_words = {
        "a", "an", "and", "are", "as", "at", "be", "by", "for", "from",
        "in", "into", "is", "it", "of", "on", "or", "please", "the", "then",
        "to", "with", "my", "me", "your", "this", "that",
    }

    def words(value: str) -> set[str]:
        return {
            token for token in re.findall(r"[a-z0-9]{2,}", value.lower())
            if token not in stop_words
        }

    goal_terms = words(plan.goal)
    step_terms: set[str] = set()
    duplicate_actions: list[str] = []
    fingerprints: set[str] = set()
    vague_outcomes: list[str] = []
    checkpoint_gaps: list[str] = []
    generic_outcomes = {
        "done", "success", "successful", "completed", "finished",
        "the action is completed", "task completed", "it is done",
    }

    for step in plan.steps:
        searchable = " ".join((
            step.title,
            step.expected_outcome,
            " ".join(str(value) for value in step.arguments.values()
                     if isinstance(value, (str, int, float, bool))),
        ))
        step_terms.update(words(searchable))
        outcome = step.expected_outcome.strip().lower().rstrip(".!")
        if outcome in generic_outcomes or len(words(outcome)) < 2:
            vague_outcomes.append(step.step_id)

        try:
            fingerprint = json.dumps(
                [step.capability, step.target_platform, dict(step.arguments)],
                sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                allow_nan=False,
            )
        except (TypeError, ValueError):
            fingerprint = ""
        if fingerprint and fingerprint in fingerprints:
            duplicate_actions.append(step.step_id)
        elif fingerprint:
            fingerprints.add(fingerprint)

        policy = (capability_policy or {}).get(step.capability)
        if isinstance(policy, Mapping):
            risky = policy.get("risk") == "high" or policy.get("reversible") is False
            gated = policy.get("requires_approval") is True
            if risky and gated and not (step.checkpoint_after or step.verification_required):
                checkpoint_gaps.append(step.step_id)

    coverage = (
        len(goal_terms & step_terms) / len(goal_terms)
        if goal_terms else 1.0
    )
    score = 100
    issues: list[dict[str, str]] = []
    if coverage < 0.35:
        score -= 20
        issues.append({"code": "low_goal_coverage", "detail": "Plan steps mention few of the goal's key terms."})
    elif coverage < 0.60:
        score -= 10
        issues.append({"code": "partial_goal_coverage", "detail": "Some goal terms are not reflected in the proposed steps."})
    if vague_outcomes:
        score -= min(30, 10 * len(vague_outcomes))
        issues.extend({"code": "vague_expected_outcome", "step_id": step_id}
                      for step_id in vague_outcomes)
    if duplicate_actions:
        score -= min(25, 25 * len(duplicate_actions))
        issues.extend({"code": "duplicate_action", "step_id": step_id}
                      for step_id in duplicate_actions)
    if checkpoint_gaps:
        score -= min(30, 15 * len(checkpoint_gaps))
        issues.extend({"code": "missing_risk_checkpoint", "step_id": step_id}
                      for step_id in checkpoint_gaps)

    score = max(0, min(100, score))
    band = "strong" if score >= 85 else "review" if score >= 65 else "weak"
    return {
        "score": score,
        "band": band,
        "goal_term_coverage": round(coverage, 3),
        "step_count": len(plan.steps),
        "issues": issues,
        "execution_authorized": False,
        "note": "Advisory quality signal only; runtime validation, permissions and approvals remain mandatory.",
    }
