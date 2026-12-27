"""Phase 7.3 dependency-aware execution and step sequencing tests."""
import sqlite3

import pytest

from agent_runtime import AgentRuntime, AgentRuntimeError


def _step(step_id, capability, platform, depends_on=None):
    args = {"volume": 45} if capability == "device.volume.set" else (
        {"app": "calculator"} if capability == "device.app.launch" else
        {"hour": 8, "minute": 30}
    )
    return {
        "step_id": step_id,
        "capability": capability,
        "target_platform": platform,
        "title": f"Run {step_id}",
        "arguments": args,
        "depends_on": list(depends_on or []),
        "expected_outcome": f"{step_id} has completed its requested action",
    }


def _runtime(tmp_path):
    return AgentRuntime(tmp_path / "phase7_3.db")


def _record_step_result(runtime, task_id, step_id, device_id, *args, **kwargs):
    """Supply the active claim generation for legacy behavior-focused test calls."""
    if "claim_attempt" not in kwargs:
        step = next(
            item for item in runtime.get_task(task_id)["steps"]
            if item["step_id"] == step_id
        )
        kwargs["claim_attempt"] = step["attempt_count"]
    return runtime.record_step_result(task_id, step_id, device_id, *args, **kwargs)


def test_dependencies_and_expected_outcomes_are_persisted(tmp_path):
    runtime = _runtime(tmp_path)
    task = runtime.create_task(
        "Set volume before creating alarm",
        [
            _step("volume", "device.volume.set", "android"),
            _step("alarm", "device.alarm.create", "android", ["volume"]),
        ],
    )
    alarm = next(item for item in task["steps"] if item["step_id"] == "alarm")
    assert alarm["depends_on"] == ["volume"]
    assert alarm["expected_outcome"].startswith("alarm has completed")
    assert alarm["blocked_by"] == ["volume"]
    assert alarm["dependencies_satisfied"] is False


def test_dependent_step_waits_for_successful_predecessor_receipt(tmp_path):
    runtime = _runtime(tmp_path)
    task = runtime.create_task(
        "Set volume then create alarm",
        [
            _step("volume", "device.volume.set", "android"),
            _step("alarm", "device.alarm.create", "android", ["volume"]),
        ],
    )
    assert runtime.claim_next_step(task["task_id"], "phone", "android", {"device.alarm.create"}) is None

    first = runtime.claim_next_step(task["task_id"], "phone", "android", {"device.volume.set"})
    assert first["step_id"] == "volume"
    _record_step_result(runtime,
        task["task_id"], "volume", "phone", True, False,
        {"executor_accepted": True},
    )

    second = runtime.claim_next_step(task["task_id"], "phone", "android", {"device.alarm.create"})
    assert second["step_id"] == "alarm"


def test_independent_step_can_run_on_its_own_device_without_waiting(tmp_path):
    runtime = _runtime(tmp_path)
    task = runtime.create_task(
        "Launch desktop calculator and set phone volume",
        [
            _step("desktop", "device.app.launch", "desktop"),
            _step("phone", "device.volume.set", "android"),
        ],
    )
    phone_step = runtime.claim_next_step(task["task_id"], "phone-a", "android", {"device.volume.set"})
    assert phone_step["step_id"] == "phone"
    assert runtime.get_task(task["task_id"])["state"] == "running"
    runtime.approve_step(task["task_id"], "desktop")
    desktop_step = runtime.claim_next_step(task["task_id"], "pc-a", "desktop", {"device.app.launch"})
    assert desktop_step["step_id"] == "desktop"


def test_failure_skips_only_dependency_descendants_and_keeps_independent_work_runnable(tmp_path):
    runtime = _runtime(tmp_path)
    task = runtime.create_task(
        "Set volume, then create alarm, and launch calculator independently",
        [
            _step("volume", "device.volume.set", "android"),
            _step("alarm", "device.alarm.create", "android", ["volume"]),
            _step("calculator", "device.app.launch", "desktop"),
        ],
    )
    first = runtime.claim_next_step(task["task_id"], "phone", "android", {"device.volume.set"})
    assert first["step_id"] == "volume"
    _record_step_result(runtime,
        task["task_id"], "volume", "phone", False, False, {},
        "The phone rejected the volume action.",
    )

    after_failure = runtime.get_task(task["task_id"])
    states = {item["step_id"]: item["state"] for item in after_failure["steps"]}
    assert states == {"volume": "failed", "alarm": "skipped", "calculator": "awaiting_approval"}
    assert after_failure["state"] == "awaiting_approval"

    runtime.approve_step(task["task_id"], "calculator")
    independent = runtime.claim_next_step(task["task_id"], "pc", "desktop", {"device.app.launch"})
    assert independent["step_id"] == "calculator"
    _record_step_result(runtime,
        task["task_id"], "calculator", "pc", True, False,
        {"executor_accepted": True},
    )
    final = runtime.get_task(task["task_id"])
    assert final["state"] == "failed"
    assert final["summary"]["completed"] == 1
    assert final["summary"]["skipped"] == 1


