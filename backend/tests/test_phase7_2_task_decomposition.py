import pytest

from task_decomposition import DecompositionValidationError, decompose_goal_plan


def step(step_id, depends_on=None):
    return {
        "step_id": step_id,
        "title": f"Do {step_id}",
        "capability": "device.app.launch",
        "target_platform": "windows",
        "arguments": {"app": "calculator"},
        "depends_on": depends_on or [],
        "expected_outcome": f"{step_id} completed",
    }


def plan(steps=None):
    return {
        "goal": "Prepare a workflow",
        "intent": "actionable",
        "steps": steps if steps is not None else [step("one"), step("two", ["one"])],
    }


def test_decomposition_preserves_order_and_dependency_links():
    result = decompose_goal_plan(plan())
    assert [item.step_id for item in result.steps] == ["one", "two"]
    assert result.steps[1].depends_on == ("one",)
    assert result.steps[1].expected_outcome == "two completed"


def test_independent_steps_are_supported():
    result = decompose_goal_plan(plan([step("one"), step("two")]))
    assert result.steps[1].depends_on == ()


@pytest.mark.parametrize("steps", [
    [step("one"), step("two", ["unknown"])],
    [step("one", ["one"])],
    [step("one"), step("one")],
    [step("one"), step("two", ["two"])],
])
def test_unknown_self_or_duplicate_dependency_ids_rejected(steps):
    with pytest.raises(DecompositionValidationError):
        decompose_goal_plan(plan(steps))


def test_forward_dependency_rejected_to_preserve_topological_order():
    with pytest.raises(DecompositionValidationError, match="earlier"):
        decompose_goal_plan(plan([step("one", ["two"]), step("two")]))


def test_non_actionable_plan_cannot_be_decomposed():
    payload = plan()
    payload["intent"] = "informational"
    with pytest.raises(DecompositionValidationError, match="actionable"):
        decompose_goal_plan(payload)


def test_step_limit_enforced():
    with pytest.raises(DecompositionValidationError, match="limit"):
        decompose_goal_plan(plan([step(f"s{i}") for i in range(11)]))


def test_exact_step_fields_required():
    payload = plan()
    payload["steps"][0]["untrusted_extra"] = "ignored?"
    with pytest.raises(DecompositionValidationError, match="shape"):
        decompose_goal_plan(payload)


def test_arguments_must_be_mapping():
    payload = plan()
    payload["steps"][0]["arguments"] = ["not", "an", "object"]
    with pytest.raises(DecompositionValidationError, match="arguments"):
        decompose_goal_plan(payload)
