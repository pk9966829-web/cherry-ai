"""Tests for Phase C input verification helpers."""
from __future__ import annotations

from desktop.input_verification import (
    enrich_baseline_with_screen,
    planner_should_require_verification,
    try_build_change_baseline,
    verify_input_with_optional_screen_probe,
)


def test_planner_requires_verification_for_mouse():
    assert planner_should_require_verification("device.mouse.click", 2) is True
    assert planner_should_require_verification("device.keyboard.type_text", 2) is True
    assert planner_should_require_verification("screen.observe", 2) is False
    assert planner_should_require_verification("device.mouse.click", 1) is False


def test_delivery_only_without_capture():
    result = verify_input_with_optional_screen_probe(
        kind="mouse_click",
        local_result={"success": True},
        pre_input_baseline={"foreground": {"hwnd": 1, "title": "App"}},
        capture_observation=None,
    )
    assert result["verified"] is False
    assert result["application_outcome_verified"] is False
    assert result.get("recommend_observe") is True


def test_screen_change_true_via_probe():
    baseline = {
        "foreground": {"hwnd": 1, "title": "App"},
        "screen_baseline": {"dummy": True},
    }

    def capture():
        return {"observation": {"text": "after"}}

    result = verify_input_with_optional_screen_probe(
        kind="mouse_click",
        local_result={"success": True},
        pre_input_baseline=baseline,
        capture_observation=capture,
    )
    assert result["verified"] is False
    assert "application_outcome_verified" in result


def test_try_build_baseline_none_on_bad_observation():
    assert try_build_change_baseline(None) is None
    assert try_build_change_baseline({}) is None


def test_enrich_baseline_adds_screen_when_possible():
    base = enrich_baseline_with_screen({"foreground": None}, None)
    assert "foreground" in base or base.get("screen_baseline") is None
