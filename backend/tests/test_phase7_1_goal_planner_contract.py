import pytest
from goal_planner_contract import GoalPlanValidationError, validate_goal_plan

def valid():
    return {"goal":"Open Calculator","intent":"actionable","steps":[{"step_id":"s1","title":"Launch Calculator","capability":"device.app.launch","target_platform":"windows","arguments":{"app":"calculator"}}]}

def test_valid_actionable_plan_normalizes():
    result = validate_goal_plan(valid())
    assert result.intent == "actionable"
    assert result.steps[0].arguments == {"app":"calculator"}

def test_information_intent_has_no_steps():
    result = validate_goal_plan({"goal":"Explain photosynthesis","intent":"informational","steps":[]})
    assert result.steps == ()

def test_clarification_intent_requires_prompt():
    result = validate_goal_plan({"goal":"Send message","intent":"clarification_required","steps":[],"clarification":"Who is the recipient?"})
    assert result.clarification == "Who is the recipient?"

@pytest.mark.parametrize("change", [
    lambda p: p.update(intent="unknown"),
    lambda p: p.update(extra="no"),
    lambda p: p.update(steps=[]),
    lambda p: p["steps"][0].update(step_id=""),
    lambda p: p["steps"][0].update(arguments=[]),
])
def test_invalid_actionable_plans_rejected(change):
    payload = valid()
    change(payload)
    with pytest.raises(GoalPlanValidationError):
        validate_goal_plan(payload)

def test_duplicate_ids_rejected():
    payload = valid()
    payload["steps"].append(dict(payload["steps"][0]))
    with pytest.raises(GoalPlanValidationError, match="unique"):
        validate_goal_plan(payload)

def test_non_actionable_steps_rejected():
    payload = valid()
    payload["intent"] = "informational"
    with pytest.raises(GoalPlanValidationError, match="non-actionable"):
        validate_goal_plan(payload)

def test_goal_length_is_bounded():
    with pytest.raises(GoalPlanValidationError, match="at most"):
        validate_goal_plan({"goal":"x"*1201,"intent":"informational","steps":[]})
