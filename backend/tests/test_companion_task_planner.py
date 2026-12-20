import json
from companion_brain import IMPLEMENTED_EXECUTORS, _provider_candidates, _safe_task_plan, _validate_plan_arguments
from agent_runtime import AgentRuntime, CAPABILITIES


class FakeRuntime:
    def __init__(self):
        self.created = None

    def list_capabilities(self):
        names = ("device.volume.set", "browser.search_products", "browser.research_public_web", "device.alarm.create")
        return [{"name": name, **CAPABILITIES[name]} for name in names]

    def create_task(self, **kwargs):
        self.created = kwargs
        return {"task_id": "task-1", "state": "planned", **kwargs}


def _record_step_result(runtime, task_id, step_id, device_id, *args, **kwargs):
    """Supply the active claim generation for legacy behavior-focused test calls."""
    if "claim_attempt" not in kwargs:
        step = next(
            item for item in runtime.get_task(task_id)["steps"]
            if item["step_id"] == step_id
        )
        kwargs["claim_attempt"] = step["attempt_count"]
    return runtime.record_step_result(task_id, step_id, device_id, *args, **kwargs)


def test_volume_plan_requires_bounded_integer():
    assert _validate_plan_arguments("device.volume.set", {"volume": 70})
    assert not _validate_plan_arguments("device.volume.set", {"volume": 101})
    assert not _validate_plan_arguments("device.volume.set", {"volume": "70"})
    assert not _validate_plan_arguments("device.volume.set", {"volume": True})
    assert not _validate_plan_arguments("device.volume.set", {"volume": 70, "extra": "ignored"})


def test_browser_plan_rejects_non_https_or_embedded_credentials():
    assert _validate_plan_arguments("browser.search_products", {"query": "body spray under 1000"})
    assert not _validate_plan_arguments("browser.search_products", {"query": ""})
    assert not _validate_plan_arguments("browser.search_products", {"query": "headphones", "url": "https://example.com"})
    assert not _validate_plan_arguments("browser.search_products", {"query": "headphones\n"})
    assert _validate_plan_arguments("device.browser.open_url", {"url": "https://example.com/path?q=1"})
    assert not _validate_plan_arguments("device.browser.open_url", {"url": "http://example.com"})
    assert not _validate_plan_arguments("device.browser.open_url", {"url": "https://user:pass@example.com"})
    assert not _validate_plan_arguments("device.browser.open_url", {"url": "https://localhost/admin"})
    assert not _validate_plan_arguments("device.browser.open_url", {"url": "https://printer.local/"})
    assert not _validate_plan_arguments("device.browser.open_url", {"url": "https://service.internal/"})
    assert not _validate_plan_arguments("device.browser.open_url", {"url": "https://127.0.0.1/admin"})
    assert not _validate_plan_arguments("device.browser.open_url", {"url": "https://192.168.1.10/"})
    assert not _validate_plan_arguments("device.browser.open_url", {"url": "https://10.0.0.1/"})
    assert not _validate_plan_arguments("device.browser.open_url", {"url": "https://0177.0.0.1/"})
    assert not _validate_plan_arguments("device.browser.open_url", {"url": "https://0x7f.0.0.1/"})
    assert not _validate_plan_arguments("device.browser.open_url", {"url": "https://example.123/"})
    assert not _validate_plan_arguments("device.browser.open_url", {"url": "https://example.com\\n@attacker.test/"})
    assert not _validate_plan_arguments("device.browser.open_url", {"url": "https://example.com", "command": "shutdown"})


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
    assert not _validate_plan_arguments("device.alarm.create", {"hour": 17, "minute": 0, "extra": 1})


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


def test_android_screen_observation_requires_the_explicit_accessibility_executor(tmp_path):
    details = CAPABILITIES["screen.observe"]
    assert "android" in details["platforms"]
    assert details["risk"] == "medium"
    assert details["requires_permission"] is True
    assert details["requires_approval"] is True
    assert "screen.observe" in IMPLEMENTED_EXECUTORS["android"]
    assert _validate_plan_arguments("screen.observe", {})
    assert not _validate_plan_arguments("screen.observe", {"include_editable_text": True})

    runtime = AgentRuntime(tmp_path / "android-screen-observation.db")
    plan = {
        "goal": "Read the current phone screen",
        "steps": [{
            "step_id": "observe-phone",
            "capability": "screen.observe",
            "target_platform": "android",
            "title": "Observe the current phone screen",
            "arguments": {},
            "depends_on": [],
            "expected_outcome": "A fresh, bounded accessibility snapshot is returned",
        }],
    }
    paired = [{
        "device_id": "phone-1", "platform": "android", "status": "paired",
        "capabilities": ["screen.observe"],
    }]
    accepted = _safe_task_plan(
        plan, "Read the current phone screen", runtime, paired, "phone-1"
    )
    assert accepted is not None
    assert accepted["steps"][0]["capability"] == "screen.observe"
    assert accepted["steps"][0]["target_platform"] == "android"


