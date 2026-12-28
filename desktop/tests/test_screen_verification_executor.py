from __future__ import annotations

import pytest

from desktop.executor import SUPPORTED_CAPABILITIES, UnsupportedCapability
from desktop.tests.test_executor import make_executor


def test_screen_verify_text_build_command_requires_strict_criteria():
    executor, _, _ = make_executor()
    command, specification = executor._build_command({
        "capability": "screen.verify_text",
        "arguments": {
            "expected_text": "Saved successfully",
            "minimum_confidence": 82,
            "expected_application_name": "notepad.exe",
        },
    })
    assert "exact expected screen phrase" in command
    assert specification == {
        "kind": "screen_verify_text",
        "expected_text": "Saved successfully",
        "minimum_confidence": 82,
        "expected_application_name": "notepad.exe",
    }
    assert "screen.verify_text" in SUPPORTED_CAPABILITIES

    for arguments in (
        {},
        {"expected_text": ""},
        {"expected_text": "x" * 201},
        {"expected_text": "Saved", "minimum_confidence": True},
        {"expected_text": "Saved", "minimum_confidence": 96},
        {"expected_text": "Saved", "expected_application_name": ""},
        {"expected_text": "Saved", "extra": True},
    ):
        with pytest.raises(UnsupportedCapability):
            executor._build_command({
                "capability": "screen.verify_text",
                "arguments": arguments,
            })


def test_screen_verify_text_dispatches_fresh_context_and_returns_verification(monkeypatch):
    executor, _, _ = make_executor()
    captured = []

    monkeypatch.setattr(
        "desktop.screen_context.capture_screen_context",
        lambda: captured.append("fresh-consented-context") or {
            "success": True,
            "observation": {
                "application_name": "notepad.exe",
                "text_regions": [
                    {"text": "Saved", "confidence": 91.0},
                    {"text": "successfully", "confidence": 88.0},
                ],
                "source_captured_at": {"ocr": "2026-12-03T10:00:00+00:00"},
            },
        },
    )
    outcome = executor.execute_step({
        "capability": "screen.verify_text",
        "arguments": {
            "expected_text": "Saved successfully",
            "minimum_confidence": 80,
            "expected_application_name": "notepad.exe",
        },
    })
    assert captured == ["fresh-consented-context"]
    assert outcome["success"] is True
    assert outcome["verified"] is True
    assert outcome["receipt"]["verification"]["method"] == "foreground_app_and_ocr_exact_token_phrase"
    assert outcome["receipt"]["verification"]["minimum_observed_confidence"] == 88.0


def test_screen_verify_text_failure_keeps_reason_in_receipt(monkeypatch):
    executor, _, _ = make_executor()
    monkeypatch.setattr(
        "desktop.screen_context.capture_screen_context",
        lambda: {"success": True, "observation": {
            "application_name": "notepad.exe",
            "text_regions": [{"text": "Unsaved", "confidence": 99.0}],
            "source_captured_at": {"ocr": "2026-12-03T10:00:00+00:00"},
        }},
    )
    outcome = executor.execute_step({
        "capability": "screen.verify_text",
        "arguments": {"expected_text": "Saved"},
    })
    assert outcome["success"] is False
    assert outcome["verified"] is False
    assert "not found" in outcome["error"]
    assert outcome["receipt"]["verification"]["method"] == "foreground_app_and_ocr_exact_token_phrase"
