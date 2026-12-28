from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from agent_runtime import AgentRuntime, AgentRuntimeError


def _complete_sensitive_step(runtime: AgentRuntime, capability: str):
    task = runtime.create_task(
        goal="Test sensitive receipt retention",
        owner_user_id="user-1",
        origin_device_id="phone-1",
        steps=[{
            "step_id": "step-1",
            "title": "Approved sensitive observation",
            "capability": capability,
            "target_platform": "desktop",
            "arguments": {},
        }],
    )
    runtime.approve_step(task["task_id"], "step-1")
    claimed = runtime.claim_next_step(
        task["task_id"], "desktop-1", "desktop", {capability}
    )
    assert claimed is not None
    runtime.record_step_result(
        task["task_id"], "step-1", "desktop-1",
        True, True,
        {"evidence": "private screen or file data"},
    )
    return task["task_id"]


def test_sensitive_screen_and_file_receipts_are_redacted_after_one_hour(tmp_path):
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    for capability in ("screen.observe", "device.files.list", "device.files.preview", "device.keyboard.type_text"):
        task_id = _complete_sensitive_step(runtime, capability)
        with runtime._connect() as db:
            db.execute(
                "UPDATE agent_steps SET receipt_expires_at = ? WHERE task_id = ? AND step_id = ?",
                ("2000-01-01T00:00:00+00:00", task_id, "step-1"),
            )

        task = runtime.get_task(task_id)
        receipt = task["steps"][0]["receipt"]
        assert receipt["evidence_redacted"] is True
        assert "private screen or file data" not in repr(receipt)


def test_non_sensitive_execution_receipts_do_not_receive_sensitive_ttl(tmp_path):
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    task = runtime.create_task(
        goal="Open Notepad",
        owner_user_id="user-1",
        origin_device_id="phone-1",
        steps=[{
            "step_id": "step-1",
            "title": "Launch Notepad",
            "capability": "device.app.launch",
            "target_platform": "desktop",
            "arguments": {"app": "notepad"},
        }],
    )
    claimed = runtime.claim_next_step(
        task["task_id"], "desktop-1", "desktop", {"device.app.launch"}
    )
    assert claimed is not None
    runtime.record_step_result(
        task["task_id"], "step-1", "desktop-1",
        True, True, {"verification": {"method": "process_presence"}},
    )
    with runtime._connect() as db:
        row = db.execute(
            "SELECT receipt_expires_at FROM agent_steps WHERE task_id = ? AND step_id = ?",
            (task["task_id"], "step-1"),
        ).fetchone()
    assert row["receipt_expires_at"] is None


def test_sensitive_text_arguments_expire_and_are_redacted(tmp_path):
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    task = runtime.create_task(
        goal="Create project notes",
        owner_user_id="user-1",
        origin_device_id="phone-1",
        steps=[{
            "step_id": "step-create",
            "title": "Create approved Markdown file",
            "capability": "device.files.create_text",
            "target_platform": "desktop",
            "arguments": {
                "root": "documents",
                "relative_path": "notes.md",
                "content": "Private draft text",
            },
        }],
    )
    assert task["expires_at"] is not None
    expiry = datetime.fromisoformat(task["expires_at"])
    assert expiry <= datetime.now(timezone.utc) + timedelta(hours=1, seconds=2)
    assert task["steps"][0]["arguments"]["content"] == "Private draft text"
    with runtime._connect() as db:
        db.execute(
            "UPDATE agent_tasks SET expires_at = ? WHERE task_id = ?",
            ("2000-01-01T00:00:00+00:00", task["task_id"]),
        )

    expired = runtime.get_task(task["task_id"])
    assert expired["steps"][0]["arguments"] == {"evidence_redacted": True}


