"""Natural-language planner entry point with Phase 7.1 intent validation."""
from __future__ import annotations
from typing import Any, List, Mapping, Optional
from companion_brain import _provider_candidates, _decode_model_json, _safe_task_plan
from goal_planner_contract import GoalPlanValidationError, validate_goal_plan

class PlannerResult:
    """Result wrapper; a task is present only after downstream safety validation."""
    __slots__ = ("task", "error", "model_response", "intent", "clarification")
    def __init__(self, *, task: Optional[Mapping[str, Any]] = None, error: Optional[str] = None,
                 model_response: Optional[Mapping[str, Any]] = None,
                 intent: Optional[str] = None, clarification: Optional[str] = None):
        self.task, self.error, self.model_response = task, error, model_response
        self.intent, self.clarification = intent, clarification
    def __repr__(self) -> str:
        return (f"PlannerResult(task={self.task!r}, error={self.error!r}, "
                f"intent={self.intent!r}, clarification={self.clarification!r})")

def _system_prompt() -> str:
    return (
        "You are CHERRY AI, a digital assistant for the user's paired devices. "
        "Interpret the request and respond ONLY with JSON containing a top-level object named plan. "
        "The plan must have goal, intent, and steps. intent is exactly actionable, informational, "
        "or clarification_required. Actionable requests require 1 to 10 ordered atomic proposed steps; "
        "each step has step_id, capability, target_platform, title, arguments. Use an empty steps array "
        "for informational or clarification_required requests. For clarification_required include a concise "
        "clarification string. scheduled_at is optional ISO-8601 with timezone and applies only to actionable "
        "plans. Do not guess recipients, destinations, quantities, or other material details; ask clarification. "
        "A plan is a proposal only, never execution approval. Plan fields are limited to goal, intent, steps, "
        "clarification, scheduled_at.\n"
        "Desktop safety contract: app aliases and keyboard shortcuts must be allow-listed; type_text is plain "
        "text up to 500 chars; mouse coordinates bounded 0..32767; scroll delta bounded -1200..1200 in "
        "multiples of 120; screen observation uses empty arguments and bounded accessible labels; file actions "
        "use only desktop/documents/downloads roots, supported relative paths and file types. Never invent "
        "absolute paths, traverse roots, request secrets, or imply approval. JSON only."
    )

def _call_model(user_message: str) -> Optional[Mapping[str, Any]]:
    providers = _provider_candidates()
    if not providers:
        return None
    provider = providers[0]
    from openai import OpenAI
    client = OpenAI(api_key=provider["api_key"], base_url=provider["base_url"])
    response = client.chat.completions.create(
        model=provider["model"],
        messages=[{"role": "system", "content": _system_prompt()},
                  {"role": "user", "content": user_message}],
    )
    try:
        return _decode_model_json(response.choices[0].message.content)
    except Exception:
        return None

def plan_from_nl(request: str, runtime: Any, devices: List[dict[str, Any]],
                 origin_device_id: Optional[str] = None, user_id: Optional[str] = None) -> PlannerResult:
    """Interpret a goal, then submit actionable proposals to existing safe runtime checks."""
    if not isinstance(request, str) or not request.strip() or len(request.strip()) > 2000:
        return PlannerResult(error="Request must be non-empty and at most 2000 characters.")
    model_output = _call_model(request.strip())
    if not isinstance(model_output, Mapping):
        return PlannerResult(error="LLM failed to produce a valid JSON object.")
    raw_plan = model_output.get("plan")
    if not isinstance(raw_plan, Mapping):
        return PlannerResult(error="Model did not return a plan object.", model_response=model_output)
    try:
        normalized = validate_goal_plan(raw_plan)
    except GoalPlanValidationError as exc:
        return PlannerResult(error=f"Plan intent validation failed: {exc}", model_response=model_output)
    if normalized.intent == "informational":
        return PlannerResult(error="This is an informational request; no task was queued.",
                             model_response=model_output, intent=normalized.intent)
    if normalized.intent == "clarification_required":
        return PlannerResult(error=normalized.clarification, model_response=model_output,
                             intent=normalized.intent, clarification=normalized.clarification)
    safe_plan = {
        "goal": normalized.goal,
        "steps": [{"step_id": s.step_id, "capability": s.capability,
                   "target_platform": s.target_platform, "title": s.title,
                   "arguments": dict(s.arguments)} for s in normalized.steps],
        "scheduled_at": normalized.scheduled_at,
    }
    task = _safe_task_plan(safe_plan, request.strip(), runtime, paired_devices=devices,
                           origin_device_id=origin_device_id, user_id=user_id)
    if not task:
        return PlannerResult(error="Plan rejected by runtime capability, executor, device, or argument validation.",
                             model_response=model_output, intent=normalized.intent)
    return PlannerResult(task=task, model_response=model_output, intent=normalized.intent)