def test_planner_never_queues_capabilities_without_an_installed_executor():
    assert "phone.call" not in IMPLEMENTED_EXECUTORS["android"]
    assert "phone.whatsapp.quick_reply" not in IMPLEMENTED_EXECUTORS["android"]
    assert "email.send" not in IMPLEMENTED_EXECUTORS["desktop"]
    assert "commerce.order.place" not in IMPLEMENTED_EXECUTORS["browser"]


def test_android_app_launch_is_plannable_only_for_a_paired_android_executor():
    runtime = FakeRuntime()
    runtime.list_capabilities = lambda: [CAPABILITIES["device.android.app.launch"] | {
        "name": "device.android.app.launch",
    }]
    plan = {
        "goal": "Open Chrome on my phone",
        "steps": [{
            "step_id": "open-chrome",
            "capability": "device.android.app.launch",
            "target_platform": "android",
            "title": "Open Chrome",
            "arguments": {"app_label": "Chrome"},
            "depends_on": [],
            "expected_outcome": "Chrome opens on the phone",
        }],
    }
    phone = [{
        "device_id": "phone-1", "platform": "android", "status": "paired",
        "capabilities": ["device.android.app.launch"],
    }]
    accepted = _safe_task_plan(plan, "Open Chrome on my phone", runtime, phone, "phone-1")
    assert accepted is not None
    assert accepted["steps"][0]["arguments"] == {"app_label": "Chrome"}
    assert _safe_task_plan(plan, "Open Chrome on my phone", runtime, [], "phone-1") is None


def test_desktop_planner_allowlist_matches_real_executor_and_rejects_unimplemented_actions():
    expected = {
        "device.app.launch", "device.app.wait_foreground", "device.browser.open_url", "device.volume.set",
        "device.volume.action", "device.keyboard.shortcut", "device.keyboard.type_text",
        "device.mouse.click", "device.mouse.scroll", "device.files.list",
        "device.files.preview", "device.files.create_text", "screen.observe",
        "screen.capture_ocr", "screen.inspect_elements", "screen.inspect_context",
        "screen.verify_text", "screen.verify_control", "screen.verify_change",
        "device.ui.click_element", "device.ui.click_named_element",
    }
    assert IMPLEMENTED_EXECUTORS["desktop"] == expected

    runtime = FakeRuntime()
    runtime.list_capabilities = lambda: [
        {"name": "device.pc.shutdown", **CAPABILITIES["device.pc.shutdown"]}
    ]
    forged_device = [{
        "device_id": "pc-1", "platform": "desktop", "status": "paired",
        "capabilities": ["device.pc.shutdown"],
    }]
    unsupported_plan = {
        "goal": "Shut down the PC",
        "steps": [{
            "step_id": "shutdown", "capability": "device.pc.shutdown",
            "target_platform": "desktop", "title": "Shut down the PC",
            "arguments": {}, "depends_on": [],
            "expected_outcome": "The PC shuts down",
        }],
    }
    assert _safe_task_plan(
        unsupported_plan, "Shut down the PC", runtime, forged_device, "pc-1"
    ) is None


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
    _record_step_result(runtime,task["task_id"], claimed["step_id"], "phone-1",
                                False, False, {}, "Android denied the volume change.")
    failed = runtime.get_task(task["task_id"])
    assert failed["state"] == "failed"
    assert failed["error"] == "Android denied the volume change."
    assert failed["next_step"] is None


def test_desktop_app_launch_plan_is_allowlisted():
    assert _validate_plan_arguments("device.app.launch", {"app": "calculator"})
    assert _validate_plan_arguments("device.app.launch", {"app": "chrome"})
    assert _validate_plan_arguments("device.app.launch", {"app": "file explorer"})
    assert _validate_plan_arguments("device.app.launch", {"app": "task manager"})
    assert not _validate_plan_arguments("device.app.launch", {"app": "file-explorer"})
    assert not _validate_plan_arguments("device.app.launch", {"app": "paint"})
    assert not _validate_plan_arguments("device.app.launch", {"app": "word"})
    assert not _validate_plan_arguments("device.app.launch", {"app": "powershell"})
    assert not _validate_plan_arguments("device.app.launch", {"app": "C:/Windows/System32/cmd.exe"})
    assert not _validate_plan_arguments("device.app.launch", {"app": "chrome", "command": "shutdown"})


