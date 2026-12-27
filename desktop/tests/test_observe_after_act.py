"""Tests for Phase B observe-after-act helpers."""
from __future__ import annotations

from desktop.observe_after_act import (
    INPUT_KINDS_REQUIRING_OBSERVE,
    capture_pre_input_baseline,
    should_block_blind_retry,
    verify_post_input_outcome,
)


def test_input_kinds_cover_mouse_keyboard_ui():
    assert "mouse_click" in INPUT_KINDS_REQUIRING_OBSERVE
    assert "keyboard_text" in INPUT_KINDS_REQUIRING_OBSERVE
    assert "ui_click_named_element" in INPUT_KINDS_REQUIRING_OBSERVE


def test_delivery_only_never_marks_outcome_verified():
    baseline = {"foreground": {"hwnd": 1, "title": "App"}}
    local = {"success": True}
    result = verify_post_input_outcome(baseline, local, kind="mouse_click")
    assert result["verified"] is False
    assert result["application_outcome_verified"] is False
    assert result["delivery_confirmed"] is True
    assert result["recommend_observe"] is True
    assert result["method"] == "input_delivery_only"


def test_failed_delivery():
    result = verify_post_input_outcome(None, {"success": False}, kind="mouse_click")
    assert result["verified"] is False
    assert result["method"] == "input_not_delivered"


def test_screen_change_verified_promotes_outcome():
    result = verify_post_input_outcome(
        {"foreground": None},
        {"success": True},
        kind="keyboard_text",
        screen_change_result={"verified": True, "method": "test"},
    )
    assert result["verified"] is True
    assert result["application_outcome_verified"] is True
    assert result["method"] == "screen_change_after_input"


def test_screen_unchanged_recommends_observe():
    result = verify_post_input_outcome(
        None,
        {"success": True},
        kind="mouse_scroll",
        screen_change_result={"verified": False},
    )
    assert result["verified"] is False
    assert result["recommend_observe"] is True
    assert result["method"] == "screen_unchanged_after_input"


def test_blind_retry_blocked():
    previous = {
        "verified": False,
        "specification": {"kind": "mouse_click", "x": 10, "y": 20, "button": "left"},
    }
    nxt = {"kind": "mouse_click", "x": 10, "y": 20, "button": "left"}
    assert should_block_blind_retry(previous, nxt) is True


def test_blind_retry_allowed_when_previous_verified():
    previous = {
        "verified": True,
        "specification": {"kind": "mouse_click", "x": 10, "y": 20, "button": "left"},
    }
    nxt = {"kind": "mouse_click", "x": 10, "y": 20, "button": "left"}
    assert should_block_blind_retry(previous, nxt) is False


def test_different_target_not_blind_retry():
    previous = {
        "verified": False,
        "specification": {"kind": "mouse_click", "x": 10, "y": 20, "button": "left"},
    }
    nxt = {"kind": "mouse_click", "x": 99, "y": 20, "button": "left"}
    assert should_block_blind_retry(previous, nxt) is False


def test_capture_baseline_structure():
    baseline = capture_pre_input_baseline()
    assert "foreground" in baseline
    assert "platform" in baseline
