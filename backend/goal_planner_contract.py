"""Phase 7.1 side-effect-free goal planner contract."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping

MAX_GOAL_LENGTH = 1200
MAX_STEP_COUNT = 10

@dataclass(frozen=True)
class GoalStep:
    step_id: str
    title: str
    capability: str
    target_platform: str
    arguments: Mapping[str, Any]

@dataclass(frozen=True)
class GoalPlan:
    goal: str
    intent: str
    steps: tuple[GoalStep, ...]
    clarification: str | None = None
    scheduled_at: str | None = None

class GoalPlanValidationError(ValueError):
    pass

def _text(value: Any, field: str, limit: int) -> str:
    if not isinstance(value, str):
        raise GoalPlanValidationError(f"{field} must be a string")
    value = value.strip()
    if not value or len(value) > limit:
        raise GoalPlanValidationError(f"{field} must be non-empty and at most {limit} chars")
    return value

def validate_goal_plan(payload: Mapping[str, Any]) -> GoalPlan:
    """Validate model interpretation only; never dispatch or authorize."""
    if not isinstance(payload, Mapping):
        raise GoalPlanValidationError("plan must be an object")
    allowed = {"goal", "intent", "steps", "clarification", "scheduled_at"}
    if set(payload) - allowed:
        raise GoalPlanValidationError("unsupported plan fields")
    goal = _text(payload.get("goal"), "goal", MAX_GOAL_LENGTH)
    intent = payload.get("intent")
    if intent not in {"actionable", "informational", "clarification_required"}:
        raise GoalPlanValidationError("unsupported intent")
    raw_steps = payload.get("steps", [])
    if not isinstance(raw_steps, list) or len(raw_steps) > MAX_STEP_COUNT:
        raise GoalPlanValidationError("steps must be a bounded list")
    steps, seen = [], set()
    expected = {"step_id", "title", "capability", "target_platform", "arguments"}
    for i, item in enumerate(raw_steps):
        if not isinstance(item, Mapping) or set(item) != expected:
            raise GoalPlanValidationError(f"steps[{i}] has invalid shape")
        sid = _text(item["step_id"], f"steps[{i}].step_id", 64)
        if sid in seen:
            raise GoalPlanValidationError("step IDs must be unique")
        seen.add(sid)
        title = _text(item["title"], f"steps[{i}].title", 240)
        capability = _text(item["capability"], f"steps[{i}].capability", 120)
        platform = _text(item["target_platform"], f"steps[{i}].target_platform", 40)
        args = item["arguments"]
        if not isinstance(args, Mapping):
            raise GoalPlanValidationError(f"steps[{i}].arguments must be an object")
        steps.append(GoalStep(sid, title, capability, platform, dict(args)))
    if intent == "actionable" and not steps:
        raise GoalPlanValidationError("actionable intent requires proposed steps")
    if intent != "actionable" and steps:
        raise GoalPlanValidationError("non-actionable intent cannot contain steps")
    clarification = payload.get("clarification")
    if intent == "clarification_required":
        clarification = _text(clarification, "clarification", 500)
    elif clarification is not None:
        raise GoalPlanValidationError("clarification is only allowed for clarification_required")
    scheduled_at = payload.get("scheduled_at")
    if scheduled_at is not None:
        scheduled_at = _text(scheduled_at, "scheduled_at", 64)
        try:
            parsed = datetime.fromisoformat(scheduled_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise GoalPlanValidationError("scheduled_at must be ISO-8601") from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise GoalPlanValidationError("scheduled_at must include a timezone")
        scheduled_at = parsed.isoformat()
    if intent != "actionable" and scheduled_at is not None:
        raise GoalPlanValidationError("only actionable intent may be scheduled")
    return GoalPlan(goal, intent, tuple(steps), clarification, scheduled_at)