def test_mouse_click_rejects_unvalidated_extra_arguments_and_buttons():
    assert _validate_plan_arguments("device.mouse.click", {"x": 100, "y": 200})
    assert _validate_plan_arguments("device.mouse.click", {"x": 100, "y": 200, "button": "right"})
    assert not _validate_plan_arguments("device.mouse.click", {"x": 100, "y": 200, "button": "middle"})
    assert not _validate_plan_arguments("device.mouse.click", {"x": 100, "y": 200, "command": "delete"})
    assert not _validate_plan_arguments("device.mouse.click", {"x": 40000, "y": 200})


def test_desktop_volume_action_plans_match_supported_adapter_actions():
    assert _validate_plan_arguments("device.volume.action", {"action": "up"})
    assert _validate_plan_arguments("device.volume.action", {"action": "down"})
    assert not _validate_plan_arguments("device.volume.action", {"action": "mute"})
    assert not _validate_plan_arguments("device.volume.action", {"action": "unmute"})
    assert not _validate_plan_arguments("device.volume.action", {"action": "up", "command": "shutdown"})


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


def test_generic_ui_element_click_is_high_risk_and_approval_gated():
    details = CAPABILITIES["device.ui.click_element"]
    assert details["risk"] == "high"
    assert details["requires_permission"] is True
    assert details["requires_approval"] is True
    assert details["reversible"] is False
    assert details["platforms"] == ["desktop"]

def test_provider_chain_keeps_distinct_credentials_for_same_endpoint(monkeypatch):
    monkeypatch.setenv("VOSI_PROVIDER_CHAIN", "primary,fallback,duplicate")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    for name, key in (("PRIMARY", "key-one"), ("FALLBACK", "key-two"), ("DUPLICATE", "key-one")):
        monkeypatch.setenv(f"VOSI_{name}_API_KEY", key)
        monkeypatch.setenv(f"VOSI_{name}_BASE_URL", "https://provider.example/v1/")
        monkeypatch.setenv(f"VOSI_{name}_MODEL", "shared-model")

    providers = _provider_candidates()

    # Separate credentials may represent separate quotas/accounts and must remain
    # available as failover candidates; exact duplicate credentials are collapsed.
    assert [provider["api_key"] for provider in providers] == ["key-one", "key-two"]


def test_provider_chain_preserves_preferred_order_and_default_fallback(monkeypatch):
    monkeypatch.setenv("VOSI_PROVIDER_CHAIN", "secondary,primary")
    monkeypatch.setenv("VOSI_SECONDARY_API_KEY", "secondary-key")
    monkeypatch.setenv("VOSI_SECONDARY_BASE_URL", "https://secondary.example/v1")
    monkeypatch.setenv("VOSI_SECONDARY_MODEL", "secondary-model")
    monkeypatch.setenv("VOSI_PRIMARY_API_KEY", "primary-key")
    monkeypatch.setenv("VOSI_PRIMARY_BASE_URL", "https://primary.example/v1")
    monkeypatch.setenv("VOSI_PRIMARY_MODEL", "primary-model")
    monkeypatch.setenv("OPENAI_API_KEY", "default-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://default.example/v1")
    monkeypatch.setenv("VOSI_MODEL", "default-model")

    providers = _provider_candidates()

    assert [provider["name"] for provider in providers] == ["secondary", "primary", "default"]

