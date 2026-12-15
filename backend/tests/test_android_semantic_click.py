from agent_runtime import CAPABILITIES
from companion_brain import IMPLEMENTED_EXECUTORS, _validate_plan_arguments


def test_android_semantic_click_is_registered_and_requires_approval():
    capability = CAPABILITIES["device.ui.click_named_element"]

    assert "android" in capability["platforms"]
    assert capability["risk"] == "high"
    assert capability["requires_permission"] is True
    assert capability["requires_approval"] is True
    assert "device.ui.click_named_element" in IMPLEMENTED_EXECUTORS["android"]


def test_android_semantic_click_accepts_only_a_safe_exact_label():
    assert _validate_plan_arguments("device.ui.click_named_element", {"name": "Open settings"})
    assert not _validate_plan_arguments("device.ui.click_named_element", {"name": "Delete account"})
    assert not _validate_plan_arguments("device.ui.click_named_element", {"name": "Pay now"})
    assert not _validate_plan_arguments(
        "device.ui.click_named_element", {"name": "Open settings", "extra": True}
    )
    assert not _validate_plan_arguments("device.ui.click_named_element", {"name": " "})
    assert not _validate_plan_arguments("device.ui.click_named_element", {"name": "Open\nsettings"})



def test_android_semantic_click_api_rejects_desktop_only_optional_arguments(monkeypatch):
    import pytest
    from fastapi import HTTPException
    import agent_api

    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: {
        "device_id": "phone-1", "platform": "android",
        "capabilities": ["agent.task.request"], "user_id": "account-1",
    })
    monkeypatch.setattr(agent_api.runtime, "list_capabilities", lambda: [{
        "name": "device.ui.click_named_element", "risk": "high", "requires_approval": True,
    }])
    request = agent_api.DeviceTaskRequest(goal="Open settings", steps=[{
        "step_id": "click-settings", "capability": "device.ui.click_named_element",
        "target_platform": "android", "title": "Open settings",
        "arguments": {"name": "Open settings", "control_type": "Button"},
    }])

    with pytest.raises(HTTPException) as error:
        agent_api.request_agent_task(request, authorization="Bearer phone-token")

    assert error.value.status_code == 422


def test_android_semantic_click_api_accepts_only_exact_name_argument(monkeypatch):
    import agent_api

    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: {
        "device_id": "phone-1", "platform": "android",
        "capabilities": ["agent.task.request"], "user_id": "account-1",
    })
    monkeypatch.setattr(agent_api.runtime, "list_capabilities", lambda: [{
        "name": "device.ui.click_named_element", "risk": "high", "requires_approval": True,
    }])
    monkeypatch.setattr(agent_api.runtime, "create_task", lambda **kwargs: {
        "task_id": "android-click-1", "state": "planned", **kwargs,
    })
    request = agent_api.DeviceTaskRequest(goal="Open settings", steps=[{
        "step_id": "click-settings", "capability": "device.ui.click_named_element",
        "target_platform": "android", "title": "Open settings",
        "arguments": {"name": "Open settings"},
    }])

    result = agent_api.request_agent_task(request, authorization="Bearer phone-token")

    assert result["success"] is True
    assert result["task"]["task_id"] == "android-click-1"


def test_android_app_launch_is_registered_and_accepts_only_a_bounded_exact_label():
    from agent_runtime import CAPABILITIES

    capability = CAPABILITIES["device.android.app.launch"]
    assert capability["platforms"] == ["android"]
    assert capability["risk"] == "low"
    assert capability["requires_permission"] is True
    assert capability["requires_approval"] is False
    assert "device.android.app.launch" in IMPLEMENTED_EXECUTORS["android"]
    assert _validate_plan_arguments("device.android.app.launch", {"app_label": "Chrome"})
    assert _validate_plan_arguments("device.android.app.launch", {"app_label": "WhatsApp"})
    assert not _validate_plan_arguments("device.android.app.launch", {"app_label": " "})
    assert not _validate_plan_arguments("device.android.app.launch", {"app_label": "Chrome\\nsettings"})
    assert not _validate_plan_arguments("device.android.app.launch", {"app_label": "Chrome", "package": "com.evil"})


def test_android_app_launch_task_api_accepts_exact_label_and_rejects_extra_fields(monkeypatch):
    import pytest
    from fastapi import HTTPException
    import agent_api

    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: {
        "device_id": "phone-1", "platform": "android",
        "capabilities": ["agent.task.request"], "user_id": "account-1",
    })
    monkeypatch.setattr(agent_api.runtime, "list_capabilities", lambda: [{
        "name": "device.android.app.launch", **CAPABILITIES["device.android.app.launch"],
    }])
    monkeypatch.setattr(agent_api.runtime, "create_task", lambda **kwargs: {
        "task_id": "android-launch-1", "state": "planned", **kwargs,
    })
    valid = agent_api.DeviceTaskRequest(goal="Open Chrome", steps=[{
        "step_id": "open-chrome", "capability": "device.android.app.launch",
        "target_platform": "android", "title": "Open Chrome",
        "arguments": {"app_label": "Chrome"},
    }])
    result = agent_api.request_agent_task(valid, authorization="Bearer phone-token")
    assert result["task"]["steps"][0]["arguments"] == {"app_label": "Chrome"}

    invalid = agent_api.DeviceTaskRequest(goal="Open Chrome", steps=[{
        "step_id": "open-chrome", "capability": "device.android.app.launch",
        "target_platform": "android", "title": "Open Chrome",
        "arguments": {"app_label": "Chrome", "package": "com.attacker.app"},
    }])
    with pytest.raises(HTTPException) as error:
        agent_api.request_agent_task(invalid, authorization="Bearer phone-token")
    assert error.value.status_code == 422
