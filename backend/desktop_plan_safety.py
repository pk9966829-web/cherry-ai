"""Backend gate: validate desktop-targeted steps with the Phase 4 plan guard.

This module sits between the model planner and task creation. It does not
authorize execution, pair devices, or submit receipts. It only rejects plans
that violate the desktop safety contract (unknown capabilities, missing
observation barriers, duplicate clicks, unsafe arguments).

Uses desktop.plan_guard / desktop.action_risk (Opensky-inspired patterns,
original CHERRY AI code, MIT attribution in desktop/OPENSKY_INTEGRATION_NOTES.md).
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

# Desktop package lives at repository root (PYTHONPATH includes repo root in CI).
from desktop.action_risk import RiskLevel, requires_explicit_approval, risk_for_step
from desktop.plan_guard import (
    PlanValidationResult,
    validate_desktop_plan,
)

# Platforms that run through the Windows desktop executor (and future desktop adapters).
DESKTOP_PLATFORMS = frozenset({"desktop", "windows", "win32", "macos", "linux"})

# Capabilities that are exclusively or primarily desktop-local input/observation.
# Used when filtering mixed phone+desktop plans down to the desktop subsequence.
DESKTOP_CAPABILITY_PREFIXES = (
    "device.app.",
    "device.browser.",
    "device.volume.",
    "device.keyboard.",
    "device.mouse.",
    "device.files.",
    "device.ui.",
    "screen.",
)


def _is_desktop_platform(platform: str | None) -> bool:
    if not isinstance(platform, str):
        return False
    return platform.strip().casefold() in DESKTOP_PLATFORMS


def _looks_like_desktop_capability(capability: str | None) -> bool:
    if not isinstance(capability, str) or not capability.strip():
        return False
    name = capability.strip()
    return any(name.startswith(prefix) for prefix in DESKTOP_CAPABILITY_PREFIXES)


def steps_to_guard_format(steps: Sequence[Any]) -> list[dict[str, Any]]:
    """Normalize planner / decomposition steps into plan_guard step dicts.

    Accepts objects with attributes (GoalStep, decomposed steps) or plain dicts.
    """
    out: list[dict[str, Any]] = []
    for step in steps:
        if isinstance(step, Mapping):
            capability = step.get("capability")
            arguments = step.get("arguments")
            platform = step.get("target_platform")
        else:
            capability = getattr(step, "capability", None)
            arguments = getattr(step, "arguments", None)
            platform = getattr(step, "target_platform", None)
        if not _is_desktop_platform(str(platform) if platform is not None else None):
            continue
        if not _looks_like_desktop_capability(str(capability) if capability is not None else None):
            continue
        args = dict(arguments) if isinstance(arguments, Mapping) else {}
        out.append(
            {
                "capability": str(capability).strip(),
                "arguments": args,
                "target_platform": str(platform).strip(),
            }
        )
    return out


def assess_desktop_steps(
    steps: Sequence[Any],
    *,
    allowed_capabilities: Iterable[str] | None = None,
    enforce_observation_barriers: bool = True,
) -> dict[str, Any]:
    """Run plan_guard on the desktop subsequence of a multi-step plan.

    Returns a dict suitable for logging and planner error messages:
    - decision: \"ok\" | \"blocked\" | \"skipped\" (no desktop steps)
    - plan_guard fields when applicable
    - approval_required_indices: indices into the *desktop subsequence*
    - max_risk: int risk level
    """
    desktop_steps = steps_to_guard_format(steps)
    if not desktop_steps:
        return {
            "decision": "skipped",
            "reason": "no_desktop_steps",
            "desktop_step_count": 0,
            "execution_authorized": False,
        }

    result: PlanValidationResult = validate_desktop_plan(
        desktop_steps,
        allowed_capabilities=allowed_capabilities,
        enforce_observation_barriers=enforce_observation_barriers,
    )

    approval_indices = list(result.approval_required_indices)
    for index, step in enumerate(desktop_steps):
        if requires_explicit_approval(risk_for_step(step)) and index not in approval_indices:
            approval_indices.append(index)
    approval_indices = sorted(set(approval_indices))

    if not result.ok:
        return {
            "decision": "blocked",
            "reason": "desktop_plan_guard",
            "desktop_step_count": len(desktop_steps),
            "issues": [
                {
                    "step_index": issue.step_index,
                    "code": issue.code,
                    "message": issue.message,
                    "risk": int(issue.risk),
                }
                for issue in result.issues
            ],
            "error_messages": result.error_messages,
            "max_risk": int(result.max_risk),
            "approval_required_indices": approval_indices,
            "execution_authorized": False,
        }

    return {
        "decision": "ok",
        "reason": "desktop_plan_guard_passed",
        "desktop_step_count": len(desktop_steps),
        "issues": [],
        "error_messages": [],
        "max_risk": int(result.max_risk),
        "approval_required_indices": approval_indices,
        "execution_authorized": False,
        "note": (
            "Desktop plan shape and sequencing are acceptable. "
            "Live device grants, native consent, and signed receipts remain mandatory."
        ),
    }


def format_desktop_block_error(assessment: Mapping[str, Any]) -> str:
    """Human-readable planner error when desktop guard blocks a plan."""
    messages = assessment.get("error_messages")
    if isinstance(messages, list) and messages:
        detail = "; ".join(str(m) for m in messages[:8])
        return f"Desktop plan safety check failed: {detail}"
    return "Desktop plan safety check failed: unsupported or unsafe desktop action sequence."
