"""Unit tests for desktop plan validation and risk classification."""
from __future__ import annotations

import pytest

from desktop.action_risk import (
    RiskLevel,
    requires_explicit_approval,
    risk_for_capability,
    risk_for_label,
    risk_for_step,
)
from desktop.plan_guard import (
    MAX_STEPS_PER_BATCH,
    PlanGuardError,
    assert_plan_executable,
    split_at_observation_barrier,
    validate_desktop_plan,
)

ALLOWED = {
    "device.app.launch",
    "device.mouse.click",
    "device.mouse.scroll",
    "device.keyboard.type_text",
    "device.keyboard.shortcut",
    "device.ui.click_named_element",
    "device.browser.open_url",
    "screen.observe",
    "screen.verify_change",
}


def test_risk_for_safe_capability():
    assert risk_for_capability("device.volume.set") == RiskLevel.LOW
    assert risk_for_capability("screen.observe") == RiskLevel.LOW


def test_risk_for_unknown_capability_is_high():
    assert risk_for_capability("device.shell.run") == RiskLevel.HIGH
    assert risk_for_capability("") == RiskLevel.HIGH


def test_risk_for_destructive_label():
    assert risk_for_label("Delete account") >= RiskLevel.HIGH
    assert risk_for_label("Confirm payment") == RiskLevel.CRITICAL
    assert risk_for_label("Save") == RiskLevel.MEDIUM


def test_risk_for_step_promotes_on_label():
    step = {
        "capability": "device.ui.click_named_element",
        "arguments": {"name": "Place order"},
    }
    assert risk_for_step(step) >= RiskLevel.HIGH
    assert requires_explicit_approval(risk_for_step(step))


def test_empty_plan_is_ok():
    result = validate_desktop_plan([])
    assert result.ok
    assert result.max_risk == RiskLevel.NONE


def test_unknown_capability_rejected():
    result = validate_desktop_plan(
        [{"capability": "device.shell.run", "arguments": {}}],
        allowed_capabilities=ALLOWED,
    )
    assert not result.ok
    assert any(i.code == "unknown_capability" for i in result.issues)


def test_https_url_required():
    result = validate_desktop_plan(
        [{"capability": "device.browser.open_url", "arguments": {"url": "http://example.com"}}],
        allowed_capabilities=ALLOWED,
    )
    assert not result.ok
    assert any(i.code == "url_https" for i in result.issues)


def test_type_text_length_limit():
    result = validate_desktop_plan(
        [
            {
                "capability": "device.keyboard.type_text",
                "arguments": {"text": "x" * 2500},
            }
        ],
        allowed_capabilities=ALLOWED,
    )
    assert not result.ok
    assert any(i.code == "type_text_too_long" for i in result.issues)


def test_duplicate_consecutive_clicks_blocked():
    click = {
        "capability": "device.mouse.click",
        "arguments": {"x": 100, "y": 200, "kind": "click"},
    }
    result = validate_desktop_plan([click, dict(click)], allowed_capabilities=ALLOWED)
    assert not result.ok
    assert any(i.code == "duplicate_input" for i in result.issues)


def test_observation_barrier_after_many_inputs():
    plan = [
        {"capability": "device.mouse.click", "arguments": {"x": 1, "y": 2}},
        {"capability": "device.mouse.scroll", "arguments": {"x": 1, "y": 2, "axis": "vertical"}},
        {"capability": "device.keyboard.shortcut", "arguments": {"shortcut": "CTRL+C"}},
        {"capability": "device.mouse.click", "arguments": {"x": 3, "y": 4}},
    ]
    result = validate_desktop_plan(plan, allowed_capabilities=ALLOWED)
    assert not result.ok
    assert any(i.code == "needs_observation" for i in result.issues)


def test_observation_resets_input_counter():
    plan = [
        {"capability": "device.mouse.click", "arguments": {"x": 1, "y": 2}},
        {"capability": "device.mouse.scroll", "arguments": {"x": 1, "y": 2}},
        {"capability": "screen.observe", "arguments": {}},
        {"capability": "device.mouse.click", "arguments": {"x": 3, "y": 4}},
    ]
    result = validate_desktop_plan(plan, allowed_capabilities=ALLOWED)
    assert result.ok


def test_plan_too_long_truncated():
    plan = [
        {"capability": "screen.observe", "arguments": {}}
        for _ in range(MAX_STEPS_PER_BATCH + 3)
    ]
    result = validate_desktop_plan(plan, allowed_capabilities=ALLOWED)
    assert not result.ok
    assert result.truncated_after == MAX_STEPS_PER_BATCH
    assert any(i.code == "plan_too_long" for i in result.issues)


def test_assert_plan_executable_raises():
    with pytest.raises(PlanGuardError) as excinfo:
        assert_plan_executable(
            [{"capability": "not.real", "arguments": {}}],
            allowed_capabilities=ALLOWED,
        )
    assert not excinfo.value.result.ok


def test_split_at_observation_barrier():
    plan = [
        {"capability": "device.mouse.click", "arguments": {"x": 1, "y": 1}},
        {"capability": "device.mouse.click", "arguments": {"x": 2, "y": 2}},
        {"capability": "device.mouse.click", "arguments": {"x": 3, "y": 3}},
        {"capability": "device.mouse.click", "arguments": {"x": 4, "y": 4}},
        {"capability": "device.keyboard.type_text", "arguments": {"text": "hi"}},
    ]
    head, tail = split_at_observation_barrier(plan, max_input_before_barrier=3)
    assert len(head) == 3
    assert len(tail) == 2


def test_named_element_requires_label():
    result = validate_desktop_plan(
        [{"capability": "device.ui.click_named_element", "arguments": {}}],
        allowed_capabilities=ALLOWED,
    )
    assert not result.ok
    assert any(i.code == "named_element" for i in result.issues)


def test_approval_indices_for_ui_click():
    result = validate_desktop_plan(
        [
            {
                "capability": "device.ui.click_named_element",
                "arguments": {"name": "OK"},
            }
        ],
        allowed_capabilities=ALLOWED,
    )
    # Shape is valid; approval is still required because UI click is HIGH risk.
    assert result.ok
    assert 0 in result.approval_required_indices
    assert result.max_risk >= RiskLevel.HIGH
