from __future__ import annotations

import pytest

from desktop.executor import SUPPORTED_CAPABILITIES, UnsupportedCapability
from desktop.tests.test_executor import make_executor


def _metadata(app="notepad.exe", identity="window-1"):
    return {
        "application_name": app,
        "window_title": "Editor",
        "window_identity": identity,
        "bounds": {"left": 0, "top": 0, "right": 800, "bottom": 600},
        "coordinate_space": "absolute_screen_pixels",
    }


def _control(name="Save", control_type="Button", enabled=True, visible=True):
    return {
        "name": name,
        "control_type": control_type,
        "enabled": enabled,
        "visible": visible,
        "bounds": {"left": 10, "top": 10, "right": 90, "bottom": 30},
        "coordinate_space": "absolute_screen_pixels",
    }


def test_screen_verify_control_build_contract_and_validation():
    executor, _, _ = make_executor()
    command, specification = executor._build_command({
        "capability": "screen.verify_control",
        "arguments": {
            "expected_name": "Save",
            "control_type": "Button",
            "expected_application_name": "notepad.exe",
        },
    })
    assert "accessible control presence" in command
    assert specification == {
        "kind": "screen_verify_control",
        "expected_name": "Save",
        "control_type": "Button",
        "expected_application_name": "notepad.exe",
    }
    assert "screen.verify_control" in SUPPORTED_CAPABILITIES

    for arguments in (
        {},
        {"expected_name": ""},
        {"expected_name": "x" * 161},
        {"expected_name": "Save", "control_type": "Edit"},
        {"expected_name": "Save", "expected_application_name": ""},
        {"expected_name": "Save", "extra": True},
    ):
        with pytest.raises(UnsupportedCapability):
            executor._build_command({
                "capability": "screen.verify_control",
                "arguments": arguments,
            })


def test_screen_verify_control_dispatches_consented_uia_and_checks_identity(monkeypatch):
    executor, _, _ = make_executor()
    metadata_calls = []
    inspection_calls = []

    monkeypatch.setattr(
        "desktop.screen_context._read_foreground_window_metadata",
        lambda: metadata_calls.append("read") or _metadata(),
    )
    monkeypatch.setattr(
        "desktop.ui_automation.inspect_foreground_elements",
        lambda metadata=None: inspection_calls.append(metadata) or {
            "success": True,
            "observation": {"window_title": "Editor", "elements": [_control()]},
        },
    )
    outcome = executor.execute_step({
        "capability": "screen.verify_control",
        "arguments": {
            "expected_name": "save",
            "control_type": "Button",
            "expected_application_name": "notepad.exe",
        },
    })
    assert len(metadata_calls) == 2
    assert inspection_calls == [_metadata()]
    assert outcome["success"] is True
    assert outcome["verified"] is True
    assert outcome["receipt"]["verification"]["method"] == "windows_uia_exact_unique_visible_enabled_control"
    assert outcome["receipt"]["verification"]["matching_control_count"] == 1


def test_screen_verify_control_skips_inspection_on_wrong_app_or_focus_change(monkeypatch):
    executor, _, _ = make_executor()
    monkeypatch.setattr(
        "desktop.screen_context._read_foreground_window_metadata",
        lambda: _metadata(app="chrome.exe"),
    )
    inspection_called = False

    def forbidden_inspection(_metadata=None):
        nonlocal inspection_called
        inspection_called = True
        raise AssertionError("A mismatched app must not be inspected.")

    monkeypatch.setattr("desktop.ui_automation.inspect_foreground_elements", forbidden_inspection)
    wrong_app = executor.execute_step({
        "capability": "screen.verify_control",
        "arguments": {"expected_name": "Save", "expected_application_name": "notepad.exe"},
    })
    assert wrong_app["success"] is False
    assert wrong_app["verified"] is False
    assert inspection_called is False

    executor2, _, _ = make_executor()
    windows = iter([_metadata(identity="window-1"), _metadata(identity="window-2")])
    monkeypatch.setattr(
        "desktop.screen_context._read_foreground_window_metadata",
        lambda: next(windows),
    )
    monkeypatch.setattr(
        "desktop.ui_automation.inspect_foreground_elements",
        lambda metadata=None: {"success": True, "observation": {"window_title": "Editor", "elements": [_control()]}},
    )
    changed = executor2.execute_step({
        "capability": "screen.verify_control",
        "arguments": {"expected_name": "Save"},
    })
    assert changed["success"] is False
    assert "changed during UI control verification" in changed["error"]
