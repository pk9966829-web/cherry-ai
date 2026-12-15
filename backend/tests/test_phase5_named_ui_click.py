from __future__ import annotations

from agent_runtime import CAPABILITIES, SENSITIVE_ARGUMENT_CAPABILITIES, SENSITIVE_RECEIPT_CAPABILITIES
from companion_brain import IMPLEMENTED_EXECUTORS, _validate_plan_arguments


def test_named_ui_click_is_high_risk_and_requires_approval():
    capability = CAPABILITIES["device.ui.click_named_element"]
    assert capability["platforms"] == ["desktop", "android"]
    assert capability["risk"] == "high"
    assert capability["requires_permission"] is True
    assert capability["requires_approval"] is True
    assert capability["reversible"] is False
    assert "device.ui.click_named_element" in SENSITIVE_RECEIPT_CAPABILITIES


def test_named_ui_click_planner_requires_exact_safe_label_contract():
    assert _validate_plan_arguments("device.ui.click_named_element", {"name": "Save"})
    assert _validate_plan_arguments(
        "device.ui.click_named_element", {"name": "Save", "control_type": "Button"}
    )
    assert not _validate_plan_arguments("device.ui.click_named_element", {"name": "Delete account"})
    assert not _validate_plan_arguments("device.ui.click_named_element", {"name": "Submit"})
    assert not _validate_plan_arguments("device.ui.click_named_element", {"name": "Save", "control_type": "Edit"})
    assert not _validate_plan_arguments("device.ui.click_named_element", {"name": "Save", "extra": True})
    assert "device.ui.click_named_element" in IMPLEMENTED_EXECUTORS["desktop"]


def test_named_ui_click_plan_routes_only_to_a_paired_desktop():
    from companion_brain import _safe_task_plan

    class FakeRuntime:
        created = None

        def list_capabilities(self):
            return [{"name": "device.ui.click_named_element", "platforms": ["desktop"]}]

        def create_task(self, **kwargs):
            self.created = kwargs
            return {"task_id": "task-ui-1", "state": "planned", **kwargs}

    runtime = FakeRuntime()
    plan = {
        "goal": "Click Save in the editor",
        "steps": [{
            "step_id": "click-save",
            "capability": "device.ui.click_named_element",
            "target_platform": "desktop",
            "title": "Click Save",
            "arguments": {"name": "Save", "control_type": "Button"},
            "depends_on": [],
            "expected_outcome": "The Save button is activated",
            "depends_on": [],
            "expected_outcome": "The Save button is activated",
        }],
    }
    devices = [{
        "device_id": "desktop-1", "platform": "desktop", "status": "paired",
        "capabilities": ["device.ui.click_named_element"],
    }]
    result = _safe_task_plan(plan, "Click the Save button", runtime, devices, "phone-1")
    assert result["task_id"] == "task-ui-1"
    assert runtime.created["steps"][0]["capability"] == "device.ui.click_named_element"
    assert runtime.created["origin_device_id"] == "phone-1"


def test_screen_verify_text_is_approval_gated_and_sensitive():
    capability = CAPABILITIES["screen.verify_text"]
    assert capability["platforms"] == ["desktop"]
    assert capability["risk"] == "medium"
    assert capability["requires_permission"] is True
    assert capability["requires_approval"] is True
    assert capability["reversible"] is True
    assert "screen.verify_text" in SENSITIVE_RECEIPT_CAPABILITIES
    assert "screen.verify_text" in IMPLEMENTED_EXECUTORS["desktop"]


def test_screen_verify_text_planner_validation_bounds_and_app_binding():
    assert _validate_plan_arguments("screen.verify_text", {"expected_text": "Saved successfully"})
    assert _validate_plan_arguments(
        "screen.verify_text",
        {"expected_text": "Saved", "minimum_confidence": 85, "expected_application_name": "notepad.exe"},
    )
    assert not _validate_plan_arguments("screen.verify_text", {"expected_text": ""})
    assert not _validate_plan_arguments("screen.verify_text", {"expected_text": "Saved", "minimum_confidence": True})
    assert not _validate_plan_arguments("screen.verify_text", {"expected_text": "Saved", "minimum_confidence": 96})
    assert not _validate_plan_arguments("screen.verify_text", {"expected_text": "Saved", "extra": "ignored"})
    assert not _validate_plan_arguments("screen.verify_text", {"expected_text": "Saved\n"})


