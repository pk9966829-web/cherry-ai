"""Bounded multi-step action sequence planner for advanced computer use.

Turns a high-level goal into a short, explicit list of safe steps the executor
can run one-by-one with dual approval. This module does NOT send input.
"""
from __future__ import annotations

from typing import Any

# Capabilities this planner is allowed to emit (must stay inside executor allow-list).
SAFE_STEP_KINDS = {
    "observe_uia",
    "observe_ocr",
    "rank_targets",
    "click_element",
    "type_text",
    "shortcut",
    "verify_text",
    "verify_change",
    "wait_focus",
}

MAX_STEPS = 12


class SequencePlanError(ValueError):
    pass


def _step(
    kind: str,
    summary: str,
    **params: Any,
) -> dict[str, Any]:
    if kind not in SAFE_STEP_KINDS:
        raise SequencePlanError(f"step kind not allowed: {kind}")
    return {
        "kind": kind,
        "summary": summary[:200],
        "params": params,
        "requires_native_approval": kind in {"click_element", "type_text", "shortcut"},
        "application_outcome_verified": False,
    }


def plan_click_by_name(name: str, *, type_after: str | None = None) -> dict[str, Any]:
    """Plan: observe → rank → click named UIA target → optional type → verify."""
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        raise SequencePlanError("name must be 1–120 characters")
    steps = [
        _step("observe_uia", "Inspect actionable controls in the foreground window"),
        _step("rank_targets", f'Rank targets matching "{name.strip()}"', query=name.strip()),
        _step("click_element", f'Click best UIA match for "{name.strip()}"', query=name.strip()),
    ]
    if type_after:
        if not isinstance(type_after, str) or not 1 <= len(type_after) <= 500:
            raise SequencePlanError("type_after must be 1–500 characters")
        steps.append(_step("type_text", "Type approved plain text into the focused field", text=type_after))
        steps.append(_step("verify_text", "Check typed text appears in OCR observation", needle=type_after[:80]))
    return _plan("click_by_name", steps)


def plan_open_and_type(app_alias: str, text: str) -> dict[str, Any]:
    """Plan: launch is outside this planner (executor capability); type + verify only."""
    if not isinstance(text, str) or not 1 <= len(text) <= 500:
        raise SequencePlanError("text must be 1–500 characters")
    steps = [
        _step("wait_focus", f"Wait for foreground after launching {app_alias}", app=app_alias),
        _step("type_text", "Type approved plain text", text=text),
        _step("verify_text", "Check text appears via OCR", needle=text[:80]),
    ]
    return _plan("open_and_type", steps)


def plan_observe_then_act(query: str) -> dict[str, Any]:
    """Plan: OCR + UIA observe → rank → stop for human/agent decision."""
    if not isinstance(query, str) or not query.strip():
        raise SequencePlanError("query required")
    steps = [
        _step("observe_uia", "Inspect UIA controls"),
        _step("observe_ocr", "Capture local OCR of foreground window"),
        _step("rank_targets", f'Rank hybrid targets for "{query.strip()}"', query=query.strip()),
    ]
    return _plan("observe_then_act", steps)


def _plan(name: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
    if len(steps) > MAX_STEPS:
        raise SequencePlanError(f"sequences are limited to {MAX_STEPS} steps")
    return {
        "success": True,
        "plan": name,
        "step_count": len(steps),
        "steps": steps,
        "application_outcome_verified": False,
        "detail": (
            "Sequence plan only. Each input step still requires origin-device approval "
            "and a native Windows consent prompt before execution."
        ),
        "method": "bounded_safe_sequence_planner",
    }


def validate_plan(plan: dict[str, Any]) -> list[str]:
    """Return a list of problems; empty means structurally valid."""
    problems: list[str] = []
    if not isinstance(plan, dict):
        return ["plan must be a dict"]
    steps = plan.get("steps")
    if not isinstance(steps, list) or not steps:
        problems.append("steps must be a non-empty list")
        return problems
    if len(steps) > MAX_STEPS:
        problems.append(f"too many steps (max {MAX_STEPS})")
    for i, step in enumerate(steps):
        if not isinstance(step, dict):
            problems.append(f"step {i} is not an object")
            continue
        kind = step.get("kind")
        if kind not in SAFE_STEP_KINDS:
            problems.append(f"step {i} has unsafe or unknown kind: {kind}")
    return problems
