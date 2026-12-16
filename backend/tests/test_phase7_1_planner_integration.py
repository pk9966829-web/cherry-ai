import planner
import json
from agent_runtime import CAPABILITIES
from goal_planner_contract import GoalPlanValidationError, validate_goal_plan


class FakeRuntime:
    def __init__(self):
        self.created = None

    def list_capabilities(self):
        return [{"name": "device.volume.set", **CAPABILITIES["device.volume.set"]}]

    def create_task(self, **kwargs):
        self.created = kwargs
        return {"task_id": "task-test", "state": "planned", **kwargs}


def model_payload(intent="actionable"):
    base = {"goal": "Set phone volume to 60 percent", "intent": intent, "steps": []}
    decomposition = None
    if intent == "actionable":
        action = {
            "step_id": "volume-1", "title": "Set media volume",
            "capability": "device.volume.set", "target_platform": "android",
            "arguments": {"volume": 60},
        }
        base["steps"] = [action]
        decomposition = {
            "goal": base["goal"], "intent": "actionable",
            "steps": [{**action, "depends_on": [], "expected_outcome": "Phone media volume is set to 60 percent"}],
        }
    elif intent == "clarification_required":
        base["clarification"] = "Which phone should I use?"
    return {"plan": base, "decomposition": decomposition}


def paired():
    return [{"device_id": "phone-a", "user_id": "user-a", "platform": "android",
             "status": "paired", "capabilities": ["device.volume.set"]}]


def test_planner_integration_queues_only_after_phase72_and_runtime_validation(monkeypatch):
    monkeypatch.setattr(planner, "_call_model", lambda _request: model_payload())
    runtime = FakeRuntime()
    result = planner.plan_from_nl("Set phone volume to 60 percent", runtime, paired(), user_id="user-a")
    assert result.task["task_id"] == "task-test"
    assert result.intent == "actionable"
    assert result.decomposition.steps[0].expected_outcome.startswith("Phone media volume")
    assert runtime.created["owner_user_id"] == "user-a"
    assert [step["step_id"] for step in runtime.created["steps"]] == ["volume-1"]
    assert runtime.created["steps"][0]["depends_on"] == []
    assert runtime.created["steps"][0]["expected_outcome"].startswith("Phone media volume")


def test_decomposition_must_match_phase71_actions(monkeypatch):
    output = model_payload()
    output["decomposition"]["steps"][0]["arguments"] = {"volume": 100}
    monkeypatch.setattr(planner, "_call_model", lambda _request: output)
    runtime = FakeRuntime()
    result = planner.plan_from_nl("Set phone volume to 60 percent", runtime, paired(), user_id="user-a")
    assert result.task is None
    assert "changed a Phase 7.1" in result.error
    assert runtime.created is None


def test_missing_decomposition_never_queues_action(monkeypatch):
    output = model_payload()
    output["decomposition"] = None
    monkeypatch.setattr(planner, "_call_model", lambda _request: output)
    runtime = FakeRuntime()
    result = planner.plan_from_nl("Set phone volume to 60 percent", runtime, paired(), user_id="user-a")
    assert result.task is None
    assert "decomposition validation failed" in result.error.lower()
    assert runtime.created is None


def test_informational_intent_does_not_create_runtime_task(monkeypatch):
    monkeypatch.setattr(planner, "_call_model", lambda _request: model_payload("informational"))
    runtime = FakeRuntime()
    result = planner.plan_from_nl("Explain volume controls", runtime, paired(), user_id="user-a")
    assert result.task is None
    assert result.intent == "informational"
    assert runtime.created is None


def test_clarification_intent_returns_question_without_task(monkeypatch):
    monkeypatch.setattr(planner, "_call_model", lambda _request: model_payload("clarification_required"))
    runtime = FakeRuntime()
    result = planner.plan_from_nl("Set volume on my phone", runtime, paired(), user_id="user-a")
    assert result.task is None
    assert result.clarification == "Which phone should I use?"
    assert runtime.created is None


def test_rejects_unsupported_intent_and_does_not_queue(monkeypatch):
    output = {"plan": {"goal": "Do task", "intent": "arbitrary", "steps": []}, "decomposition": None}
    monkeypatch.setattr(planner, "_call_model", lambda _request: output)
    runtime = FakeRuntime()
    result = planner.plan_from_nl("Do task", runtime, paired(), user_id="user-a")
    assert result.task is None
    assert "validation failed" in result.error
    assert runtime.created is None


def test_actionable_request_rejected_when_device_scope_does_not_match(monkeypatch):
    monkeypatch.setattr(planner, "_call_model", lambda _request: model_payload())
    runtime = FakeRuntime()
    result = planner.plan_from_nl("Set phone volume to 60 percent", runtime, paired(), user_id="other-user")
    assert result.task is None
    assert runtime.created is None


def test_scheduled_at_requires_timezone():
    payload = model_payload()["plan"]
    payload["scheduled_at"] = "2026-12-06T09:00:00"
    try:
        validate_goal_plan(payload)
    except GoalPlanValidationError as exc:
        assert "timezone" in str(exc)
    else:
        raise AssertionError("naive schedule must be rejected")