def test_screen_verify_text_plan_is_scoped_to_paired_desktop_and_origin():
    from companion_brain import _safe_task_plan

    class FakeRuntime:
        created = None

        def list_capabilities(self):
            return [{
                "name": "screen.verify_text",
                "platforms": ["desktop"],
                "risk": "medium",
                "requires_approval": True,
            }]

        def create_task(self, **kwargs):
            self.created = kwargs
            return {"task_id": "task-verify-1", "state": "planned", **kwargs}

    runtime = FakeRuntime()
    plan = {
        "goal": "Verify the saved status in Notepad",
        "steps": [{
            "step_id": "verify-saved",
            "capability": "screen.verify_text",
            "target_platform": "desktop",
            "title": "Verify visible saved status",
            "arguments": {
                "expected_text": "Saved successfully",
                "minimum_confidence": 80,
                "expected_application_name": "notepad.exe",
            },
            "depends_on": [],
            "expected_outcome": "The saved status text is visible in Notepad",
        }],
    }
    devices = [{
        "device_id": "desktop-1", "platform": "desktop", "status": "paired",
        "capabilities": ["screen.verify_text"],
    }]
    result = _safe_task_plan(plan, "Verify the saved status in Notepad", runtime, devices, "phone-1")
    assert result["task_id"] == "task-verify-1"
    assert runtime.created["steps"][0]["capability"] == "screen.verify_text"
    assert runtime.created["origin_device_id"] == "phone-1"


def test_screen_verify_control_is_approval_gated_and_sensitive():
    capability = CAPABILITIES["screen.verify_control"]
    assert capability["platforms"] == ["desktop"]
    assert capability["risk"] == "medium"
    assert capability["requires_permission"] is True
    assert capability["requires_approval"] is True
    assert capability["reversible"] is True
    assert "screen.verify_control" in SENSITIVE_RECEIPT_CAPABILITIES
    assert "screen.verify_control" in SENSITIVE_ARGUMENT_CAPABILITIES
    assert "screen.verify_control" in IMPLEMENTED_EXECUTORS["desktop"]


def test_screen_verify_control_planner_validation_is_exact_and_bounded():
    assert _validate_plan_arguments("screen.verify_control", {"expected_name": "Save"})
    assert _validate_plan_arguments(
        "screen.verify_control",
        {"expected_name": "Save", "control_type": "Button", "expected_application_name": "notepad.exe"},
    )
    assert not _validate_plan_arguments("screen.verify_control", {"expected_name": ""})
    assert not _validate_plan_arguments("screen.verify_control", {"expected_name": "x" * 161})
    assert not _validate_plan_arguments("screen.verify_control", {"expected_name": "Save", "control_type": "Edit"})
    assert not _validate_plan_arguments("screen.verify_control", {"expected_name": "Save", "extra": "ignored"})
    assert not _validate_plan_arguments("screen.verify_control", {"expected_name": "Save\nDelete"})


def test_screen_verify_control_planner_routes_to_registered_desktop():
    from companion_brain import _safe_task_plan

    class FakeRuntime:
        created = None

        def list_capabilities(self):
            return [{"name": "screen.verify_control", "platforms": ["desktop"]}]

        def create_task(self, **kwargs):
            self.created = kwargs
            return {"task_id": "task-control-verify", "state": "planned", **kwargs}

    runtime = FakeRuntime()
    plan = {
        "goal": "Verify the Save button in Notepad",
        "steps": [{
            "step_id": "verify-save",
            "capability": "screen.verify_control",
            "target_platform": "desktop",
            "title": "Verify the Save button is visible and enabled",
            "arguments": {
                "expected_name": "Save",
                "control_type": "Button",
                "expected_application_name": "notepad.exe",
            },
            "depends_on": [],
            "expected_outcome": "The Save button is visible and enabled in Notepad",
        }],
    }
    devices = [{
        "device_id": "desktop-1", "platform": "desktop", "status": "paired",
        "capabilities": ["screen.verify_control"],
    }]
    result = _safe_task_plan(plan, "Verify the Save button in Notepad", runtime, devices, "phone-1")
    assert result["task_id"] == "task-control-verify"
    assert runtime.created["steps"][0]["capability"] == "screen.verify_control"
    assert runtime.created["origin_device_id"] == "phone-1"