def test_semantic_click_planner_keeps_android_and_windows_argument_contracts():
    runtime = FakeRuntime()
    runtime.list_capabilities = lambda: [{
        "name": "device.ui.click_named_element",
        **CAPABILITIES["device.ui.click_named_element"],
    }]
    android = [{
        "device_id": "phone-1", "platform": "android", "status": "paired",
        "capabilities": ["device.ui.click_named_element"],
    }]
    desktop = [{
        "device_id": "pc-1", "platform": "desktop", "status": "paired",
        "capabilities": ["device.ui.click_named_element"],
    }]

    def plan(platform, arguments):
        return {
            "goal": "Click the Save control",
            "steps": [{
                "step_id": "click-save",
                "capability": "device.ui.click_named_element",
                "target_platform": platform,
                "title": "Click Save",
                "arguments": arguments,
                "depends_on": [],
                "expected_outcome": "The requested control action is performed",
            }],
        }

    assert _safe_task_plan(
        plan("android", {"name": "Save"}), "Click Save", runtime, android, "phone-1"
    ) is not None
    assert _safe_task_plan(
        plan("android", {"name": "Save", "control_type": "Button"}),
        "Click Save", runtime, android, "phone-1"
    ) is None
    assert _safe_task_plan(
        plan("desktop", {"name": "Save", "control_type": "Button"}),
        "Click Save", runtime, desktop, "pc-1"
    ) is not None


def test_companion_plan_fails_closed_when_capability_policy_metadata_is_missing():
    runtime = FakeRuntime()
    runtime.list_capabilities = lambda: [{
        "name": "device.volume.set",
        "platforms": ["android", "desktop"],
        # Missing risk, permission and reversibility fields must not default safe.
    }]
    devices = [{
        "device_id": "phone-1", "platform": "android", "status": "paired",
        "capabilities": ["device.volume.set"],
    }]
    plan = {
        "goal": "Set phone volume to 70 percent",
        "steps": [{
            "step_id": "step-1", "capability": "device.volume.set",
            "target_platform": "android", "title": "Set media volume",
            "arguments": {"volume": 70}, "depends_on": [],
            "expected_outcome": "The phone volume is set to 70 percent",
        }],
    }
    assert _safe_task_plan(plan, "Set phone volume to 70 percent", runtime, devices, "phone-1") is None
    assert runtime.created is None


def test_companion_plan_uses_registered_high_risk_approval_policy():
    runtime = FakeRuntime()
    runtime.list_capabilities = lambda: [{
        "name": "device.volume.set", "platforms": ["android"],
        "risk": "high", "requires_permission": True,
        "requires_approval": False, "reversible": False,
    }]
    devices = [{
        "device_id": "phone-1", "platform": "android", "status": "paired",
        "capabilities": ["device.volume.set"],
    }]
    plan = {
        "goal": "Set phone volume to 70 percent",
        "steps": [{
            "step_id": "step-1", "capability": "device.volume.set",
            "target_platform": "android", "title": "Set media volume",
            "arguments": {"volume": 70}, "depends_on": [],
            "expected_outcome": "The phone volume is set to 70 percent",
        }],
    }
    assert _safe_task_plan(plan, "Set phone volume to 70 percent", runtime, devices, "phone-1") is None
    assert runtime.created is None


def test_companion_plan_ignores_malformed_registry_rows_without_crashing():
    runtime = FakeRuntime()
    runtime.list_capabilities = lambda: [
        None,
        {"platforms": ["android"]},
        {"name": "device.volume.set", **CAPABILITIES["device.volume.set"]},
    ]
    devices = [{
        "device_id": "phone-1", "platform": "android", "status": "paired",
        "capabilities": ["device.volume.set"],
    }]
    plan = {
        "goal": "Set phone volume to 70 percent",
        "steps": [{
            "step_id": "step-1", "capability": "device.volume.set",
            "target_platform": "android", "title": "Set media volume",
            "arguments": {"volume": 70}, "depends_on": [],
            "expected_outcome": "The phone volume is set to 70 percent",
        }],
    }
    result = _safe_task_plan(plan, "Set phone volume to 70 percent", runtime, devices, "phone-1")
    assert result is not None
    assert runtime.created is not None


def test_specialist_delegation_runs_independent_review_and_returns_accepted_analysis():
    from types import SimpleNamespace
    from companion_brain import _run_specialist_review

    outputs = [
        {"analysis": "Compare the available evidence.", "uncertainties": ["One source is dated."], "risks": []},
        {"accept": True, "issues": [], "summary": "Scope and uncertainty are appropriate."},
    ]

    class FakeCompletions:
        def create(self, **kwargs):
            payload = outputs.pop(0)
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))])

    client = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))
    result = _run_specialist_review(client, "test-model", "Research and compare sources", {
        "name": "researcher", "role": "Research specialist",
        "objective": "Compare reliable evidence.", "principles": ["Cite sources."],
    })
    assert result["status"] == "accepted"
    assert result["analysis"] == "Compare the available evidence."
    assert result["uncertainties"] == ["One source is dated."]
    assert not outputs


