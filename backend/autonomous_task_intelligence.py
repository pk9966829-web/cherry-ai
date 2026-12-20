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
    """Return fail-closed recovery advice; never authorizes or dispatches a retry."""
    safe_stop = {
        "strategy": "stop_and_verify",
        "retry": False,
        "user_confirmation_required": True,
    }
    terminal_states = {"completed", "cancelled", "failed", "skipped"}
    waiting_states = {"awaiting_approval", "awaiting_verification", "paused"}
    retryable_states = {"scheduled", "planned", "ready", "running"}

    # Malformed caller state must not crash the planner or accidentally become
    # eligible for retry. Unknown states are treated as ambiguous.
    if not isinstance(state, str) or len(state) > 40 or state not in (
        terminal_states | waiting_states | retryable_states
    ):
        return safe_stop
    if error_code is not None and (
        not isinstance(error_code, str) or len(error_code) > 100
    ):
        return safe_stop
    if type(action_started) is not bool:
        return safe_stop

    # A terminal ledger state overrides stale caller-side execution signals.
    if state in terminal_states:
        return {
            "strategy": "surface_failure",
            "retry": False,
            "user_confirmation_required": False,
        }
    normalized = (error_code or "").strip().lower()
    if action_started or normalized in {
        "outcome_unknown", "connection_lost_after_dispatch",
    }:
        return safe_stop
    # Approval, verification and pause gates take precedence over transient
    # transport errors; they must never be bypassed by a retry suggestion.
    if state in waiting_states:
        return {
            "strategy": "wait_for_user_or_evidence",
            "retry": False,
            "user_confirmation_required": True,
        }
    if normalized in {
        "network_timeout", "device_busy", "executor_unavailable", "rate_limited",
    } and state in retryable_states:
        return {
            "strategy": "bounded_backoff",
            "retry": True,
            "user_confirmation_required": False,
        }
    return {
        "strategy": "surface_failure",
        "retry": False,
        "user_confirmation_required": False,
    }




def build_mission_resume_context(task: Mapping[str, Any], *, max_steps: int = 20) -> dict[str, Any]:
    """Build a bounded, evidence-aware continuation brief from a task snapshot.

    Only receipt-backed completed steps are described as done. Arguments, raw
    receipts, audit metadata and free-form errors are deliberately excluded.
    This helper never resumes or dispatches work.
    """
    import re
    if not isinstance(task, Mapping):
        raise ValueError("task snapshot must be a mapping")
    if isinstance(max_steps, bool) or not isinstance(max_steps, int) or not 1 <= max_steps <= 30:
        raise ValueError("max_steps must be an integer from 1 to 30")
    task_id, goal, state, steps = (task.get("task_id"), task.get("goal"), task.get("state"), task.get("steps"))
    if (not isinstance(task_id, str) or not task_id or len(task_id) > 100
            or not isinstance(goal, str) or not goal.strip() or len(goal) > 2000
            or not isinstance(state, str) or not isinstance(steps, list) or len(steps) > 100):
        raise ValueError("task snapshot is malformed or exceeds mission bounds")
    completed, outstanding, blocked = [], [], []
    active_uncertain = False
    for step in steps[:max_steps]:
        if not isinstance(step, Mapping):
            continue
        step_id, title, step_state = step.get("step_id"), step.get("title"), step.get("state")
        if (not isinstance(step_id, str) or not step_id or len(step_id) > 100
                or not isinstance(title, str) or len(title) > 200 or not isinstance(step_state, str)):
            continue
        expected = step.get("expected_outcome")
        expected = expected[:300] if isinstance(expected, str) else ""
        receipt = step.get("receipt")
        verified = (isinstance(receipt, Mapping)
                    and receipt.get("execution_success") is True
                    and receipt.get("outcome_verified") is True)
        if step.get("verification_required") is True:
            verification = receipt.get("verification") if isinstance(receipt, Mapping) else None
            verified = verified and isinstance(verification, Mapping) and verification.get("verified") is True
        if step_state == "completed" and verified:
            item = {"step_id": step_id, "title": title, "expected_outcome": expected}
            receipt_hash = receipt.get("receipt_sha256") if isinstance(receipt, Mapping) else None
            if isinstance(receipt_hash, str) and re.fullmatch(r"[a-f0-9]{64}", receipt_hash):
                item["evidence_sha256"] = receipt_hash
            completed.append(item)
        elif step_state in {"running", "awaiting_verification"}:
            active_uncertain = True
            outstanding.append({"step_id": step_id, "title": title, "state": step_state})
        elif step_state == "completed":
            active_uncertain = True
            outstanding.append({"step_id": step_id, "title": title, "state": "unverified_completion"})
        elif step_state in {"pending", "ready", "awaiting_approval", "failed"}:
            outstanding.append({"step_id": step_id, "title": title, "state": step_state})
        elif step_state == "skipped":
            blocked.append({"step_id": step_id, "reason": "skipped"})
        if len(completed) + len(outstanding) + len(blocked) >= max_steps:
            break
    if state == "failed":
        mode = "terminal_failure_review"
    elif state in {"completed", "cancelled", "skipped"}:
        mode = "terminal_no_resume"
    elif active_uncertain or state == "awaiting_verification":
        mode = "verify_before_continuing"
    elif state == "awaiting_approval" or any(x["state"] == "awaiting_approval" for x in outstanding):
        mode = "wait_for_approval"
    elif state == "paused":
        mode = "resume_after_checkpoint_review"
    elif any(x["state"] == "failed" for x in outstanding):
        mode = "recover_after_failure_review"
    else:
        mode = "continue_from_first_eligible_step"
    return {
        "task_id": task_id, "goal": goal.strip()[:500], "task_state": state, "mode": mode,
        "verified_completed": completed, "outstanding": outstanding, "blocked": blocked,
        "execution_authorized": False, "automatic_resume": False,
        "truncated": len(steps) > max_steps,
        "note": "Continuation context only. Recheck live task state, device grants and approvals before any action; ambiguous outcomes must be independently verified.",
    }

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
