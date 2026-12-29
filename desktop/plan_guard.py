"""Batch validation of multi-step desktop plans before the first action runs.

Design goals (aligned with CHERRY AI security principles and patterns used by
mature open-source desktop agents such as Opensky under MIT):

1. Validate the *entire* planned batch before any local input is delivered.
2. Reject unknown capabilities, malformed arguments, and unsafe sequences.
3. Insert mandatory observation / verification barriers after medium+ risk input.
4. Never treat model text as executable authority; this module only classifies
   and gates. Approval and native OS consent remain outside this layer.
5. Prefer fail-closed: ambiguous or oversized plans are refused.

This file is original CHERRY AI code. It adapts safety *ideas* (batch check,
re-observe after change, no silent retries of clicks) without copying Opensky
source.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from desktop.action_risk import (
    RiskLevel,
    requires_explicit_approval,
    requires_fresh_observation_after,
    risk_for_step,
)

# Hard limits keep a compromised or runaway planner from flooding the device.
MAX_STEPS_PER_BATCH = 12
MAX_INPUT_ACTIONS_BEFORE_OBSERVE = 3
MAX_TYPE_TEXT_CHARS = 2000
MAX_COORDINATE = 100_000  # absolute screen pixels, generous upper bound

# Capabilities that deliver real input to the OS (not pure observation).
INPUT_CAPABILITIES = frozenset(
    {
        "device.app.launch",
        "device.browser.open_url",
        "device.volume.set",
        "device.volume.action",
        "device.keyboard.shortcut",
        "device.keyboard.type_text",
        "device.mouse.click",
        "device.mouse.scroll",
        "device.files.create_text",
        "device.ui.click_element",
        "device.ui.click_named_element",
        "device.window.focus",
        "device.clipboard.write",
        "device.dialog.respond",
        "device.dialog.file",
        "device.browser.find",
    }
)

OBSERVATION_CAPABILITIES = frozenset(
    {
        "screen.observe",
        "screen.capture_ocr",
        "screen.inspect_elements",
        "screen.inspect_context",
        "screen.verify_text",
        "screen.verify_control",
        "screen.verify_change",
        "device.app.wait_foreground",
        "device.files.list",
        "device.files.preview",
    }
)

ALLOWED_MOUSE_KINDS = frozenset({"click", "double_click", "right_click", "move"})
ALLOWED_SCROLL_AXES = frozenset({"vertical", "horizontal"})


@dataclass
class PlanIssue:
    """One validation failure or required gate for a planned step."""

    step_index: int
    code: str
    message: str
    risk: RiskLevel = RiskLevel.HIGH


@dataclass
class PlanValidationResult:
    """Outcome of validating an ordered list of desktop steps."""

    ok: bool
    issues: list[PlanIssue] = field(default_factory=list)
    max_risk: RiskLevel = RiskLevel.NONE
    approval_required_indices: list[int] = field(default_factory=list)
    truncated_after: int | None = None  # exclusive end index if plan was cut

    @property
    def error_messages(self) -> list[str]:
        return [f"step {i.step_index}: [{i.code}] {i.message}" for i in self.issues]


class PlanGuardError(ValueError):
    """Raised when a plan must not begin execution."""

    def __init__(self, result: PlanValidationResult) -> None:
        self.result = result
        super().__init__("; ".join(result.error_messages) or "Desktop plan rejected.")


def _as_steps(plan: Sequence[Any] | None) -> list[dict[str, Any]]:
    if plan is None:
        return []
    if not isinstance(plan, (list, tuple)):
        raise PlanGuardError(
            PlanValidationResult(
                ok=False,
                issues=[
                    PlanIssue(
                        step_index=-1,
                        code="plan_type",
                        message="Plan must be a list of step objects.",
                    )
                ],
            )
        )
    steps: list[dict[str, Any]] = []
    for index, item in enumerate(plan):
        if not isinstance(item, dict):
            raise PlanGuardError(
                PlanValidationResult(
                    ok=False,
                    issues=[
                        PlanIssue(
                            step_index=index,
                            code="step_type",
                            message="Each step must be an object.",
                        )
                    ],
                )
            )
        steps.append(item)
    return steps


def _capability(step: dict[str, Any]) -> str:
    return str(step.get("capability") or step.get("action") or "").strip()


def _arguments(step: dict[str, Any]) -> dict[str, Any]:
    raw = step.get("arguments")
    return raw if isinstance(raw, dict) else {}


def _validate_coordinates(args: dict[str, Any], index: int, issues: list[PlanIssue]) -> None:
    for key in ("x", "y"):
        if key not in args:
            continue
        value = args[key]
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            issues.append(
                PlanIssue(
                    step_index=index,
                    code="coord_type",
                    message=f"{key} must be a number.",
                )
            )
            continue
        if not (-MAX_COORDINATE <= float(value) <= MAX_COORDINATE):
            issues.append(
                PlanIssue(
                    step_index=index,
                    code="coord_range",
                    message=f"{key} is outside the allowed screen range.",
                )
            )


def _validate_step_shape(
    step: dict[str, Any],
    index: int,
    allowed_capabilities: frozenset[str] | set[str] | None,
    issues: list[PlanIssue],
) -> RiskLevel:
    capability = _capability(step)
    if not capability:
        issues.append(
            PlanIssue(
                step_index=index,
                code="missing_capability",
                message="Step has no capability.",
            )
        )
        return RiskLevel.HIGH
    if allowed_capabilities is not None and capability not in allowed_capabilities:
        issues.append(
            PlanIssue(
                step_index=index,
                code="unknown_capability",
                message=f"Capability '{capability}' is not supported by this executor.",
            )
        )
        return RiskLevel.HIGH

    args = _arguments(step)
    risk = risk_for_step(step)

    if capability == "device.keyboard.type_text":
        text = args.get("text") or args.get("value") or ""
        if not isinstance(text, str) or not text:
            issues.append(
                PlanIssue(
                    step_index=index,
                    code="type_text_empty",
                    message="type_text requires non-empty text.",
                    risk=risk,
                )
            )
        elif len(text) > MAX_TYPE_TEXT_CHARS:
            issues.append(
                PlanIssue(
                    step_index=index,
                    code="type_text_too_long",
                    message=f"type_text is limited to {MAX_TYPE_TEXT_CHARS} characters per step.",
                    risk=RiskLevel.HIGH,
                )
            )
            risk = RiskLevel.HIGH

    if capability == "device.keyboard.shortcut":
        shortcut = args.get("shortcut") or args.get("keys")
        if not isinstance(shortcut, str) or not shortcut.strip():
            issues.append(
                PlanIssue(
                    step_index=index,
                    code="shortcut_missing",
                    message="keyboard.shortcut requires a shortcut string.",
                    risk=risk,
                )
            )

    if capability in {"device.mouse.click", "device.mouse.scroll"}:
        _validate_coordinates(args, index, issues)
        if capability == "device.mouse.click":
            kind = str(args.get("kind") or "click").strip().lower()
            if kind not in ALLOWED_MOUSE_KINDS:
                issues.append(
                    PlanIssue(
                        step_index=index,
                        code="mouse_kind",
                        message=f"Unsupported mouse kind '{kind}'.",
                        risk=risk,
                    )
                )
        if capability == "device.mouse.scroll":
            anchor = args.get("anchor")
            if anchor is not None and (anchor != "foreground_center" or "x" in args or "y" in args):
                issues.append(
                    PlanIssue(
                        step_index=index,
                        code="scroll_anchor",
                        message="A scroll can use a fresh foreground-window center or explicit coordinates, not both.",
                        risk=risk,
                    )
                )
            axis = str(args.get("axis") or "vertical").strip().lower()
            if axis not in ALLOWED_SCROLL_AXES:
                issues.append(
                    PlanIssue(
                        step_index=index,
                        code="scroll_axis",
                        message=f"Unsupported scroll axis '{axis}'.",
                        risk=risk,
                    )
                )

    if capability in {"device.ui.click_element", "device.ui.click_named_element"}:
        if capability == "device.ui.click_element":
            element_id = args.get("element_id")
            if not isinstance(element_id, str) or len(element_id) != 20:
                issues.append(
                    PlanIssue(
                        step_index=index,
                        code="element_id",
                        message="click_element requires a fresh 20-character element_id.",
                        risk=RiskLevel.HIGH,
                    )
                )
                risk = RiskLevel.HIGH
        else:
            name = args.get("name") or args.get("target_name")
            if not isinstance(name, str) or not (1 <= len(name.strip()) <= 160):
                issues.append(
                    PlanIssue(
                        step_index=index,
                        code="named_element",
                        message="click_named_element requires a 1–160 character label.",
                        risk=RiskLevel.HIGH,
                    )
                )
                risk = RiskLevel.HIGH

    if capability in {
        "device.window.list",
        "device.window.focus",
        "device.clipboard.read",
        "device.clipboard.write",
        "device.dialog.respond",
        "device.dialog.file",
        "device.browser.find",
    }:
        from desktop.live_skills import SkillError, validate_skill

        try:
            validate_skill(capability, args)
        except SkillError as exc:
            issues.append(
                PlanIssue(
                    step_index=index,
                    code="live_skill_arguments",
                    message=str(exc),
                    risk=RiskLevel.HIGH,
                )
            )
            risk = RiskLevel.HIGH

    if capability == "device.browser.open_url":
        url = args.get("url")
        if not isinstance(url, str) or not url.strip().lower().startswith("https://"):
            issues.append(
                PlanIssue(
                    step_index=index,
                    code="url_https",
                    message="browser.open_url requires an https:// URL.",
                    risk=RiskLevel.HIGH,
                )
            )
            risk = RiskLevel.HIGH

    return risk


def validate_desktop_plan(
    plan: Sequence[Any] | None,
    *,
    allowed_capabilities: Iterable[str] | None = None,
    max_steps: int = MAX_STEPS_PER_BATCH,
    enforce_observation_barriers: bool = True,
) -> PlanValidationResult:
    """Validate an ordered desktop plan without executing anything.

    Returns a structured result. Callers that must fail closed should use
    ``assert_plan_executable``.
    """
    steps = _as_steps(plan)
    allowed: frozenset[str] | None
    if allowed_capabilities is None:
        allowed = None
    else:
        allowed = frozenset(str(c) for c in allowed_capabilities)

    issues: list[PlanIssue] = []
    approval_required: list[int] = []
    max_risk = RiskLevel.NONE
    truncated_after: int | None = None

    if len(steps) > max_steps:
        issues.append(
            PlanIssue(
                step_index=max_steps,
                code="plan_too_long",
                message=f"Plan exceeds the maximum of {max_steps} steps per batch.",
            )
        )
        truncated_after = max_steps
        steps = steps[:max_steps]

    input_since_observe = 0

    for index, step in enumerate(steps):
        risk = _validate_step_shape(step, index, allowed, issues)
        max_risk = max(max_risk, risk)
        capability = _capability(step)

        if requires_explicit_approval(risk):
            approval_required.append(index)

        if capability in INPUT_CAPABILITIES:
            input_since_observe += 1
            if (
                enforce_observation_barriers
                and input_since_observe > MAX_INPUT_ACTIONS_BEFORE_OBSERVE
            ):
                issues.append(
                    PlanIssue(
                        step_index=index,
                        code="needs_observation",
                        message=(
                            "Too many input actions without a screen observation or "
                            "verification step. Insert screen.observe / screen.verify_* "
                            "before continuing."
                        ),
                        risk=risk,
                    )
                )
        elif capability in OBSERVATION_CAPABILITIES:
            input_since_observe = 0

        # Never allow automatic "retry same click" pairs in one batch.
        if index > 0 and capability in {
            "device.mouse.click",
            "device.ui.click_element",
            "device.ui.click_named_element",
        }:
            prev = steps[index - 1]
            if _capability(prev) == capability and _arguments(prev) == _arguments(step):
                issues.append(
                    PlanIssue(
                        step_index=index,
                        code="duplicate_input",
                        message=(
                            "Identical consecutive input actions are blocked. "
                            "Observe the screen and decide again; do not retry blindly."
                        ),
                        risk=risk,
                    )
                )

    ok = len(issues) == 0

    return PlanValidationResult(
        ok=ok,
        issues=issues,
        max_risk=max_risk,
        approval_required_indices=approval_required,
        truncated_after=truncated_after,
    )


def assert_plan_executable(
    plan: Sequence[Any] | None,
    *,
    allowed_capabilities: Iterable[str] | None = None,
    max_steps: int = MAX_STEPS_PER_BATCH,
    enforce_observation_barriers: bool = True,
) -> PlanValidationResult:
    """Validate and raise ``PlanGuardError`` when the plan must not run."""
    result = validate_desktop_plan(
        plan,
        allowed_capabilities=allowed_capabilities,
        max_steps=max_steps,
        enforce_observation_barriers=enforce_observation_barriers,
    )
    if not result.ok:
        raise PlanGuardError(result)
    return result


def split_at_observation_barrier(
    plan: Sequence[Any] | None,
    *,
    max_input_before_barrier: int = MAX_INPUT_ACTIONS_BEFORE_OBSERVE,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split a plan so the first segment ends before excess input without observation.

    Useful when the planner returns a long chain: execute only the safe prefix,
    then force a new model turn with a fresh screenshot.
    """
    steps = _as_steps(plan)
    input_count = 0
    cut = len(steps)
    for index, step in enumerate(steps):
        capability = _capability(step)
        if capability in INPUT_CAPABILITIES:
            input_count += 1
            if input_count > max_input_before_barrier:
                cut = index
                break
        elif capability in OBSERVATION_CAPABILITIES:
            input_count = 0
    head = [dict(s) for s in steps[:cut]]
    tail = [dict(s) for s in steps[cut:]]
    return head, tail


