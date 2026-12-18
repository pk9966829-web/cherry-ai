from companion_brain import IMPLEMENTED_EXECUTORS, _safe_task_plan, _validate_plan_arguments
from agent_runtime import AgentRuntime, CAPABILITIES


class FakeRuntime:
    def __init__(self):
        self.created = None

    def list_capabilities(self):
        return [
            {"name": "device.volume.set", "platforms": ["android", "desktop"]},
            {"name": "browser.search_products", "platforms": ["browser"]},
            {"name": "browser.research_public_web", "platforms": ["browser"]},
            {"name": "device.alarm.create", "platforms": ["android", "desktop"]},
        ]

    def create_task(self, **kwargs):
        self.created = kwargs
        return {"task_id": "task-1", "state": "planned", **kwargs}


def test_volume_plan_requires_bounded_integer():
    assert _validate_plan_arguments("device.volume.set", {"volume": 70})
    assert not _validate_plan_arguments("device.volume.set", {"volume": 101})
    assert not _validate_plan_arguments("device.volume.set", {"volume": "70"})
    assert not _validate_plan_arguments("device.volume.set", {"volume": True})


def test_browser_plan_rejects_non_https_or_embedded_credentials():
    assert _validate_plan_arguments("browser.search_products", {"query": "body spray under 1000"})
    assert not _validate_plan_arguments("browser.search_products", {"query": ""})
    assert not _validate_plan_arguments("browser.open_tab", {"url": "https://example.com"})
    assert not _validate_plan_arguments("browser.open_tab", {"url": "http://example.com"})
    assert not _validate_plan_arguments("browser.open_tab", {"url": "https://user:pass@example.com"})


def test_public_research_plan_has_a_bounded_source_limit():
    assert _validate_plan_arguments("browser.research_public_web", {"query": "compare hotels in Pune"})
    assert _validate_plan_arguments("browser.research_public_web", {"query": "compare hotels in Pune", "max_sources": 4})
    assert not _validate_plan_arguments("browser.research_public_web", {"query": "compare hotels", "max_sources": 5})
    assert not _validate_plan_arguments("browser.research_public_web", {"query": "compare hotels", "max_sources": True})
    assert not _validate_plan_arguments("browser.research_public_web", {"query": "compare hotels", "extra": "unsafe"})


def test_alarm_plan_requires_valid_24_hour_time():
    assert _validate_plan_arguments("device.alarm.create", {"hour": 17, "minute": 0})
    assert not _validate_plan_arguments("device.alarm.create", {"hour": 25, "minute": 0})
    assert not _validate_plan_arguments("device.alarm.create", {"hour": 17})


def test_plan_requires_a_registered_matching_executor():
    runtime = FakeRuntime()
    plan = {
        "goal": "Set phone volume to 70 percent",
        "steps": [{
            "step_id": "step-1", "capability": "device.volume.set",
            "target_platform": "android", "title": "Set media volume",
            "arguments": {"volume": 70},
            "depends_on": [],
            "expected_outcome": "The phone volume is set to 70 percent",
        }],
    }
    devices = [{"device_id": "phone-1", "platform": "android", "status": "paired",
                "capabilities": ["device.volume.set"]}]
    result = _safe_task_plan(plan, "Set phone volume to 70 percent", runtime, devices, "phone-1")
    assert result["task_id"] == "task-1"
    assert runtime.created["origin_device_id"] == "phone-1"

    assert _safe_task_plan(plan, "Set phone volume to 70 percent", runtime, [], "phone-1") is None


def test_plan_rejects_platform_and_argument_mismatch():
    runtime = FakeRuntime()
    devices = [{"device_id": "phone-1", "platform": "android", "status": "paired",
                "capabilities": ["device.volume.set"]}]
    invalid_platform = {
        "goal": "Set volume", "steps": [{
            "step_id": "step-1", "capability": "device.volume.set", "target_platform": "browser",
            "title": "Set volume", "arguments": {"volume": 50},
            "depends_on": [], "expected_outcome": "Volume is set",
        }],
    }
    invalid_args = {
        "goal": "Set volume", "steps": [{
            "step_id": "step-1", "capability": "device.volume.set", "target_platform": "android",
            "title": "Set volume", "arguments": {"volume": 500},
            "depends_on": [], "expected_outcome": "Volume is set",
        }],
    }
    assert _safe_task_plan(invalid_platform, "Set volume", runtime, devices, "phone-1") is None
    assert _safe_task_plan(invalid_args, "Set volume", runtime, devices, "phone-1") is None


def test_runtime_exposes_progress_and_next_step(tmp_path):
    runtime = AgentRuntime(tmp_path / "agent.db")
    task = runtime.create_task(
        goal="Set volume then create an alarm",
        steps=[
            {"step_id": "volume", "capability": "device.volume.set",
             "target_platform": "android", "title": "Set volume", "arguments": {"volume": 50}},
            {"step_id": "alarm", "capability": "device.alarm.create",
             "target_platform": "android", "title": "Create alarm", "arguments": {"hour": 17, "minute": 0}},
        ],
    )
    assert {
        key: task["progress"][key]
        for key in ("completed", "total", "percent", "remaining")
    } == {"completed": 0, "total": 2, "percent": 0, "remaining": 2}
    assert task["progress"]["settled"] == 0
    assert task["progress"]["state_counts"]["awaiting_verification"] == 0
    assert task["next_step"]["step_id"] == "volume"
    assert task["current_step"] is None
    assert task["waiting_for_approval"] is False


