import planner
from goal_planner_contract import GoalPlanValidationError, validate_goal_plan

class FakeRuntime:
    def __init__(self):
        self.created = None
    def list_capabilities(self):
        return [{"name":"device.volume.set","platforms":["android"]}]
    def create_task(self, **kwargs):
        self.created = kwargs
        return {"task_id":"task-test","state":"planned",**kwargs}

def model_payload(intent="actionable"):
    base = {"goal":"Set phone volume to 60 percent","intent":intent,"steps":[]}
    if intent == "actionable":
        base["steps"] = [{"step_id":"volume-1","title":"Set media volume","capability":"device.volume.set","target_platform":"android","arguments":{"volume":60}}]
    elif intent == "clarification_required":
        base["clarification"] = "Which phone should I use?"
    return {"plan":base}

def paired():
    return [{"device_id":"phone-a","user_id":"user-a","platform":"android","status":"paired","capabilities":["device.volume.set"]}]

def test_planner_integration_actionable_queues_only_after_safe_runtime_validation(monkeypatch):
    monkeypatch.setattr(planner,"_call_model",lambda _request:model_payload())
    runtime=FakeRuntime()
    result=planner.plan_from_nl("Set phone volume to 60 percent",runtime,paired(),user_id="user-a")
    assert result.task["task_id"]=="task-test"
    assert result.intent=="actionable"
    assert runtime.created["owner_user_id"]=="user-a"

def test_informational_intent_does_not_create_runtime_task(monkeypatch):
    monkeypatch.setattr(planner,"_call_model",lambda _request:model_payload("informational"))
    runtime=FakeRuntime()
    result=planner.plan_from_nl("Explain volume controls",runtime,paired(),user_id="user-a")
    assert result.task is None
    assert result.intent=="informational"
    assert runtime.created is None

def test_clarification_intent_returns_question_without_task(monkeypatch):
    monkeypatch.setattr(planner,"_call_model",lambda _request:model_payload("clarification_required"))
    runtime=FakeRuntime()
    result=planner.plan_from_nl("Set volume on my phone",runtime,paired(),user_id="user-a")
    assert result.task is None
    assert result.clarification=="Which phone should I use?"
    assert runtime.created is None

def test_rejects_unsupported_intent_and_does_not_queue(monkeypatch):
    output={"plan":{"goal":"Do task","intent":"arbitrary","steps":[]}}
    monkeypatch.setattr(planner,"_call_model",lambda _request:output)
    runtime=FakeRuntime()
    result=planner.plan_from_nl("Do task",runtime,paired(),user_id="user-a")
    assert result.task is None
    assert "validation failed" in result.error
    assert runtime.created is None

def test_actionable_request_rejected_when_device_scope_does_not_match(monkeypatch):
    monkeypatch.setattr(planner,"_call_model",lambda _request:model_payload())
    runtime=FakeRuntime()
    result=planner.plan_from_nl("Set phone volume to 60 percent",runtime,paired(),user_id="other-user")
    assert result.task is None
    assert runtime.created is None

def test_scheduled_at_requires_timezone():
    payload=model_payload()["plan"]
    payload["scheduled_at"]="2026-12-06T09:00:00"
    try:
        validate_goal_plan(payload)
    except GoalPlanValidationError as exc:
        assert "timezone" in str(exc)
    else:
        raise AssertionError("naive schedule must be rejected")

def test_scheduled_at_accepts_timezone_aware_iso8601():
    payload=model_payload()["plan"]
    payload["scheduled_at"]="2026-12-06T09:00:00+05:30"
    result=validate_goal_plan(payload)
    assert result.scheduled_at=="2026-12-06T09:00:00+05:30"