def insert_observation_barriers(
    steps: Sequence[Any] | None,
    *,
    max_steps: int = MAX_STEPS_PER_BATCH,
) -> list[dict[str, Any]]:
    """Insert a screen look before extra input, without dropping the original steps.

    Non-linear plans are left unchanged. If the barrier would exceed ``max_steps``,
    the original steps are returned so the caller can still fail closed.
    """
    original = _as_steps(steps)
    if len(original) < 1:
        return original

    def capability(step: dict[str, Any]) -> str:
        return _capability(step)

    def linear(plan: list[dict[str, Any]]) -> bool:
        previous = None
        for step in plan:
            deps = step.get("depends_on") or []
            if not isinstance(deps, list):
                return False
            if previous is None:
                if deps:
                    return False
            elif deps != [previous]:
                return False
            step_id = step.get("step_id")
            if not isinstance(step_id, str) or not step_id:
                return False
            previous = step_id
        return True

    needs = False
    inputs = 0
    for index, step in enumerate(original):
        cap = capability(step)
        previous = capability(original[index - 1]) if index else ""
        if cap == "device.mouse.click" and previous not in OBSERVATION_CAPABILITIES:
            needs = True
        if cap in INPUT_CAPABILITIES:
            inputs += 1
            if inputs > MAX_INPUT_ACTIONS_BEFORE_OBSERVE:
                needs = True
        elif cap in OBSERVATION_CAPABILITIES:
            inputs = 0
    if not needs or not linear(original):
        return [dict(step) for step in original]

    rebuilt: list[dict[str, Any]] = []
    inputs = 0
    added = 0
    for step in original:
        cap = capability(step)
        previous = capability(rebuilt[-1]) if rebuilt else ""
        insert = cap == "device.mouse.click" and previous not in OBSERVATION_CAPABILITIES
        if cap in INPUT_CAPABILITIES and inputs >= MAX_INPUT_ACTIONS_BEFORE_OBSERVE:
            insert = True
        if insert:
            added += 1
            previous_id = rebuilt[-1]["step_id"] if rebuilt else None
            rebuilt.append({
                "step_id": f"observe-barrier-{added}",
                "capability": "screen.observe",
                "target_platform": step.get("target_platform") or "desktop",
                "title": "Look at the screen before the next input",
                "arguments": {},
                "depends_on": [previous_id] if previous_id else [],
                "expected_outcome": "The foreground window was observed before more input.",
                "checkpoint_after": False,
                "verification_required": False,
            })
            inputs = 0
        copied = dict(step)
        copied["depends_on"] = [rebuilt[-1]["step_id"]] if rebuilt else []
        rebuilt.append(copied)
        if cap in INPUT_CAPABILITIES:
            inputs += 1
        elif cap in OBSERVATION_CAPABILITIES:
            inputs = 0
    if len(rebuilt) > max_steps:
        return [dict(step) for step in original]
    return rebuilt
