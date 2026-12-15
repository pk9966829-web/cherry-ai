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
