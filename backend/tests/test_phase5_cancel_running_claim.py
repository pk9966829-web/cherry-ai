from __future__ import annotations

import pytest

from agent_runtime import AgentRuntime, AgentRuntimeError


def _record_step_result(runtime, task_id, step_id, device_id, *args, **kwargs):
    """Supply the active claim generation for legacy behavior-focused test calls."""
    if "claim_attempt" not in kwargs:
        step = next(
            item for item in runtime.get_task(task_id)["steps"]
            if item["step_id"] == step_id
        )
        kwargs["claim_attempt"] = step["attempt_count"]
    return runtime.record_step_result(task_id, step_id, device_id, *args, **kwargs)


def test_cancel_invalidates_running_claim_and_rejects_late_receipt(tmp_path):
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    task = runtime.create_task(
        goal="Cancel while desktop action is running",
        owner_user_id="account-1",
        origin_device_id="phone-1",
        steps=[{
            "step_id": "launch",
            "title": "Launch Notepad",
            "capability": "device.app.launch",
            "target_platform": "desktop",
            "arguments": {"app": "notepad"},
        }],
    )
    runtime.approve_step(task["task_id"], "launch")
    claim = runtime.claim_next_step(
        task["task_id"], "desktop-worker", "desktop", {"device.app.launch"}
    )
    assert claim and claim["state"] == "running"

    cancelled = runtime.cancel_task(task["task_id"])
    assert cancelled["state"] == "cancelled"
    assert cancelled["steps"][0]["state"] == "failed"
    assert "outcome may be unknown" in cancelled["steps"][0]["error"]
    assert cancelled["summary"]["running"] == 0
    assert cancelled["summary"]["failed"] == 1
    assert any(
        event["event_type"] == "step_interrupted_by_cancellation"
        for event in cancelled["audit_events"]
    )

    with pytest.raises(AgentRuntimeError, match="Terminal tasks cannot accept execution results"):
        _record_step_result(runtime,
            task["task_id"], "launch", "desktop-worker",
            success=True, verified=True,
            receipt={"verification": {"verified": True, "method": "process_presence"}},
        )
