from __future__ import annotations

import pytest

from desktop.executor import DesktopExecutor, SUPPORTED_CAPABILITIES, UnsupportedCapability
from desktop.tests.test_executor import make_executor


def test_unified_screen_context_capability_is_registered_and_strict():
    executor, _, _ = make_executor()
    assert "screen.inspect_context" in SUPPORTED_CAPABILITIES
    command, specification = executor._build_command({
        "capability": "screen.inspect_context",
        "arguments": {},
    })
    assert "unified OCR" in command
    assert specification == {"kind": "screen_inspect_context"}
    with pytest.raises(UnsupportedCapability):
        executor._build_command({
            "capability": "screen.inspect_context",
            "arguments": {"window_title": "untrusted"},
        })


def test_unified_screen_context_uses_adapter_and_receipt_verifies_observation_only(monkeypatch):
    executor, _, _ = make_executor()
    context = {"success": True, "observation": {
        "window_title": "Notepad", "application_name": "notepad.exe",
        "window_consistent": True, "text": "hello", "interactive_elements": [],
        "screenshot_retained": False,
    }}
    monkeypatch.setattr(
        "desktop.screen_context.capture_screen_context",
        lambda: context,
    )
    monkeypatch.setattr(
        "desktop.executor.route_local_command",
        lambda _command: pytest.fail("Screen context must not use the generic command router."),
    )
    outcome = executor.execute_step({
        "capability": "screen.inspect_context",
        "arguments": {},
    })
    assert outcome["success"] is True
    assert outcome["verified"] is True
    assert outcome["receipt"]["local_result"]["observation"]["text"] == "hello"
    verification = outcome["receipt"]["verification"]
    assert verification["method"] == "separate_local_ocr_and_uia_context_composition"
    assert "not application state" in verification["detail"]


def test_screen_context_result_exposes_bounded_task_session_lifecycle(monkeypatch):
    executor, _, _ = make_executor()
    executor._active_task_id = "task-session-1"
    context = {"success": True, "observation": {
        "window_title": "Notepad", "application_name": "notepad.exe",
        "window_consistent": True, "text": "hello", "text_regions": [],
        "interactive_elements": [], "source_status": {"ocr": "available"},
        "source_captured_at": {"ocr": "2026-12-11T12:00:00+00:00"},
        "freshness": {"context_usable": True}, "screenshot_retained": False,
    }}
    monkeypatch.setattr("desktop.screen_context.capture_screen_context", lambda: context)
    outcome = executor.execute_step({"capability": "screen.inspect_context", "arguments": {}})
    lifecycle = outcome["receipt"]["local_result"]["observation"]["lifecycle"]
    assert outcome["success"] is True
    assert lifecycle["state"] == "active"
    assert lifecycle["storage"] == "ephemeral_process_memory"
    assert lifecycle["screenshot_retained"] is False
    session = executor._screen_observation_sessions.get(lifecycle["session_id"])
    assert session is not None
    assert session["observation"]["text"] == "hello"