def test_sensitive_task_arguments_cannot_be_retained_beyond_one_hour(tmp_path):
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    with pytest.raises(AgentRuntimeError, match="expires_at"):
        runtime.create_task(
            goal="Create project notes",
            owner_user_id="user-1",
            origin_device_id="phone-1",
            expires_at=(datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(),
            steps=[{
                "step_id": "step-create",
                "title": "Create Markdown file",
                "capability": "device.files.create_text",
                "target_platform": "desktop",
                "arguments": {
                    "root": "documents",
                    "relative_path": "notes.md",
                    "content": "Private draft text",
                },
            }],
        )


def _approval_steps():
    return [
        {
            "step_id": "observe-screen",
            "title": "Inspect screen before action",
            "capability": "screen.inspect_context",
            "target_platform": "desktop",
            "arguments": {},
        },
        {
            "step_id": "step-click",
            "title": "Click the selected control",
            "capability": "device.mouse.click",
            "target_platform": "desktop",
            "depends_on": ["observe-screen"],
            "arguments": {
                "x": 100, "y": 100, "button": "left",
                "observation_session_id": "latest",
                "window_identity": "latest",
                "coordinate_space": "absolute_screen_pixels",
            },
        },
    ]


def _approval_task(runtime: AgentRuntime):
    return runtime.create_task(
        goal="Click the approved control",
        owner_user_id="user-1",
        origin_device_id="phone-1",
        steps=_approval_steps(),
    )


def test_approval_tasks_receive_a_default_fifteen_minute_expiry(tmp_path):
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    task = _approval_task(runtime)
    expiry = datetime.fromisoformat(task["expires_at"])
    remaining = expiry - datetime.now(timezone.utc)
    assert timedelta(minutes=14) < remaining <= timedelta(minutes=15)


def test_approval_task_expiry_cannot_be_extended(tmp_path):
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    with pytest.raises(AgentRuntimeError, match="expires_at"):
        runtime.create_task(
            goal="Click the approved control",
            owner_user_id="user-1",
            origin_device_id="phone-1",
            expires_at=(datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(),
            steps=_approval_steps(),
        )


def test_scheduled_approval_expiry_must_be_after_scheduled_start(tmp_path):
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    scheduled = datetime.now(timezone.utc) + timedelta(hours=2)
    expires = datetime.now(timezone.utc) + timedelta(hours=1)
    with pytest.raises(AgentRuntimeError, match="expires_at"):
        runtime.create_task(
            goal="Click later",
            owner_user_id="user-1",
            origin_device_id="phone-1",
            scheduled_at=scheduled.isoformat(),
            expires_at=expires.isoformat(),
            steps=_approval_steps(),
        )


def test_expired_approval_task_is_failed_and_pending_steps_invalidated(tmp_path):
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    task = _approval_task(runtime)
    with runtime._connect() as db:
        db.execute(
            "UPDATE agent_tasks SET expires_at = ? WHERE task_id = ?",
            ("2000-01-01T00:00:00+00:00", task["task_id"]),
        )

    expired = runtime.get_task(task["task_id"])
    assert expired["state"] == "failed"
    click_step = next(step for step in expired["steps"] if step["step_id"] == "step-click")
    assert click_step["state"] == "skipped"
    assert click_step["error"] == "Task expired before this step could start."


def test_expired_approval_cannot_be_approved_or_rejected(tmp_path):
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    for action in ("approve", "reject"):
        task = _approval_task(runtime)
        with runtime._connect() as db:
            db.execute(
                "UPDATE agent_tasks SET expires_at = ? WHERE task_id = ?",
                ("2000-01-01T00:00:00+00:00", task["task_id"]),
            )
        method = runtime.approve_step if action == "approve" else runtime.reject_step
        with pytest.raises(AgentRuntimeError, match="expired"):
            method(task["task_id"], "step-click")
        current = runtime.get_task(task["task_id"])
        assert current["state"] == "failed"
        click_step = next(step for step in current["steps"] if step["step_id"] == "step-click")
        assert click_step["state"] == "skipped"


def test_expired_running_task_discards_late_executor_result(tmp_path):
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    task = _approval_task(runtime)
    runtime.approve_step(task["task_id"], "observe-screen")
    observation_claim = runtime.claim_next_step(
        task["task_id"], "desktop-1", "desktop", {"screen.inspect_context"}
    )
    assert observation_claim is not None
    runtime.record_step_result(
        task["task_id"], "observe-screen", "desktop-1",
        True, True, {"observation_session_id": "latest"},
    )
    runtime.approve_step(task["task_id"], "step-click")
    claimed = runtime.claim_next_step(
        task["task_id"], "desktop-1", "desktop", {"device.mouse.click"}
    )
    assert claimed is not None
    with runtime._connect() as db:
        db.execute(
            "UPDATE agent_tasks SET expires_at = ? WHERE task_id = ?",
            ("2000-01-01T00:00:00+00:00", task["task_id"]),
        )

    with pytest.raises(AgentRuntimeError, match="Terminal tasks"):
        runtime.record_step_result(
            task["task_id"], "step-click", "desktop-1",
            True, True, {"delivered": True},
        )
    expired = runtime.get_task(task["task_id"])
    assert expired["state"] == "failed"
    click_step = next(step for step in expired["steps"] if step["step_id"] == "step-click")
    assert click_step["state"] == "failed"
    assert "late result will be discarded" in click_step["error"]


def test_screen_verification_phrase_arguments_expire_and_are_redacted(tmp_path):
    runtime = AgentRuntime(tmp_path / "screen-verification-arguments.db")
    task = runtime.create_task(
        goal="Verify the visible saved status",
        owner_user_id="user-1",
        origin_device_id="phone-1",
        steps=[{
            "step_id": "verify-screen",
            "title": "Verify saved status",
            "capability": "screen.verify_text",
            "target_platform": "desktop",
            "arguments": {
                "expected_text": "Saved successfully",
                "minimum_confidence": 80,
                "expected_application_name": "notepad.exe",
            },
        }],
    )
    assert task["expires_at"] is not None
    assert task["steps"][0]["arguments"]["expected_text"] == "Saved successfully"
    with runtime._connect() as db:
        db.execute(
            "UPDATE agent_tasks SET expires_at = ? WHERE task_id = ?",
            ("2000-01-01T00:00:00+00:00", task["task_id"]),
        )
    expired = runtime.get_task(task["task_id"])
    assert expired["steps"][0]["arguments"] == {"evidence_redacted": True}


def test_ui_control_verification_criteria_expire_and_are_redacted(tmp_path):
    runtime = AgentRuntime(tmp_path / "ui-control-verification-arguments.db")
    task = runtime.create_task(
        goal="Verify the Save control is available",
        owner_user_id="user-1",
        origin_device_id="phone-1",
        steps=[{
            "step_id": "verify-control",
            "title": "Verify visible Save control",
            "capability": "screen.verify_control",
            "target_platform": "desktop",
            "arguments": {
                "expected_name": "Save",
                "control_type": "Button",
                "expected_application_name": "notepad.exe",
            },
        }],
    )
    assert task["expires_at"] is not None
    assert task["steps"][0]["arguments"]["expected_name"] == "Save"
    with runtime._connect() as db:
        db.execute(
            "UPDATE agent_tasks SET expires_at = ? WHERE task_id = ?",
            ("2000-01-01T00:00:00+00:00", task["task_id"]),
        )
    expired = runtime.get_task(task["task_id"])
    assert expired["steps"][0]["arguments"] == {"evidence_redacted": True}