def test_specialist_delegation_rejected_by_reviewer_is_not_forwarded():
    from types import SimpleNamespace
    from companion_brain import _run_specialist_review

    outputs = [
        {"analysis": "Unsupported claim.", "uncertainties": [], "risks": []},
        {"accept": False, "issues": ["Claim lacks evidence."], "summary": "Reject unsupported claim."},
    ]

    class FakeCompletions:
        def create(self, **kwargs):
            payload = outputs.pop(0)
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))])

    client = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))
    result = _run_specialist_review(client, "test-model", "Research a claim", {
        "name": "researcher", "role": "Research specialist",
        "objective": "Assess evidence.", "principles": [],
    })
    assert result["status"] == "rejected"
    assert result["analysis"] == ""
    assert result["review_issues"] == ["Claim lacks evidence."]


def test_specialist_delegation_failure_falls_back_without_claiming_review():
    from companion_brain import _run_specialist_review

    class BrokenClient:
        class chat:
            class completions:
                @staticmethod
                def create(**kwargs):
                    raise TimeoutError("provider unavailable")

    result = _run_specialist_review(BrokenClient(), "test-model", "Debug code", {
        "name": "software_engineer", "role": "Software engineer",
        "objective": "Inspect code.", "principles": [],
    })
    assert result["status"] == "unavailable"
    assert result["reason"] == "TimeoutError"


def test_specialist_review_uses_a_distinct_configured_reviewer_provider():
    from types import SimpleNamespace
    from companion_brain import _run_specialist_review

    class FakeClient:
        def __init__(self, payload):
            self.payload = payload
            self.calls = []

            def create(**kwargs):
                self.calls.append(kwargs)
                return SimpleNamespace(choices=[SimpleNamespace(
                    message=SimpleNamespace(content=json.dumps(self.payload))
                )])

            self.chat = SimpleNamespace(completions=SimpleNamespace(create=create))

    specialist_client = FakeClient({
        "analysis": "The evidence supports a qualified conclusion.",
        "uncertainties": ["One source may be outdated."],
        "risks": [],
    })
    reviewer_client = FakeClient({
        "accept": True, "issues": [],
        "summary": "Independent provider agrees the analysis is appropriately qualified.",
    })

    result = _run_specialist_review(
        specialist_client, "specialist-model", "Research a technical question",
        {"name": "researcher", "role": "Research specialist",
         "objective": "Compare reliable evidence.", "principles": []},
        reviewer_client=reviewer_client,
        reviewer_model="review-model",
        reviewer_provider="secondary",
    )

    assert result["status"] == "accepted"
    assert result["reviewer_mode"] == "separate_endpoint"
    assert result["reviewer_provider"] == "secondary"
    assert result["reviewer_model"] == "review-model"
    assert specialist_client.calls[0]["model"] == "specialist-model"
    assert len(specialist_client.calls) == 1
    assert reviewer_client.calls[0]["model"] == "review-model"
    assert len(reviewer_client.calls) == 1


def test_specialist_review_discloses_same_provider_fallback():
    from types import SimpleNamespace
    from companion_brain import _run_specialist_review

    outputs = [
        {"analysis": "A bounded analysis.", "uncertainties": [], "risks": []},
        {"accept": True, "issues": [], "summary": "No material issues found."},
    ]

    class FakeCompletions:
        def create(self, **kwargs):
            payload = outputs.pop(0)
            return SimpleNamespace(choices=[SimpleNamespace(
                message=SimpleNamespace(content=json.dumps(payload))
            )])

    client = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))
    result = _run_specialist_review(client, "one-model", "Analyze this", {
        "name": "software_engineer", "role": "Engineer",
        "objective": "Review implementation.", "principles": [],
    })

    assert result["status"] == "accepted"
    assert result["reviewer_mode"] == "same_provider_fallback"
    assert result["reviewer_provider"] is None
    assert result["reviewer_model"] == "one-model"

 
def test_browser_plan_blocks_non_global_ip_ranges_and_numeric_host_aliases():
    for url in (
        "https://169.254.1.2/",
        "https://100.64.0.1/",
        "https://0.0.0.0/",
        "https://[::1]/",
        "https://[fc00::1]/",
        "https://0177.0.0.1/",
        "https://0x7f.0.0.1/",
        "https://example.123/",
    ):
        assert not _validate_plan_arguments("device.browser.open_url", {"url": url})
    assert _validate_plan_arguments(
        "device.browser.open_url", {"url": "https://example.com:8443/path"}
    )