@pytest.mark.parametrize("steps", [
    [
        _step("first", "device.volume.set", "android", ["second"]),
        _step("second", "device.alarm.create", "android"),
    ],
    [
        _step("first", "device.volume.set", "android"),
        _step("second", "device.alarm.create", "android", ["missing"]),
    ],
    [
        _step("first", "device.volume.set", "android"),
        _step("second", "device.alarm.create", "android", ["first", "first"]),
    ],
])
def test_unknown_forward_and_duplicate_dependencies_are_rejected(tmp_path, steps):
    runtime = _runtime(tmp_path)
    with pytest.raises(AgentRuntimeError, match="dependencies"):
        runtime.create_task("Invalid dependency graph", steps)


def test_more_than_five_dependencies_are_rejected(tmp_path):
    runtime = _runtime(tmp_path)
    steps = [_step(f"s{i}", "device.volume.set", "android") for i in range(6)]
    steps.append(_step("last", "device.alarm.create", "android", [f"s{i}" for i in range(6)]))
    with pytest.raises(AgentRuntimeError, match="dependencies"):
        runtime.create_task("Too many dependencies", steps)


def test_approval_for_dependent_high_risk_step_waits_for_predecessor_receipt(tmp_path):
    runtime = _runtime(tmp_path)
    risky = {
        "step_id": "click",
        "capability": "device.ui.click_element",
        "target_platform": "desktop",
        "title": "Click approved control",
        "arguments": {"element_id": "a" * 20},
        "depends_on": ["launch"],
        "expected_outcome": "The selected control is activated",
    }
    task = runtime.create_task(
        "Launch calculator then click its approved control",
        [
            _step("launch", "device.app.launch", "desktop"),
            risky,
        ],
    )
    with pytest.raises(AgentRuntimeError, match="dependencies"):
        runtime.approve_step(task["task_id"], "click")

    runtime.approve_step(task["task_id"], "launch")
    first = runtime.claim_next_step(task["task_id"], "pc", "desktop", {"device.app.launch"})
    assert first["step_id"] == "launch"
    _record_step_result(runtime,
        task["task_id"], "launch", "pc", True, False,
        {"executor_accepted": True},
    )
    approved = runtime.approve_step(task["task_id"], "click")
    click = next(item for item in approved["steps"] if item["step_id"] == "click")
    assert click["state"] == "ready"


def test_failure_propagates_transitively_but_not_to_independent_steps(tmp_path):
    runtime = _runtime(tmp_path)
    task = runtime.create_task(
        "Execute a dependency chain and independent action",
        [
            _step("first", "device.volume.set", "android"),
            _step("second", "device.alarm.create", "android", ["first"]),
            _step("third", "device.volume.set", "android", ["second"]),
            _step("independent", "device.app.launch", "desktop"),
        ],
    )
    first = runtime.claim_next_step(task["task_id"], "phone", "android", {"device.volume.set"})
    assert first["step_id"] == "first"
    _record_step_result(runtime,
        task["task_id"], "first", "phone", False, False, {},
        "Predecessor failed.",
    )
    states = {item["step_id"]: item["state"] for item in runtime.get_task(task["task_id"])["steps"]}
    assert states == {
        "first": "failed",
        "second": "skipped",
        "third": "skipped",
        "independent": "awaiting_approval",
    }


def test_legacy_tasks_migrate_to_sequential_dependencies(tmp_path):
    database = tmp_path / "legacy.db"
    runtime = AgentRuntime(database)
    task = runtime.create_task(
        "Legacy sequential task",
        [
            _step("first", "device.volume.set", "android"),
            _step("second", "device.alarm.create", "android"),
        ],
    )
    with sqlite3.connect(database) as db:
        db.execute("ALTER TABLE agent_steps DROP COLUMN dependencies_json")
        db.execute("ALTER TABLE agent_steps DROP COLUMN expected_outcome")

    migrated = AgentRuntime(database)
    restored = migrated.get_task(task["task_id"])
    by_id = {item["step_id"]: item for item in restored["steps"]}
    assert by_id["first"]["depends_on"] == []
    assert by_id["second"]["depends_on"] == ["first"]
    assert migrated.claim_next_step(
        task["task_id"], "phone", "android", {"device.alarm.create"}
    ) is None


def test_legacy_new_task_payload_without_dependency_fields_stays_sequential(tmp_path):
    runtime = _runtime(tmp_path)
    task = runtime.create_task(
        "Legacy ordered payload",
        [
            {
                "step_id": "first", "capability": "device.volume.set",
                "target_platform": "android", "title": "Set volume",
                "arguments": {"volume": 40},
            },
            {
                "step_id": "second", "capability": "device.alarm.create",
                "target_platform": "android", "title": "Create alarm",
                "arguments": {"hour": 7, "minute": 0},
            },
        ],
    )
    second = next(item for item in task["steps"] if item["step_id"] == "second")
    assert second["depends_on"] == ["first"]


def test_one_device_cannot_claim_two_parallel_steps_in_one_task(tmp_path):
    runtime = _runtime(tmp_path)
    task = runtime.create_task(
        "Perform two independent phone actions",
        [
            _step("volume", "device.volume.set", "android"),
            _step("alarm", "device.alarm.create", "android"),
        ],
    )
    first = runtime.claim_next_step(task["task_id"], "phone-a", "android", {"device.volume.set"})
    assert first["step_id"] == "volume"
    assert runtime.claim_next_step(
        task["task_id"], "phone-a", "android", {"device.alarm.create"}
    ) is None
    second = runtime.claim_next_step(
        task["task_id"], "phone-b", "android", {"device.alarm.create"}
    )
    assert second["step_id"] == "alarm"
