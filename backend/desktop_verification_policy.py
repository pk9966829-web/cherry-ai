"""Phase C: require verification markers on medium-risk desktop input steps.

Used by the planner path after plan_guard shape checks. Does not execute
actions; it only flags missing verification_required on input capabilities.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from desktop.action_risk import risk_for_step
from desktop.input_verification import planner_should_require_verification

DESKTOP_PLATFORMS = frozenset({"desktop", "windows", "win32", "macos", "linux"})


def _platform(step: Any) -> str:
    if isinstance(step, Mapping):
        return str(step.get("target_platform") or "").strip().casefold()
    return str(getattr(step, "target_platform", "") or "").strip().casefold()


def _capability(step: Any) -> str:
    if isinstance(step, Mapping):
        return str(step.get("capability") or "").strip()
    return str(getattr(step, "capability", "") or "").strip()


def _arguments(step: Any) -> dict[str, Any]:
    if isinstance(step, Mapping):
        args = step.get("arguments")
        return dict(args) if isinstance(args, Mapping) else {}
    args = getattr(step, "arguments", None)
    return dict(args) if isinstance(args, Mapping) else {}


def _verification_required(step: Any) -> bool:
    if isinstance(step, Mapping):
        return bool(step.get("verification_required"))
    return bool(getattr(step, "verification_required", False))


def assess_verification_requirements(steps: Sequence[Any]) -> dict[str, Any]:
    """Return which desktop input steps need verification_required and which lack it."""
    missing: list[dict[str, Any]] = []
    required_indices: list[int] = []
    for index, step in enumerate(steps):
        if _platform(step) not in DESKTOP_PLATFORMS:
            continue
        capability = _capability(step)
        risk = risk_for_step(
            {"capability": capability, "arguments": _arguments(step)}
        )
        if not planner_should_require_verification(capability, int(risk)):
            continue
        required_indices.append(index)
        if not _verification_required(step):
            missing.append(
                {
                    "step_index": index,
                    "capability": capability,
                    "risk": int(risk),
                    "code": "verification_required_missing",
                    "message": (
                        f"Desktop input step '{capability}' is medium+ risk and must set "
                        "verification_required=true (e.g. follow with screen.verify_change)."
                    ),
                }
            )
    return {
        "decision": "blocked" if missing else "ok",
        "required_indices": required_indices,
        "missing": missing,
        "execution_authorized": False,
        "note": (
            "Phase C verification policy only. Runtime still requires live evidence "
            "before marking a step verified."
        ),
    }


def format_verification_block_error(assessment: Mapping[str, Any]) -> str:
    missing = assessment.get("missing") or []
    if not isinstance(missing, list) or not missing:
        return "Desktop verification policy rejected the plan."
    parts = [str(item.get("message") or item.get("code")) for item in missing[:6]]
    return "Desktop verification policy failed: " + "; ".join(parts)
