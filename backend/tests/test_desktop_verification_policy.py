"""Tests for Phase C desktop verification policy."""
from __future__ import annotations

from desktop_verification_policy import (
    assess_verification_requirements,
    format_verification_block_error,
)


def test_missing_verification_required_on_mouse_blocked():
    steps = [
        {
            "capability": "device.mouse.click",
            "target_platform": "desktop",
            "arguments": {"x": 1, "y": 2},
            "verification_required": False,
        }
    ]
    result = assess_verification_requirements(steps)
    assert result["decision"] == "blocked"
    assert any(m["code"] == "verification_required_missing" for m in result["missing"])
    assert "verification" in format_verification_block_error(result).lower()


def test_verification_required_present_ok():
    steps = [
        {
            "capability": "device.mouse.click",
            "target_platform": "desktop",
            "arguments": {"x": 1, "y": 2},
            "verification_required": True,
        }
    ]
    result = assess_verification_requirements(steps)
    assert result["decision"] == "ok"
    assert result["missing"] == []
    assert 0 in result["required_indices"]


def test_android_steps_ignored():
    steps = [
        {
            "capability": "device.volume.set",
            "target_platform": "android",
            "arguments": {"volume": 50},
        }
    ]
    result = assess_verification_requirements(steps)
    assert result["decision"] == "ok"
    assert result["required_indices"] == []


def test_observe_not_required():
    steps = [
        {
            "capability": "screen.observe",
            "target_platform": "desktop",
            "arguments": {},
        }
    ]
    result = assess_verification_requirements(steps)
    assert result["decision"] == "ok"
    assert result["required_indices"] == []
