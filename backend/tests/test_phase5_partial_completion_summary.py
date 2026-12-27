from __future__ import annotations

from agent_runtime import AgentRuntime


def _task(runtime: AgentRuntime):
    task = runtime.create_task(
        goal="Run three sequential actions with an evidence-backed outcome",
        owner_user_id="account-1",
        origin_device_id="phone-1",
        steps=[
            {
                "step_id": "launch",
                "title": "Launch the requested app",
                "capability": "device.app.launch",
                "target_platform": "desktop",
                "arguments": {"app": "notepad"},
            },
            {
                "step_id": "volume",
                "title": "Set the requested volume",
                "capability": "device.volume.set",
                "target_platform": "desktop",
                "arguments": {"percent": 30},
            },
            {
                "step_id": "alarm",
                "title": "Create the follow-up alarm",
                "capability": "device.alarm.create",
                "target_platform": "desktop",
                "arguments": {"time": "09:00"},
            },
        ],
    )
    runtime.approve_step(task["task_id"], "launch")
    return task


def _record_step_result(runtime, task_id, step_id, device_id, *args, **kwargs):
    """Supply the active claim generation for legacy behavior-focused test calls."""
    if "claim_attempt" not in kwargs:
        step = next(
            item for item in runtime.get_task(task_id)["steps"]
            if item["step_id"] == step_id
        )
        kwargs["claim_attempt"] = step["attempt_count"]
    return runtime.record_step_result(task_id, step_id, device_id, *args, **kwargs)


def test_failed_step_marks_downstream_unstarted_steps_skipped(tmp_path):
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    task = _task(runtime)

    claimed = runtime.claim_next_step(
        task["task_id"], "desktop-worker", "desktop", {"device.app.launch"}
    )
    assert claimed and claimed["step_id"] == "launch"
    _record_step_result(runtime,
        task["task_id"],
        "launch",
        "desktop-worker",
        success=False,
        verified=False,
        receipt={"verification": {"verified": False}},
        error="The application was not independently verified.",
    )

    failed = runtime.get_task(task["task_id"])
    assert failed["state"] == "failed"
    assert [step["state"] for step in failed["steps"]] == ["failed", "skipped", "skipped"]
    assert failed["progress"]["remaining"] == 0
    assert failed["summary"] == {
        "outcome": "failed",
        "total": 3,
        "completed": 0,
        "failed": 1,
        "skipped": 2,
        "unverified": 1,
        "awaiting_approval": 0,
        "awaiting_verification": 0,
        "running": 0,
        "pending": 0,
        "remaining": 0,
    }


def test_partial_completion_summary_preserves_completed_and_failed_evidence(tmp_path):
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    task = _task(runtime)

    first = runtime.claim_next_step(
        task["task_id"], "desktop-worker", "desktop", {"device.app.launch"}
    )
    assert first and first["step_id"] == "launch"
    _record_step_result(runtime,
        task["task_id"], "launch", "desktop-worker",
        success=True, verified=True,
        receipt={"verification": {"verified": True, "method": "process_presence"}},
    )

    second = runtime.claim_next_step(
        task["task_id"], "desktop-worker", "desktop", {"device.volume.set"}
    )
    assert second and second["step_id"] == "volume"
    _record_step_result(runtime,
        task["task_id"], "volume", "desktop-worker",
        success=False, verified=False,
        receipt={"verification": {"verified": False, "method": "volume_readback"}},
        error="Volume readback did not match the requested value.",
    )

    partial = runtime.get_task(task["task_id"])
    assert partial["state"] == "failed"
    assert [step["state"] for step in partial["steps"]] == ["completed", "failed", "skipped"]
    assert partial["summary"] == {
        "outcome": "partial_completion",
        "total": 3,
        "completed": 1,
        "failed": 1,
        "skipped": 1,
        "unverified": 1,
        "awaiting_approval": 0,
        "running": 0,
        "pending": 0,
        "remaining": 0,
    }
    assert partial["steps"][0]["receipt"]["verification"]["verified"] is True
    assert partial["steps"][1]["receipt"]["verification"]["verified"] is False
