"""Tests for backend desktop plan safety gate (Phase 4 / Opensky-inspired)."""
from __future__ import annotations

from desktop_plan_safety import (
    assess_desktop_steps,
    format_desktop_block_error,
    steps_to_guard_format,
)


ALLOWED = {
    "device.mouse.click",
    "device.mouse.scroll",
    "device.keyboard.type_text",
    "device.keyboard.shortcut",
    "device.ui.click_named_element",
    "device.browser.open_url",
    "device.app.launch",
    "screen.observe",
    "screen.verify_change",
}


def test_non_desktop_steps_are_skipped():
    steps = [
        {
            "capability": "device.volume.set",
            "target_platform": "android",
            "arguments": {"volume": 50},
        }
    ]
    result = assess_desktop_steps(steps, allowed_capabilities=ALLOWED)
    assert result["decision"] == "skipped"
    assert result["desktop_step_count"] == 0


def test_desktop_duplicate_clicks_blocked():
    click = {
        "capability": "device.mouse.click",
        "target_platform": "desktop",
        "arguments": {"x": 10, "y": 20, "kind": "click"},
    }
    result = assess_desktop_steps([click, dict(click)], allowed_capabilities=ALLOWED)
    assert result["decision"] == "blocked"
    assert any(i["code"] == "duplicate_input" for i in result["issues"])
    assert "Desktop plan safety check failed" in format_desktop_block_error(result)


def test_observation_barrier_enforced():
    plan = [
        {"capability": "device.mouse.click", "target_platform": "windows", "arguments": {"x": 1, "y": 2}},
        {"capability": "device.mouse.scroll", "target_platform": "windows", "arguments": {"x": 1, "y": 2}},
        {"capability": "device.keyboard.shortcut", "target_platform": "windows", "arguments": {"shortcut": "CTRL+C"}},
        {"capability": "device.mouse.click", "target_platform": "windows", "arguments": {"x": 3, "y": 4}},
    ]
    result = assess_desktop_steps(plan, allowed_capabilities=ALLOWED)
    assert result["decision"] == "blocked"
    assert any(i["code"] == "needs_observation" for i in result["issues"])


def test_safe_desktop_plan_ok():
    plan = [
        {"capability": "device.mouse.click", "target_platform": "desktop", "arguments": {"x": 1, "y": 2}},
        {"capability": "screen.observe", "target_platform": "desktop", "arguments": {}},
        {"capability": "device.mouse.click", "target_platform": "desktop", "arguments": {"x": 3, "y": 4}},
    ]
    result = assess_desktop_steps(plan, allowed_capabilities=ALLOWED)
    assert result["decision"] == "ok"
    assert result["execution_authorized"] is False


def test_ui_click_requires_approval_index():
    plan = [
        {
            "capability": "device.ui.click_named_element",
            "target_platform": "desktop",
            "arguments": {"name": "OK"},
        }
    ]
    result = assess_desktop_steps(plan, allowed_capabilities=ALLOWED)
    assert result["decision"] == "ok"
    assert 0 in result["approval_required_indices"]


def test_http_url_blocked():
    plan = [
        {
            "capability": "device.browser.open_url",
            "target_platform": "desktop",
            "arguments": {"url": "http://example.com"},
        }
    ]
    result = assess_desktop_steps(plan, allowed_capabilities=ALLOWED)
    assert result["decision"] == "blocked"


def test_steps_to_guard_format_filters_platforms():
    steps = [
        {"capability": "device.mouse.click", "target_platform": "desktop", "arguments": {"x": 1, "y": 1}},
        {"capability": "device.volume.set", "target_platform": "android", "arguments": {"volume": 10}},
    ]
    desktop_only = steps_to_guard_format(steps)
    assert len(desktop_only) == 1
    assert desktop_only[0]["capability"] == "device.mouse.click"
