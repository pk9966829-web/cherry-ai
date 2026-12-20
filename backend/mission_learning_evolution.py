"""Conservative, explainable evolution policies for learned mission strategies.

Pure policy functions only: this module does not persist data, invoke models,
authorize actions, or execute/replay a learned strategy.
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence

MAX_COMPOSED_STRATEGIES = 8
MAX_COMPOSED_STEPS = 50
MAX_CONTEXT_CAPABILITIES = 100
MAX_EVIDENCE_AGE_DAYS = 180


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 1_000_000 else None


def _time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return None
        return parsed.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return None


def _wilson_lower(successes: int, failures: int, z: float = 1.96) -> float:
    n = successes + failures
    if n <= 0:
        return 0.0
    p = successes / n
    z2 = z * z
    denominator = 1 + z2 / n
    center = p + z2 / (2 * n)
    margin = z * math.sqrt((p * (1 - p) + z2 / (4 * n)) / n)
    return max(0.0, (center - margin) / denominator)


def evaluate_strategy_maturity(
    successes: object,
    failures: object,
    last_verified_success_at: object,
    *,
    now: datetime | None = None,
    min_successes: int = 3,
    min_trials: int = 5,
    minimum_lower_bound: float = 0.35,
    max_age_days: int = 90,
) -> dict[str, Any]:
    """Return conservative eligibility; small samples cannot become 'mature'."""
    s, f = _count(successes), _count(failures)
    if s is None or f is None or s + f == 0:
        return {"status": "invalid_evidence", "eligible": False, "reason_codes": ["invalid_or_empty_counts"]}
    if (not isinstance(min_successes, int) or isinstance(min_successes, bool) or min_successes < 1
            or not isinstance(min_trials, int) or isinstance(min_trials, bool) or min_trials < min_successes
            or not isinstance(max_age_days, int) or isinstance(max_age_days, bool)
            or not 1 <= max_age_days <= MAX_EVIDENCE_AGE_DAYS
            or not isinstance(minimum_lower_bound, (int, float)) or isinstance(minimum_lower_bound, bool)
            or not math.isfinite(minimum_lower_bound) or not 0 <= minimum_lower_bound <= 1):
        return {"status": "invalid_policy", "eligible": False, "reason_codes": ["invalid_policy_bounds"]}
    current = now if now is not None else datetime.now(timezone.utc)
    if not isinstance(current, datetime) or current.tzinfo is None:
        return {"status": "invalid_policy", "eligible": False, "reason_codes": ["invalid_reference_time"]}
    last = _time(last_verified_success_at)
    if last is None or last > current.astimezone(timezone.utc) + timedelta(minutes=5):
        return {"status": "stale", "eligible": False, "reason_codes": ["missing_or_future_success_timestamp"]}
    age_days = max(0.0, (current.astimezone(timezone.utc) - last).total_seconds() / 86400)
    lower = _wilson_lower(s, f)
    posterior_mean = (s + 1) / (s + f + 2)
    reasons: list[str] = []
    if f >= 2 and f > s:
        reasons.append("failures_outnumber_successes")
        status = "suppressed"
    elif age_days > max_age_days:
        reasons.append("verified_success_evidence_expired")
        status = "stale"
    elif s < min_successes or s + f < min_trials:
        reasons.append("insufficient_verified_sample")
        status = "candidate"
    elif lower < minimum_lower_bound:
        reasons.append("conservative_lower_bound_below_threshold")
        status = "candidate"
    else:
        status = "mature"
        reasons.append("sample_and_freshness_thresholds_met")
    return {
        "status": status,
        "eligible": status == "mature",
        "verified_successes": s,
        "verified_failures": f,
        "posterior_mean_estimate": round(posterior_mean, 4),
        "wilson_95_lower_bound": round(lower, 4),
        "evidence_age_days": round(age_days, 2),
        "reason_codes": reasons,
        "calibrated_probability": False,
    }


def adapt_strategy_context(
    strategy: Mapping[str, Any],
    target: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate a proposed context adaptation without changing the step sequence."""
    if not isinstance(strategy, Mapping) or not isinstance(target, Mapping):
        return {"compatible": False, "reason_codes": ["invalid_context"]}
    descriptor = strategy.get("strategy")
    sequence = descriptor.get("sequence") if isinstance(descriptor, Mapping) else None
    fingerprint = descriptor.get("intent_fingerprint") if isinstance(descriptor, Mapping) else None
    if not isinstance(sequence, list) or not sequence or len(sequence) > MAX_COMPOSED_STEPS:
        return {"compatible": False, "reason_codes": ["invalid_strategy_sequence"]}
    if not isinstance(fingerprint, str) or not re.fullmatch(r"[a-f0-9]{64}", fingerprint):
        return {"compatible": False, "reason_codes": ["invalid_intent_fingerprint"]}
    if strategy.get("evidence_status") != "usable" or not isinstance(strategy.get("feedback"), Mapping) or strategy["feedback"].get("decision") != "accepted":
        return {"compatible": False, "reason_codes": ["strategy_not_verified_and_accepted"]}
    platform = target.get("platform")
    capabilities = target.get("capabilities")
    app_family = target.get("app_family")
    if not isinstance(platform, str) or not re.fullmatch(r"[a-z0-9_-]{1,32}", platform):
        return {"compatible": False, "reason_codes": ["invalid_target_platform"]}
    if not isinstance(capabilities, (list, tuple, set)) or isinstance(capabilities, (str, bytes)) or len(capabilities) > MAX_CONTEXT_CAPABILITIES:
        return {"compatible": False, "reason_codes": ["invalid_target_capabilities"]}
    allowed = {x for x in capabilities if isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", x)}
    if not allowed:
        return {"compatible": False, "reason_codes": ["no_supported_capabilities"]}
    required_app = descriptor.get("app_family")
    if required_app is not None and (not isinstance(required_app, str) or required_app != app_family):
        return {"compatible": False, "reason_codes": ["application_context_mismatch"]}
    normalized: list[dict[str, str]] = []
    for step in sequence:
        if not isinstance(step, Mapping):
            return {"compatible": False, "reason_codes": ["malformed_step"]}
        capability, step_platform = step.get("capability"), step.get("platform")
        if not isinstance(capability, str) or step_platform != platform or capability not in allowed:
            return {"compatible": False, "reason_codes": ["platform_or_capability_mismatch"]}
        normalized.append({"capability": capability, "platform": platform})
    return {
        "compatible": True,
        "intent_fingerprint": fingerprint,
        "sequence": normalized,
        "adaptation": "context_validation_only",
        "requires_fresh_plan_and_user_approval": True,
        "automatic_execution": False,
        "reason_codes": ["accepted_strategy_context_compatible"],
    }


def compose_verified_strategies(strategies: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Compose accepted verified sub-strategies into a dependency-safe plan skeleton."""
    if not isinstance(strategies, (list, tuple)) or not 1 <= len(strategies) <= MAX_COMPOSED_STRATEGIES:
        return {"composable": False, "reason_codes": ["invalid_strategy_count"]}
    steps: list[dict[str, Any]] = []
    platforms: set[str] = set()
    used_keys: set[str] = set()
    for index, item in enumerate(strategies):
        if not isinstance(item, Mapping) or item.get("evidence_status") != "usable":
            return {"composable": False, "reason_codes": ["sub_strategy_not_usable"]}
        feedback = item.get("feedback")
        if not isinstance(feedback, Mapping) or feedback.get("decision") != "accepted":
            return {"composable": False, "reason_codes": ["sub_strategy_not_accepted"]}
        key = item.get("strategy_key")
        descriptor = item.get("strategy")
        sequence = descriptor.get("sequence") if isinstance(descriptor, Mapping) else None
        if not isinstance(key, str) or not key or key in used_keys or not isinstance(sequence, list) or not sequence:
            return {"composable": False, "reason_codes": ["duplicate_or_malformed_sub_strategy"]}
        used_keys.add(key)
        for step_index, step in enumerate(sequence):
            if not isinstance(step, Mapping):
                return {"composable": False, "reason_codes": ["malformed_sub_step"]}
            capability, platform = step.get("capability"), step.get("platform")
            if not isinstance(capability, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", capability):
                return {"composable": False, "reason_codes": ["invalid_capability"]}
            if not isinstance(platform, str) or not re.fullmatch(r"[a-z0-9_-]{1,32}", platform):
                return {"composable": False, "reason_codes": ["invalid_platform"]}
            platforms.add(platform)
            step_id = f"s{index + 1}_{step_index + 1}"
            steps.append({"step_id": step_id, "capability": capability, "platform": platform,
                          "depends_on": [steps[-1]["step_id"]] if steps else []})
            if len(steps) > MAX_COMPOSED_STEPS:
                return {"composable": False, "reason_codes": ["composed_step_limit_exceeded"]}
    if len(platforms) != 1:
        return {"composable": False, "reason_codes": ["cross_platform_composition_forbidden"]}
    return {
        "composable": True,
        "steps": steps,
        "sub_strategy_count": len(strategies),
        "platform": next(iter(platforms)),
        "requires_fresh_plan_validation": True,
        "requires_user_approval": True,
        "automatic_execution": False,
        "reason_codes": ["verified_sub_strategies_composed_in_declared_order"],
    }


def detect_negative_transfer(
    baseline: Mapping[str, Any],
    target_context: Mapping[str, Any],
    *,
    minimum_trials: int = 5,
    minimum_drop: float = 0.20,
) -> dict[str, Any]:
    """Flag materially weaker outcomes in a distinct context; never auto-disable globally."""
    if not isinstance(baseline, Mapping) or not isinstance(target_context, Mapping):
        return {"flagged": False, "reason_codes": ["invalid_context_evidence"]}
    bs, bf = _count(baseline.get("successes")), _count(baseline.get("failures"))
    ts, tf = _count(target_context.get("successes")), _count(target_context.get("failures"))
    if (not isinstance(minimum_trials, int) or isinstance(minimum_trials, bool)
            or not 2 <= minimum_trials <= 100_000):
        return {"flagged": False, "reason_codes": ["invalid_sample_threshold"]}
    if None in (bs, bf, ts, tf) or bs + bf < minimum_trials or ts + tf < minimum_trials:
        return {"flagged": False, "reason_codes": ["insufficient_context_samples"]}
    baseline_key = baseline.get("context_key")
    target_key = target_context.get("context_key")
    if not isinstance(baseline_key, str) or not isinstance(target_key, str) or baseline_key == target_key:
        return {"flagged": False, "reason_codes": ["contexts_not_distinct"]}
    if (not isinstance(minimum_drop, (int, float)) or isinstance(minimum_drop, bool)
            or not math.isfinite(minimum_drop) or not 0.05 <= minimum_drop <= 0.8):
        return {"flagged": False, "reason_codes": ["invalid_drop_threshold"]}
    base_rate, target_rate = bs / (bs + bf), ts / (ts + tf)
    drop = base_rate - target_rate
    flagged = drop >= minimum_drop
    return {
        "flagged": flagged,
        "baseline_success_rate": round(base_rate, 4),
        "target_success_rate": round(target_rate, 4),
        "observed_drop": round(drop, 4),
        "reason_codes": ["contextual_performance_regression"] if flagged else ["no_material_regression_detected"],
        "scope": "target_context_only",
        "automatic_global_suppression": False,
        "requires_human_review": flagged,
    }


def explain_strategy_decision(
    maturity: Mapping[str, Any],
    compatibility: Mapping[str, Any],
    feedback: Mapping[str, Any] | None = None,
    transfer: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a compact, privacy-safe explanation from policy reason codes."""
    if not isinstance(maturity, Mapping) or not isinstance(compatibility, Mapping):
        return {"decision": "withhold", "reason_codes": ["invalid_policy_result"]}
    reasons: list[str] = []
    for source in (maturity, compatibility):
        codes = source.get("reason_codes", [])
        if isinstance(codes, list):
            reasons.extend(code for code in codes if isinstance(code, str) and re.fullmatch(r"[a-z0-9_]{1,80}", code))
    decision = feedback.get("decision") if isinstance(feedback, Mapping) else None
    if decision != "accepted":
        reasons.append("explicit_acceptance_missing_or_rejected")
    if isinstance(transfer, Mapping) and transfer.get("flagged") is True:
        transfer_codes = transfer.get("reason_codes", [])
        if isinstance(transfer_codes, list):
            reasons.extend(code for code in transfer_codes if isinstance(code, str))
    allowed = (maturity.get("eligible") is True
               and compatibility.get("compatible") is True
               and decision == "accepted")
    if isinstance(transfer, Mapping) and transfer.get("flagged") is True:
        allowed = False
    return {
        "decision": "recommend_for_fresh_planning" if allowed else "withhold",
        "reason_codes": list(dict.fromkeys(reasons))[:20],
        "requires_fresh_plan_and_user_approval": True,
        "automatic_execution": False,
        "contains_user_prompt_or_receipt_data": False,
    }


def mission_learning_diagnostics(
    strategies: Sequence[Mapping[str, Any]],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Summarize bounded strategy health without exposing goals or stored payloads."""
    if not isinstance(strategies, (list, tuple)):
        return {"valid": False, "reason_codes": ["invalid_strategy_collection"]}
    sample = list(strategies[:100])
    counts = {"mature": 0, "candidate": 0, "suppressed": 0, "stale": 0, "invalid": 0}
    total_successes = total_failures = 0
    aliases = {
        "usable": "mature",
        "insufficient_evidence": "candidate",
        "invalid_descriptor": "invalid",
        "user_rejected": "suppressed",
    }
    for item in sample:
        if not isinstance(item, Mapping):
            counts["invalid"] += 1
            continue
        status = aliases.get(item.get("status"), item.get("status"))
        if status not in counts:
            counts["invalid"] += 1
        else:
            counts[status] += 1
        s, f = _count(item.get("verified_successes")), _count(item.get("verified_failures"))
        if s is not None:
            total_successes += s
        if f is not None:
            total_failures += f
    current = now if now is not None else datetime.now(timezone.utc)
    if not isinstance(current, datetime) or current.tzinfo is None:
        return {"valid": False, "reason_codes": ["invalid_reference_time"]}
    return {
        "valid": True,
        "strategies_examined": len(sample),
        "status_counts": counts,
        "verified_successes": total_successes,
        "verified_failures": total_failures,
        "truncated": len(strategies) > len(sample),
        "generated_at": current.astimezone(timezone.utc).isoformat(),
        "privacy": "aggregate_counts_only",
        "automatic_execution": False,
    }
