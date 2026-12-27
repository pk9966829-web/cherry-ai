import pytest
from agent_runtime import AgentRuntime, AgentRuntimeError


def _click(step_id, x):
    return {
        "step_id": step_id,
        "capability": "device.mouse.click",
        "target_platform": "desktop",
        "title": "Click",
        "arguments": {"x": x, "y": 2, "button": "left"},
    }


def test_duplicate_desktop_clicks_are_refused_at_creation(tmp_path):
    runtime = AgentRuntime(tmp_path / "guard.sqlite3")
    click = _click("one", 1)
    click2 = _click("two", 1)
    with pytest.raises(AgentRuntimeError, match="Desktop plan refused"):
        runtime.create_task("Click twice", [click, click2])


def test_phone_only_task_is_not_desktop_checked(tmp_path):
    runtime = AgentRuntime(tmp_path / "phone.sqlite3")
    task = runtime.create_task("Set volume", [{
        "step_id": "volume",
        "capability": "device.volume.set",
        "target_platform": "android",
        "title": "Set volume",
        "arguments": {"volume": 20},
    }])
    assert task["steps"][0]["state"] == "pending"


def test_requested_app_launch_waits_and_cannot_disable_mouse_approval(tmp_path):
    runtime = AgentRuntime(tmp_path / "raise.sqlite3")
    task = runtime.create_task("Open notepad", [{
        "step_id": "launch",
        "capability": "device.app.launch",
        "target_platform": "desktop",
        "title": "Open notepad",
        "arguments": {"app": "notepad"},
        "approval_required": True,
    }])
    assert task["steps"][0]["state"] == "awaiting_approval"
    forced = runtime.create_task("Click anyway", [{
        "step_id": "click",
        "capability": "device.mouse.click",
        "target_platform": "desktop",
        "title": "Click",
        "arguments": {"x": 1, "y": 2},
        "approval_required": False,
    }])
    assert forced["steps"][0]["approval_required"] is True
