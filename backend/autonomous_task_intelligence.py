"""Deterministic policy gate and recovery guidance for proposed task plans.

Model output remains a proposal. This module does not authorize or dispatch work.
"""
from __future__ import annotations

import math
import re
from typing import Any, Mapping, Sequence

from task_decomposition import DecomposedPlan


def assess_plan(plan: DecomposedPlan, capability_policy: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Fail closed on malformed steps and incomplete capability policy."""
    blocked: list[dict[str, str]] = []
    approval_steps: list[str] = []
    low_risk_steps: list[str] = []
    steps = getattr(plan, "steps", None)
    if not isinstance(steps, (list, tuple)):
        steps = ()
        blocked.append({"step_id": "", "reason": "invalid_plan_steps"})
    if len(steps) > 1000:
        blocked.append({"step_id": "", "reason": "plan_step_limit_exceeded"})
        steps = steps[:1000]
    if not isinstance(capability_policy, Mapping):
        capability_policy = {}
        blocked.append({"step_id": "", "reason": "invalid_capability_policy"})
    seen_step_ids: set[str] = set()
    for step in steps:
        raw_id = getattr(step, "step_id", "")
        step_id = raw_id.strip() if isinstance(raw_id, str) else ""
        capability = getattr(step, "capability", None)
        platform = getattr(step, "target_platform", None)
        if not step_id:
            blocked.append({"step_id": "", "reason": "invalid_step_id"})
            continue
        if step_id in seen_step_ids:
            blocked.append({"step_id": step_id, "reason": "duplicate_step_id"})
            continue
        seen_step_ids.add(step_id)
        if not isinstance(capability, str) or not capability.strip():
            blocked.append({"step_id": step_id, "reason": "invalid_capability"})
            continue
        if not isinstance(platform, str) or not platform.strip():
            blocked.append({"step_id": step_id, "reason": "invalid_target_platform"})
            continue
        policy = capability_policy.get(capability)
        if not isinstance(policy, Mapping):
            blocked.append({"step_id": step_id, "reason": "unknown_capability"})
            continue
        platforms = policy.get("platforms")
        if (not isinstance(platforms, (list, tuple)) or not platforms
                or any(not isinstance(item, str) or not item.strip() for item in platforms)
                or platform not in platforms):
            blocked.append({"step_id": step_id, "reason": "platform_not_supported"})
            continue
        if policy.get("requires_permission") is not True:
            blocked.append({"step_id": step_id, "reason": "permission_policy_missing"})
            continue
        requires_approval = policy.get("requires_approval")
        risk = policy.get("risk")
        reversible = policy.get("reversible")
        if not isinstance(requires_approval, bool):
            blocked.append({"step_id": step_id, "reason": "approval_policy_missing"})
            continue
        if not isinstance(risk, str) or risk not in {"low", "medium", "high"}:
            blocked.append({"step_id": step_id, "reason": "invalid_risk_policy"})
            continue
        if not isinstance(reversible, bool):
            blocked.append({"step_id": step_id, "reason": "invalid_execution_policy"})
            continue
        if (risk == "high" or not reversible) and not requires_approval:
            blocked.append({"step_id": step_id, "reason": "approval_policy_too_permissive"})
            continue
        if requires_approval:
            approval_steps.append(step_id)
        else:
            low_risk_steps.append(step_id)
    return {
        "decision": "blocked" if blocked else ("approval_required" if approval_steps else "eligible_for_permission_checks"),
        "blocked_steps": blocked,
        "approval_required_steps": approval_steps,
        "low_risk_steps": low_risk_steps,
        "execution_authorized": False,
        "note": "Eligibility assessment only; runtime permissions, live device grants, and user approvals remain mandatory.",
    }


def recovery_guidance(
    state: str, error_code: str | None, *, action_started: bool = False,
    attempt: int = 1, max_attempts: int = 3,
    base_delay_seconds: float = 1.0, max_delay_seconds: float = 30.0,
) -> dict[str, Any]:
    """Return bounded retry advice; ambiguous post-dispatch outcomes never retry."""
    normalized_state = state.strip().lower() if isinstance(state, str) else ""
    normalized_error = error_code.strip().lower() if isinstance(error_code, str) else ""
    if (not isinstance(state, str) or len(state) > 40
            or normalized_state not in {"completed", "cancelled", "failed", "rejected", "expired",
                                        "awaiting_approval", "awaiting_verification", "paused",
                                        "scheduled", "planned", "ready", "running", "skipped"}
            or (error_code is not None and (not isinstance(error_code, str) or len(error_code) > 100))
            or type(action_started) is not bool):
        return {"strategy": "stop_and_verify", "retry": False,
                "user_confirmation_required": True, "retry_after_seconds": None,
                "reason": "invalid_or_unknown_state"}
    if normalized_state in {"completed", "cancelled", "failed", "rejected", "expired", "skipped"}:
        return {"strategy": "surface_failure", "retry": False,
                "user_confirmation_required": False, "retry_after_seconds": None,
                "reason": "terminal_state"}
    normalized_state = state.strip().lower() if isinstance(state, str) else ""
    normalized_error = error_code.strip().lower() if isinstance(error_code, str) else ""
    if action_started or normalized_error in {"outcome_unknown", "connection_lost_after_dispatch"}:
        return {"strategy": "stop_and_verify", "retry": False,
                "user_confirmation_required": True, "retry_after_seconds": None,
                "reason": "action_outcome_may_be_ambiguous"}
    if normalized_state in {"awaiting_approval", "awaiting_verification", "paused"}:
        return {"strategy": "wait_for_user_or_evidence", "retry": False,
                "user_confirmation_required": True, "retry_after_seconds": None,
                "reason": "workflow_is_waiting"}
    if (
        normalized_state in {"completed", "cancelled", "failed", "rejected", "expired"}
        and normalized_error not in {"network_timeout", "device_busy", "executor_unavailable", "rate_limited"}
    ):
        return {"strategy": "surface_failure", "retry": False,
                "user_confirmation_required": False, "retry_after_seconds": None,
                "reason": "terminal_state"}
    retryable = {"network_timeout", "device_busy", "executor_unavailable", "rate_limited"}
    if normalized_error not in retryable:
        return {"strategy": "surface_failure", "retry": False,
                "user_confirmation_required": False, "retry_after_seconds": None,
                "reason": "error_not_allowlisted_for_retry"}
    try:
        n, limit = int(attempt), int(max_attempts)
        base, ceiling = float(base_delay_seconds), float(max_delay_seconds)
    except (TypeError, ValueError, OverflowError):
        n, limit, base, ceiling = 1, 1, 1.0, 0.0
    if (isinstance(attempt, bool) or not isinstance(attempt, int)
            or isinstance(max_attempts, bool) or not isinstance(max_attempts, int)
            or isinstance(base_delay_seconds, bool)
            or not isinstance(base_delay_seconds, (int, float))
            or isinstance(max_delay_seconds, bool)
            or not isinstance(max_delay_seconds, (int, float))
            or n < 1 or limit < 1 or n >= limit
            or not math.isfinite(base) or not math.isfinite(ceiling)
            or base < 0 or ceiling < 0):
        return {"strategy": "surface_failure", "retry": False,
                "user_confirmation_required": False, "retry_after_seconds": None,
                "reason": "retry_budget_invalid_or_exhausted"}
    delay = min(ceiling, base * (2 ** min(n - 1, 30)))
    return {"strategy": "bounded_backoff", "retry": True,
            "user_confirmation_required": False, "retry_after_seconds": round(delay, 3),
            "attempt": n, "max_attempts": limit, "reason": "allowlisted_transient_error"}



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


def evaluate_plan_quality(plan: DecomposedPlan, user_goal: str) -> dict[str, Any]:
    """Score plan completeness with exact token coverage, never substring matches."""
    stop_words = {
        "about", "after", "again", "also", "and", "are", "because", "been",
        "before", "being", "but", "can", "could", "did", "does", "doing",
        "for", "from", "have", "here", "how", "into", "its", "just", "like",
        "more", "most", "not", "our", "out", "over", "same", "should", "some",
        "such", "than", "that", "the", "their", "them", "then", "there", "these",
        "they", "this", "those", "through", "under", "very", "was", "were",
        "what", "when", "where", "which", "while", "will", "with", "would",
        "you", "your",
    }

    def tokens(value: object) -> set[str]:
        if not isinstance(value, str):
            return set()
        return {
            token for token in re.findall(r"[a-z0-9]+", value.casefold())
            if len(token) >= 3 and token not in stop_words
        }

    steps_value = getattr(plan, "steps", None)
    if not isinstance(steps_value, (list, tuple)):
        steps_value = ()
    step_count_exceeded = len(steps_value) > 1000
    steps_value = steps_value[:1000]
    goal_terms = tokens(user_goal[:12000] if isinstance(user_goal, str) else user_goal)
    plan_terms: set[str] = set()
    for step in steps_value:
        title = getattr(step, "title", "")
        outcome = getattr(step, "expected_outcome", "")
        plan_terms.update(tokens(f"{title if isinstance(title, str) else ''} "
                                 f"{outcome if isinstance(outcome, str) else ''}"))
    matched_terms = sorted(goal_terms.intersection(plan_terms))
    unmatched_terms = sorted(goal_terms.difference(plan_terms))
    coverage = len(matched_terms) / len(goal_terms) if goal_terms else 0.0

    issues: list[dict[str, str]] = []
    if step_count_exceeded:
        issues.append({"code": "step_count_exceeds_evaluation_limit", "message": "Plan exceeds the bounded evaluation limit."})
    if not steps_value:
        issues.append({"code": "empty_plan", "message": "Plan has no actionable steps."})
    if not goal_terms:
        issues.append({"code": "empty_goal_terms", "message": "Goal has no searchable terms for coverage assessment."})
    normalized_titles = [
        step.title.strip().casefold()
        for step in steps_value
        if isinstance(getattr(step, "title", None), str) and step.title.strip()
    ]
    if len(normalized_titles) != len(steps_value):
        issues.append({"code": "invalid_step_title", "message": "Every plan step needs a non-empty text title."})
    if len(set(normalized_titles)) != len(normalized_titles):
        issues.append({"code": "duplicate_steps", "message": "Plan contains duplicate step titles."})
    seen_step_ids: set[str] = set()
    known_step_ids: set[str] = set()
    for index, step in enumerate(steps_value):
        step_id = getattr(step, "step_id", None)
        if not isinstance(step_id, str) or not step_id.strip():
            issues.append({"code": "missing_step_id", "message": "A plan step has no valid ID."})
        elif step_id in seen_step_ids:
            issues.append({"code": "duplicate_step_id", "step_id": step_id,
                           "message": "Plan step IDs must be unique."})
        seen_step_ids.add(step_id) if isinstance(step_id, str) else None

        dependencies = getattr(step, "depends_on", ())
        if not isinstance(dependencies, (list, tuple)):
            issues.append({"code": "invalid_dependencies", "step_id": str(step_id or ""),
                           "message": "Dependencies must be a list of step IDs."})
            dependencies = ()
        valid_dependency_ids = [dep for dep in dependencies if isinstance(dep, str)]
        if len(set(valid_dependency_ids)) != len(valid_dependency_ids):
            issues.append({"code": "duplicate_dependencies", "step_id": str(step_id or ""),
                           "message": "A step contains duplicate dependencies."})
        for dependency in dependencies:
            if not isinstance(dependency, str) or not dependency.strip():
                issues.append({"code": "invalid_dependency_id", "step_id": str(step_id or ""),
                               "message": "A dependency ID is invalid."})
            elif dependency == step_id:
                issues.append({"code": "self_dependency", "step_id": str(step_id),
                               "message": "A step cannot depend on itself."})
            elif dependency not in known_step_ids:
                issues.append({"code": "unknown_or_forward_dependency", "step_id": str(step_id),
                               "dependency_id": dependency,
                               "message": "Dependencies must reference earlier plan steps."})
        if isinstance(step_id, str):
            known_step_ids.add(step_id)

        title = getattr(step, "title", "")
        outcome = getattr(step, "expected_outcome", "")
        capability = getattr(step, "capability", "")
        platform = getattr(step, "target_platform", "")
        if not isinstance(outcome, str) or len(outcome.strip()) < 8:
            issues.append({"code": "weak_outcome", "step_id": str(step_id or ""),
                           "message": "Expected outcome is not sufficiently observable."})
        if not isinstance(capability, str) or not capability.strip() or not isinstance(platform, str) or not platform.strip():
            issues.append({"code": "missing_execution_contract", "step_id": str(step_id or ""),
                           "message": "Step is missing capability or target platform."})

    completeness = 1.0 if steps_value and all(
        isinstance(getattr(step, "title", None), str) and step.title.strip()
        and isinstance(getattr(step, "expected_outcome", None), str)
        and step.expected_outcome.strip()
        for step in steps_value
    ) else 0.0
    score = round(max(0.0, min(100.0, 65.0 * coverage + 35.0 * completeness)), 1)
    return {
        "score": score,
        "goal_term_coverage": round(coverage, 3),
        "matched_goal_terms": matched_terms,
        "unmatched_goal_terms": unmatched_terms,
        "step_count": len(steps_value),
        "issues": issues,
        "recommendation": "review" if issues or score < 60 else "acceptable_for_policy_checks",
        "execution_authorized": False,
    }


def evaluate_execution_evidence(
    step_results: list[Mapping[str, Any]],
    expected_step_ids: Sequence[str] | None = None,
    expected_dependencies: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, Any]:
    """Require one verified receipt for every expected step before claiming success."""
    valid_collection = isinstance(step_results, Sequence) and not isinstance(step_results, (str, bytes))
    raw_records = list(step_results[:2000]) if valid_collection else []
    records = [item for item in raw_records if isinstance(item, Mapping)]
    issues: list[dict[str, str]] = []
    if not valid_collection:
        issues.append({"code": "invalid_step_results"})
    elif len(step_results) > 2000:
        issues.append({"code": "receipt_count_exceeds_limit"})
    if valid_collection and len(records) != len(raw_records):
        issues.append({"code": "invalid_receipt_record"})
    duplicates: set[str] = set()
    unexpected: set[str] = set()
    verified_ids: set[str] = set()
    failed_ids: set[str] = set()

    if expected_step_ids is not None:
        valid_expected_collection = (
            isinstance(expected_step_ids, Sequence)
            and not isinstance(expected_step_ids, (str, bytes))
        )
        raw_expected = list(expected_step_ids[:1000]) if valid_expected_collection else []
        if not valid_expected_collection:
            issues.append({"code": "invalid_expected_step_ids"})
        elif len(expected_step_ids) > 1000:
            issues.append({"code": "expected_step_count_exceeds_limit"})
        expected = [item for item in raw_expected if isinstance(item, str) and item.strip()]
        if len(expected) != len(raw_expected) or len(set(expected)) != len(expected):
            issues.append({"code": "invalid_expected_step_ids"})
        expected_set = set(expected)
        by_id: dict[str, Mapping[str, Any]] = {}
        for item in records:
            step_id = item.get("step_id")
            if not isinstance(step_id, str) or not step_id.strip():
                issues.append({"code": "missing_step_id"})
                continue
            if step_id not in expected_set:
                unexpected.add(step_id)
                continue
            if step_id in by_id:
                duplicates.add(step_id)
                continue
            by_id[step_id] = item
        missing = sorted(expected_set.difference(by_id))
        if missing:
            issues.append({"code": "missing_step_results"})
        if duplicates:
            issues.append({"code": "duplicate_step_results"})
        if unexpected:
            issues.append({"code": "unexpected_step_results"})
        verified_ids = {
            step_id for step_id in expected
            if step_id in by_id and by_id[step_id].get("status") == "completed"
            and by_id[step_id].get("verified") is True
        }
        failed_ids = {
            step_id for step_id in expected
            if step_id in by_id and by_id[step_id].get("status") in {"failed", "rejected"}
        }
        for step_id, item in by_id.items():
            status = item.get("status")
            verified_flag = item.get("verified")
            if not isinstance(status, str) or status not in {
                "completed", "failed", "rejected", "pending", "running",
                "cancelled", "skipped", "awaiting_approval", "awaiting_verification",
            }:
                issues.append({"code": "invalid_step_status"})
            if not isinstance(verified_flag, bool):
                issues.append({"code": "invalid_verification_flag"})
        dependency_graph: dict[str, list[str]] = {}
        dependency_blocked: set[str] = set()
        if expected_dependencies is not None:
            if not isinstance(expected_dependencies, Mapping):
                issues.append({"code": "invalid_dependency_map"})
                dependency_blocked.update(expected_set)
                expected_dependencies = {}
            missing_dependency_owners = expected_set.difference(expected_dependencies)
            if missing_dependency_owners:
                issues.append({"code": "missing_dependency_definitions"})
                dependency_blocked.update(missing_dependency_owners)
            for step_id, dependencies in expected_dependencies.items():
                if step_id not in expected_set:
                    issues.append({"code": "unexpected_dependency_owner"})
                    continue
                if not isinstance(dependencies, Sequence) or isinstance(dependencies, (str, bytes)):
                    issues.append({"code": "invalid_dependency_list"})
                    dependency_blocked.add(step_id)
                    continue
                deps = list(dependencies)
                if (any(not isinstance(dep, str) or dep not in expected_set for dep in deps)
                        or len(set(deps)) != len(deps) or step_id in deps):
                    issues.append({"code": "invalid_dependency_reference"})
                    dependency_blocked.add(step_id)
                    continue
                dependency_graph[step_id] = deps

            # Kahn topological pass avoids recursive DFS depth failures on large plans.
            dependents: dict[str, list[str]] = {node: [] for node in expected_set}
            remaining_dependencies: dict[str, int] = {node: 0 for node in expected_set}
            for node, predecessors in dependency_graph.items():
                remaining_dependencies[node] = len(predecessors)
                for predecessor in predecessors:
                    dependents.setdefault(predecessor, []).append(node)
            ready = [node for node, count in remaining_dependencies.items() if count == 0]
            processed: set[str] = set()
            while ready:
                node = ready.pop()
                if node in processed:
                    continue
                processed.add(node)
                for downstream in dependents.get(node, []):
                    remaining_dependencies[downstream] -= 1
                    if remaining_dependencies[downstream] == 0:
                        ready.append(downstream)
            cycle_nodes = expected_set.difference(processed)
            if cycle_nodes:
                dependency_blocked.update(cycle_nodes)
                issues.append({"code": "dependency_cycle"})
            # Propagate dependency failures iteratively in linear graph time.
            dependents_for_blocked: dict[str, list[str]] = {
                node: [] for node in expected_set
            }
            for node, predecessors in dependency_graph.items():
                for predecessor in predecessors:
                    dependents_for_blocked.setdefault(predecessor, []).append(node)
            blocked_queue = list(dependency_blocked)
            for node, predecessors in dependency_graph.items():
                if node in verified_ids and any(dep not in verified_ids for dep in predecessors):
                    dependency_blocked.add(node)
                    blocked_queue.append(node)
            while blocked_queue:
                blocked_node = blocked_queue.pop()
                for downstream in dependents_for_blocked.get(blocked_node, []):
                    if downstream in verified_ids and downstream not in dependency_blocked:
                        verified_ids.remove(downstream)
                        dependency_blocked.add(downstream)
                        blocked_queue.append(downstream)
            verified_ids.difference_update(dependency_blocked)
            if dependency_blocked:
                issues.append({"code": "dependency_evidence_incomplete"})
        verified = len(verified_ids)
        failed = sum(
            1 for step_id in expected
            if step_id in by_id and by_id[step_id].get("status") in {"failed", "rejected"}
        )
        pending = max(0, len(expected) - verified - failed)
        total = len(expected)
    else:
        seen_ids: set[str] = set()
        valid_statuses = {
            "completed", "failed", "rejected", "pending", "running",
            "cancelled", "skipped", "awaiting_approval", "awaiting_verification",
        }
        for item in records:
            step_id = item.get("step_id")
            if not isinstance(step_id, str) or not step_id.strip():
                issues.append({"code": "missing_step_id"})
            elif step_id in seen_ids:
                duplicates.add(step_id)
            else:
                seen_ids.add(step_id)
            status = item.get("status")
            verified_flag = item.get("verified")
            if not isinstance(status, str) or status not in valid_statuses:
                issues.append({"code": "invalid_step_status"})
            if not isinstance(verified_flag, bool):
                issues.append({"code": "invalid_verification_flag"})
        if duplicates:
            issues.append({"code": "duplicate_step_results"})
        verified_ids = {
            item["step_id"] for item in records
            if isinstance(item.get("step_id"), str)
            and item.get("status") == "completed" and item.get("verified") is True
        }
        failed_ids = {
            item["step_id"] for item in records
            if isinstance(item.get("step_id"), str)
            and item.get("status") in {"failed", "rejected"}
        }
        verified = len(verified_ids)
        failed = len(failed_ids)
        pending = len(records) - verified - failed
        total = len(records)

    attention_codes = {"invalid_expected_step_ids", "expected_step_count_exceeds_limit",
                       "receipt_count_exceeds_limit", "missing_step_id",
                       "invalid_step_results", "invalid_receipt_record",
                       "duplicate_step_results", "unexpected_step_results",
                       "unexpected_dependency_owner", "invalid_dependency_map",
                       "missing_dependency_definitions", "invalid_dependency_list",
                       "invalid_dependency_reference", "dependency_cycle",
                       "invalid_step_status", "invalid_verification_flag"}
    if not total:
        state = "needs_attention" if issues else "no_evidence"
    elif any(issue["code"] in attention_codes for issue in issues) or failed:
        state = "needs_attention"
    elif pending or issues:
        state = "incomplete_or_unverified"
    else:
        state = "verified_complete"
    return {
        "state": state,
        "total_steps": total,
        "verified_steps": verified,
        "failed_steps": failed,
        "pending_or_unverified_steps": pending,
        "completion_ratio": round(verified / total, 3) if total else 0.0,
        "missing_step_ids": sorted(expected_set.difference(by_id)) if expected_step_ids is not None else [],
        "duplicate_step_ids": sorted(duplicates),
        "unexpected_step_ids": sorted(unexpected),
        "verified_step_ids": sorted(verified_ids),
        "failed_step_ids": sorted(failed_ids),
        "unverified_step_ids": sorted(
            (set(expected) if expected_step_ids is not None else
             {item.get("step_id") for item in records if isinstance(item.get("step_id"), str)})
            .difference(verified_ids).difference(failed_ids)
        ),
        "issues": issues,
        "success_claim_allowed": bool(total) and state == "verified_complete",
    }

def evaluate_mission_outcome(plan: DecomposedPlan, user_goal: str,
                             step_results: list[Mapping[str, Any]]) -> dict[str, Any]:
    """Combine bounded plan quality and receipt evidence without granting authority."""
    raw_steps = getattr(plan, "steps", None)
    valid_steps = isinstance(raw_steps, (list, tuple))
    steps = tuple(raw_steps[:1001]) if valid_steps else ()
    raw_goal = getattr(plan, "goal", "")
    safe_plan = DecomposedPlan(
        goal=raw_goal if isinstance(raw_goal, str) else "",
        steps=steps,
    )
    step_ids = [getattr(step, "step_id", None) for step in steps]
    dependencies = {
        getattr(step, "step_id"): getattr(step, "depends_on", ())
        for step in steps
        if isinstance(getattr(step, "step_id", None), str)
        and getattr(step, "step_id", "").strip()
    }
    plan_quality = evaluate_plan_quality(safe_plan, user_goal)
    if not valid_steps:
        plan_quality["issues"].append({
            "code": "invalid_plan_steps",
            "message": "Mission plan has no valid step collection.",
        })
    evidence = evaluate_execution_evidence(
        step_results, expected_step_ids=step_ids,
        expected_dependencies=dependencies,
    )
    structural_issues = {
        "empty_plan", "empty_goal_terms", "invalid_plan_steps",
        "invalid_step_title", "duplicate_steps", "step_count_exceeds_evaluation_limit",
        "missing_step_id", "duplicate_step_id", "invalid_dependencies",
        "invalid_dependency_id", "duplicate_dependencies", "self_dependency",
        "unknown_or_forward_dependency", "missing_execution_contract", "weak_outcome",
    }
    blocking_plan_issues = [
        issue for issue in plan_quality["issues"]
        if issue.get("code") in structural_issues
    ]
    success_allowed = evidence["success_claim_allowed"] and not blocking_plan_issues
    if success_allowed:
        state = "verified_complete"
    elif evidence["state"] == "needs_attention" or blocking_plan_issues:
        state = "needs_attention"
    elif evidence["state"] == "no_evidence":
        state = "no_evidence"
    else:
        state = "incomplete_or_unverified"
    return {
        "state": state,
        "plan_quality": plan_quality,
        "execution_evidence": evidence,
        "blocking_plan_issues": blocking_plan_issues,
        "success_claim_allowed": bool(success_allowed),
        "execution_authorized": False,
    }
