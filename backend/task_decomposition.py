"""Phase 7.2 bounded multi-step task decomposition contract.

This module normalizes a planner-proposed sequence into explicit dependency-aware
steps. It does not authorize capabilities, create runtime tasks, or dispatch.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

MAX_DECOMPOSED_STEPS = 10
MAX_DEPENDENCIES_PER_STEP = 5


class DecompositionValidationError(ValueError):
    """Raised when a proposed decomposition is ambiguous or malformed."""


@dataclass(frozen=True)
class DecomposedStep:
    step_id: str
    title: str
    capability: str
    target_platform: str
    arguments: Mapping[str, Any]
    depends_on: tuple[str, ...]
    expected_outcome: str
    checkpoint_after: bool = False
    verification_required: bool = False


@dataclass(frozen=True)
class DecomposedPlan:
    goal: str
    steps: tuple[DecomposedStep, ...]


def _bounded_text(value: Any, field: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise DecompositionValidationError(f"{field} must be a string")
    value = value.strip()
    if not value or len(value) > maximum:
        raise DecompositionValidationError(
            f"{field} must be non-empty and at most {maximum} characters"
        )
    return value


def decompose_goal_plan(payload: Mapping[str, Any]) -> DecomposedPlan:
    """Validate and normalize actionable steps with explicit predecessor links.

    Dependencies must reference known, earlier steps. Requiring earlier
    predecessors yields a stable execution order and prevents cycles by
    construction. All authorization and capability-schema checks remain in
    the runtime execution boundary.
    """
    if not isinstance(payload, Mapping):
        raise DecompositionValidationError("plan must be an object")
    if set(payload) - {"goal", "intent", "steps"}:
        raise DecompositionValidationError("unsupported decomposition fields")
    goal = _bounded_text(payload.get("goal"), "goal", 1200)
    if payload.get("intent") != "actionable":
        raise DecompositionValidationError("only actionable plans can be decomposed")
    raw_steps = payload.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        raise DecompositionValidationError("steps must be a non-empty list")
    if len(raw_steps) > MAX_DECOMPOSED_STEPS:
        raise DecompositionValidationError("step count exceeds the configured limit")

    seen: set[str] = set()
    normalized: list[DecomposedStep] = []
    for index, raw in enumerate(raw_steps):
        expected_fields = {
            "step_id", "title", "capability", "target_platform", "arguments",
            "depends_on", "expected_outcome",
        }
        if not isinstance(raw, Mapping) or set(raw) not in (expected_fields, expected_fields | {"checkpoint_after"}, expected_fields | {"verification_required"}, expected_fields | {"checkpoint_after", "verification_required"}):
            raise DecompositionValidationError(f"steps[{index}] has invalid shape")
        checkpoint_after = raw.get("checkpoint_after", False)
        if not isinstance(checkpoint_after, bool):
            raise DecompositionValidationError(f"steps[{index}].checkpoint_after must be a boolean")
        verification_required = raw.get("verification_required", False)
        if not isinstance(verification_required, bool):
            raise DecompositionValidationError(f"steps[{index}].verification_required must be a boolean")
        step_id = _bounded_text(raw["step_id"], f"steps[{index}].step_id", 64)
        if step_id in seen:
            raise DecompositionValidationError("step IDs must be unique")
        title = _bounded_text(raw["title"], f"steps[{index}].title", 240)
        capability = _bounded_text(raw["capability"], f"steps[{index}].capability", 120)
        platform = _bounded_text(raw["target_platform"], f"steps[{index}].target_platform", 40)
        expected_outcome = _bounded_text(raw["expected_outcome"], f"steps[{index}].expected_outcome", 300)
        arguments = raw["arguments"]
        if not isinstance(arguments, Mapping):
            raise DecompositionValidationError(f"steps[{index}].arguments must be an object")
        dependencies = raw["depends_on"]
        if not isinstance(dependencies, list) or len(dependencies) > MAX_DEPENDENCIES_PER_STEP:
            raise DecompositionValidationError(f"steps[{index}].depends_on must be a bounded list")
        if any(not isinstance(dep, str) or not dep.strip() for dep in dependencies):
            raise DecompositionValidationError(f"steps[{index}].depends_on contains invalid IDs")
        if len(set(dependencies)) != len(dependencies):
            raise DecompositionValidationError(f"steps[{index}].depends_on contains duplicates")
        if step_id in dependencies:
            raise DecompositionValidationError("a step cannot depend on itself")
        unknown_or_forward = [dep for dep in dependencies if dep not in seen]
        if unknown_or_forward:
            raise DecompositionValidationError(
                f"steps[{index}] dependencies must reference earlier steps"
            )
        seen.add(step_id)
        normalized.append(DecomposedStep(
            step_id=step_id,
            title=title,
            capability=capability,
            target_platform=platform,
            arguments=dict(arguments),
            depends_on=tuple(dependencies),
            expected_outcome=expected_outcome,
            checkpoint_after=checkpoint_after,
            verification_required=verification_required,
        ))
    return DecomposedPlan(goal=goal, steps=tuple(normalized))
