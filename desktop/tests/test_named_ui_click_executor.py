from __future__ import annotations

import pytest

from desktop.executor import UnsupportedCapability
from desktop.tests.test_executor import make_executor


def test_named_ui_click_requires_exact_label_and_supported_optional_type():
    executor, _, _ = make_executor()
    command, specification = executor._build_command({
        "capability": "device.ui.click_named_element",
        "arguments": {"name": "Save", "control_type": "Button"},
    })
    assert "Save" in command
    assert specification == {
        "kind": "ui_click_named_element", "name": "Save", "control_type": "Button",
    }
    _, without_type = executor._build_command({
        "capability": "device.ui.click_named_element",
        "arguments": {"name": "Save"},
    })
    assert without_type == {
        "kind": "ui_click_named_element", "name": "Save", "control_type": None,
    }
    for arguments in (
        {},
        {"name": ""},
        {"name": "Save", "control_type": "Edit"},
        {"name": "Save", "extra": True},
        {"name": "x" * 161},
    ):
        with pytest.raises(UnsupportedCapability):
            executor._build_command({
                "capability": "device.ui.click_named_element",
                "arguments": arguments,
            })


def test_named_ui_click_dispatch_uses_ui_automation_and_delivery_only_receipt(monkeypatch):
    from desktop.executor import SUPPORTED_CAPABILITIES

    executor, _, _ = make_executor()
    assert "device.ui.click_named_element" in SUPPORTED_CAPABILITIES
    called = []
    monkeypatch.setattr(
        "desktop.ui_automation.click_foreground_element_by_name",
        lambda name, control_type: called.append((name, control_type)) or {
            "success": True,
            "clicked_element": {"name": name, "control_type": control_type},
            "application_outcome_verified": False,
        },
    )
    monkeypatch.setattr(
        "desktop.executor.route_local_command",
        lambda _command: pytest.fail("Named UI clicks must not use the generic command router."),
    )
    outcome = executor.execute_step({
        "capability": "device.ui.click_named_element",
        "arguments": {"name": "Save", "control_type": "Button"},
    })
    assert called == [("Save", "Button")]
    assert outcome["success"] is True
    assert outcome["verified"] is True
    assert outcome["receipt"]["local_result"]["clicked_element"]["name"] == "Save"
    assert outcome["receipt"]["verification"]["method"] == "windows_uia_exact_unique_label_click"
    assert "not verified" in outcome["receipt"]["verification"]["detail"]