def test_planner_never_queues_capabilities_without_an_installed_executor():
    assert "phone.call" not in IMPLEMENTED_EXECUTORS["android"]
    assert "phone.whatsapp.quick_reply" not in IMPLEMENTED_EXECUTORS["android"]
    assert "email.send" not in IMPLEMENTED_EXECUTORS["desktop"]
    assert "commerce.order.place" not in IMPLEMENTED_EXECUTORS["browser"]


def test_failed_step_error_is_visible_and_does_not_suggest_later_steps(tmp_path):
    runtime = AgentRuntime(tmp_path / "agent-failure.db")
    task = runtime.create_task(
        goal="Set volume then create alarm",
        steps=[
            {"step_id": "volume", "capability": "device.volume.set",
             "target_platform": "android", "title": "Set volume", "arguments": {"volume": 50}},
            {"step_id": "alarm", "capability": "device.alarm.create",
             "target_platform": "android", "title": "Create alarm", "arguments": {"hour": 17, "minute": 0}},
        ],
    )
    claimed = runtime.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"})
    runtime.record_step_result(task["task_id"], claimed["step_id"], "phone-1",
                                False, False, {}, "Android denied the volume change.")
    failed = runtime.get_task(task["task_id"])
    assert failed["state"] == "failed"
    assert failed["error"] == "Android denied the volume change."
    assert failed["next_step"] is None


def test_desktop_app_launch_plan_is_allowlisted():
    assert _validate_plan_arguments("device.app.launch", {"app": "calculator"})
    assert _validate_plan_arguments("device.app.launch", {"app": "chrome"})
    assert not _validate_plan_arguments("device.app.launch", {"app": "powershell"})
    assert not _validate_plan_arguments("device.app.launch", {"app": "C:/Windows/System32/cmd.exe"})


def test_desktop_browser_url_requires_safe_https():
    assert _validate_plan_arguments("device.browser.open_url", {"url": "https://example.com/path"})
    assert not _validate_plan_arguments("device.browser.open_url", {"url": "http://example.com"})
    assert not _validate_plan_arguments("device.browser.open_url", {"url": "https://user:pass@example.com"})
    assert not _validate_plan_arguments("device.browser.open_url", {"url": "javascript:alert(1)"})


def test_visual_ui_inspection_and_element_click_plans_are_bounded():
    assert _validate_plan_arguments("screen.inspect_elements", {})
    assert not _validate_plan_arguments("screen.inspect_elements", {"window_title": "not trusted"})
    assert _validate_plan_arguments("device.ui.click_element", {"element_id": "a" * 20})
    assert not _validate_plan_arguments("device.ui.click_element", {"element_id": "A" * 20})
    assert not _validate_plan_arguments("device.ui.click_element", {"element_id": "a" * 19})
    assert not _validate_plan_arguments("device.ui.click_element", {"element_id": "a" * 20, "x": 10})
    assert "screen.inspect_elements" in IMPLEMENTED_EXECUTORS["desktop"]
    assert "device.ui.click_element" in IMPLEMENTED_EXECUTORS["desktop"]


def test_generic_ui_element_click_is_high_risk_and_approval_gated():
    details = CAPABILITIES["device.ui.click_element"]
    assert details["risk"] == "high"
    assert details["requires_permission"] is True
    assert details["requires_approval"] is True
    assert details["reversible"] is False
    assert details["platforms"] == ["desktop"]


def test_safe_task_plan_respects_adaptive_maximum_step_budget():
    runtime = FakeRuntime()
    plan = {
        "goal": "Set volume and create alarm",
        "steps": [
            {"step_id": "volume", "title": "Set volume",
             "capability": "device.volume.set", "target_platform": "android",
             "arguments": {"volume": 30}, "depends_on": [],
             "expected_outcome": "Volume is set to 30 percent"},
            {"step_id": "alarm", "title": "Create alarm",
             "capability": "device.alarm.create", "target_platform": "android",
             "arguments": {"hour": 8, "minute": 0}, "depends_on": ["volume"],
             "expected_outcome": "Alarm exists at 8 AM"},
        ],
    }
    paired_devices = [{
        "device_id": "phone-1", "platform": "android", "status": "online",
        "capabilities": ["device.volume.set", "device.alarm.create"],
    }]
    assert _safe_task_plan(plan, "Set volume and create alarm", runtime,
                           paired_devices=paired_devices, max_steps=1) is None
    assert _safe_task_plan(plan, "Set volume and create alarm", runtime,
                           paired_devices=paired_devices, max_steps=2) is not None
    assert _safe_task_plan(plan, "Set volume and create alarm", runtime,
                           paired_devices=paired_devices, max_steps=True) is None