def test_scheduled_at_accepts_timezone_aware_iso8601():
    payload = model_payload()["plan"]
    payload["scheduled_at"] = "2026-12-06T09:00:00+05:30"
    result = validate_goal_plan(payload)
    assert result.scheduled_at == "2026-12-06T09:00:00+05:30"


def test_unexpected_top_level_model_fields_are_rejected(monkeypatch):
    output = model_payload()
    output["runtime_override"] = {"approved": True}
    monkeypatch.setattr(planner, "_call_model", lambda _request: output)
    runtime = FakeRuntime()
    result = planner.plan_from_nl("Set phone volume to 60 percent", runtime, paired(), user_id="user-a")
    assert result.task is None
    assert "exactly plan and decomposition" in result.error
    assert runtime.created is None


def test_multi_step_decomposition_reaches_runtime_in_declared_order(monkeypatch):
    output = model_payload()
    first = output["plan"]["steps"][0]
    second = {
        "step_id": "volume-verify", "title": "Recheck requested volume",
        "capability": "device.volume.set", "target_platform": "android",
        "arguments": {"volume": 60},
    }
    output["plan"]["steps"].append(second)
    output["decomposition"]["steps"].append({
        **second, "depends_on": [first["step_id"]],
        "expected_outcome": "The requested volume setting has been applied",
    })
    monkeypatch.setattr(planner, "_call_model", lambda _request: output)
    runtime = FakeRuntime()
    result = planner.plan_from_nl("Set phone volume to 60 percent", runtime, paired(), user_id="user-a")
    assert result.task is not None
    assert result.decomposition.steps[1].depends_on == ("volume-1",)
    assert [step["step_id"] for step in runtime.created["steps"]] == ["volume-1", "volume-verify"]


def test_planner_provider_failover_uses_next_configured_endpoint(monkeypatch):
    from types import SimpleNamespace
    import openai

    providers = [
        {"name": "primary", "api_key": "primary-key", "base_url": "https://primary.invalid/v1", "model": "primary-model"},
        {"name": "fallback", "api_key": "fallback-key", "base_url": "https://fallback.invalid/v1", "model": "fallback-model"},
    ]
    monkeypatch.setattr(planner, "_provider_candidates", lambda: providers)

    class FakeClient:
        def __init__(self, *, api_key, base_url, timeout, max_retries):
            self.base_url = base_url
            assert timeout == 25
            assert max_retries == 0

            def create(**kwargs):
                if self.base_url == providers[0]["base_url"]:
                    raise RuntimeError("primary provider unavailable")
                assert kwargs["model"] == "fallback-model"
                return SimpleNamespace(choices=[SimpleNamespace(
                    message=SimpleNamespace(content=json.dumps(model_payload()))
                )])

            self.chat = SimpleNamespace(completions=SimpleNamespace(create=create))

    monkeypatch.setattr(openai, "OpenAI", FakeClient)
    result = planner._call_model("Set phone volume to 60 percent")
    assert result == model_payload()


def test_planner_provider_failover_skips_malformed_primary_response(monkeypatch):
    from types import SimpleNamespace
    import openai

    providers = [
        {"name": "primary", "api_key": "primary-key", "base_url": "https://primary.invalid/v1", "model": "primary-model"},
        {"name": "fallback", "api_key": "fallback-key", "base_url": "https://fallback.invalid/v1", "model": "fallback-model"},
    ]
    monkeypatch.setattr(planner, "_provider_candidates", lambda: providers)

    class FakeClient:
        def __init__(self, *, api_key, base_url, timeout, max_retries):
            self.base_url = base_url
            def create(**kwargs):
                content = "not-json" if self.base_url == providers[0]["base_url"] else json.dumps(model_payload())
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=create))

    monkeypatch.setattr(openai, "OpenAI", FakeClient)
    assert planner._call_model("Set phone volume to 60 percent") == model_payload()


def test_planner_provider_failover_returns_none_when_all_providers_fail(monkeypatch):
    import openai

    providers = [
        {"name": "primary", "api_key": "primary-key", "base_url": "https://primary.invalid/v1", "model": "primary-model"},
        {"name": "fallback", "api_key": "fallback-key", "base_url": "https://fallback.invalid/v1", "model": "fallback-model"},
    ]
    attempted = []
    monkeypatch.setattr(planner, "_provider_candidates", lambda: providers)

    class FakeClient:
        def __init__(self, *, api_key, base_url, timeout, max_retries):
            attempted.append(base_url)
            self.chat = type("Chat", (), {"completions": type("Completions", (), {
                "create": lambda self, **kwargs: (_ for _ in ()).throw(RuntimeError("provider unavailable"))
            })()})()

    monkeypatch.setattr(openai, "OpenAI", FakeClient)
    assert planner._call_model("Set phone volume to 60 percent") is None
    assert attempted == [provider["base_url"] for provider in providers]



def test_planner_prompt_matches_enforced_mouse_click_bounds():
    prompt = planner._system_prompt()
    assert "mouse click coordinates bounded 0..20000" in prompt
    assert "mouse coordinates bounded 0..32767" not in prompt
