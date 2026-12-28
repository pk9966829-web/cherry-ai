from __future__ import annotations

from agent_runtime import AgentRuntime


def test_task_audit_trail_records_lifecycle_without_sensitive_arguments(tmp_path):
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    secret_phrase = "private phrase not for audit retention"
    task = runtime.create_task(
        goal="Verify the requested private screen phrase",
        owner_user_id="account-1",
        origin_device_id="phone-1",
        steps=[{
            "step_id": "verify",
            "title": "Verify exact visible phrase",
            "capability": "screen.verify_text",
            "target_platform": "desktop",
            "arguments": {"expected_text": secret_phrase, "minimum_confidence": 70},
        }],
    )

    runtime.approve_step(task["task_id"], "verify")
    claimed = runtime.claim_next_step(
        task["task_id"], "desktop-1", "desktop", {"screen.verify_text"}
    )
    assert claimed is not None
    runtime.record_step_result(
        task["task_id"], "verify", "desktop-1",
        success=True, verified=True,
        receipt={"verification": {"verified": True, "method": "exact_ocr_phrase"}},
    )

    final = runtime.get_task(task["task_id"])
    events = final["audit_events"]
    event_types = [event["event_type"] for event in events]
    assert event_types == [
        "task_created",
        "step_planned",
        "step_approved",
        "step_claimed",
        "step_result_recorded",
    ]
    assert events[0]["actor_device_id"] == "phone-1"
    assert events[3]["actor_device_id"] == "desktop-1"
    assert events[3]["metadata"]["capability"] == "screen.verify_text"
    assert events[4]["metadata"]["outcome"] == "verified"
    assert secret_phrase not in repr(events)
    assert "expected_text" not in repr(events)


def test_task_audit_trail_is_bounded_to_latest_100_events(tmp_path):
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    task = runtime.create_task(
        goal="Audit retention bounds",
        owner_user_id="account-1",
        origin_device_id="phone-1",
        steps=[{
            "step_id": "launch",
            "title": "Launch application",
            "capability": "device.app.launch",
            "target_platform": "desktop",
            "arguments": {"app": "notepad"},
        }],
    )

    with runtime._connect() as db:
        for index in range(105):
            runtime._record_audit_event(
                db,
                task["task_id"],
                "test_event",
                metadata={"state": str(index)},
            )

    events = runtime.get_task(task["task_id"])["audit_events"]
    assert len(events) == 100
    assert events[-1]["metadata"]["state"] == "104"
    assert events[0]["metadata"]["state"] == "5"
