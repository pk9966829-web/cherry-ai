from desktop.plan_guard import insert_observation_barriers


def _step(step_id, capability, depends):
    return {
        "step_id": step_id,
        "capability": capability,
        "target_platform": "desktop",
        "title": capability,
        "arguments": {"x": 1, "y": 2, "button": "left"} if capability == "device.mouse.click" else {},
        "depends_on": depends,
        "expected_outcome": "done",
    }


def test_click_gets_a_look_first():
    steps = insert_observation_barriers([_step("click-1", "device.mouse.click", [])])
    assert [step["capability"] for step in steps] == ["screen.observe", "device.mouse.click"]
    assert steps[1]["depends_on"] == ["observe-barrier-1"]


def test_short_plan_is_unchanged():
    steps = [_step("keys", "device.keyboard.shortcut", [])]
    assert insert_observation_barriers(steps)[0]["step_id"] == "keys"


def test_fourth_input_gets_a_barrier():
    steps = [_step(f"k{i}", "device.keyboard.shortcut", [] if i == 1 else [f"k{i-1}"]) for i in range(1, 5)]
    result = insert_observation_barriers(steps)
    assert result[3]["capability"] == "screen.observe"
    assert [step["capability"] for step in result].count("device.keyboard.shortcut") == 4
