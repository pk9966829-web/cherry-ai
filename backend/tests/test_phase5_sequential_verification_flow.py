from __future__ import annotations

from datetime import datetime, timedelta, timezone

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


def test_screen_action_then_visual_verification_is_sequential_and_failure_stops_task(tmp_path):
    runtime = AgentRuntime(tmp_path / "phase5-sequence.db")
    task = runtime.create_task(
        goal="Click Save and verify the visible saved status",
        origin_device_id="phone-origin",
        owner_user_id="account-a",
        steps=[
            {
                "step_id": "click-save",
                "capability": "device.ui.click_named_element",
                "target_platform": "desktop",
                "title": "Click Save",
                "arguments": {"name": "Save", "control_type": "Button"},
            },
            {
                "step_id": "verify-saved",
                "capability": "screen.verify_text",
                "target_platform": "desktop",
                "title": "Verify saved status",
                "arguments": {
                    "expected_text": "Saved successfully",
                    "minimum_confidence": 80,
                    "expected_application_name": "notepad.exe",
                },
            },
        ],
    )

    with pytest.raises(AgentRuntimeError, match="earlier task steps"):
        runtime.approve_step(task["task_id"], "verify-saved")

    runtime.approve_step(task["task_id"], "click-save")
    first = runtime.claim_next_step(
        task["task_id"], "desktop-1", "desktop",
        {"device.ui.click_named_element", "screen.verify_text"},
    )
    assert first["step_id"] == "click-save"
    _record_step_result(runtime,
        task["task_id"], "click-save", "desktop-1",
        True, True,
        {"verification": {
            "verified": True,
            "method": "windows_uia_exact_unique_label_click",
            "detail": "Input delivery acknowledged; app outcome not yet verified.",
        }},
    )

    runtime.approve_step(task["task_id"], "verify-saved")
    second = runtime.claim_next_step(
        task["task_id"], "desktop-1", "desktop",
        {"device.ui.click_named_element", "screen.verify_text"},
    )
    assert second["step_id"] == "verify-saved"
    _record_step_result(runtime,
        task["task_id"], "verify-saved", "desktop-1",
        False, False,
        {"verification": {
            "verified": False,
            "method": "foreground_app_and_ocr_exact_token_phrase",
            "detail": "The expected phrase was not found.",
        }},
        error="The expected phrase was not found.",
    )

    final = runtime.get_task(task["task_id"])
    assert final["state"] == "failed"
    assert final["error"] == "The expected phrase was not found."
    assert final["next_step"] is None
    assert final["progress"]["completed"] == 1


def test_expired_action_claim_is_recovered_before_verification_checkpoint(tmp_path):
    runtime = AgentRuntime(tmp_path / "phase5-recovery.db")
    task = runtime.create_task(
        goal="Click Save then verify saved status",
        origin_device_id="phone-origin",
        owner_user_id="account-a",
        steps=[
            {
                "step_id": "click-save",
                "capability": "device.ui.click_named_element",
                "target_platform": "desktop",
                "title": "Click Save",
                "arguments": {"name": "Save", "control_type": "Button"},
            },
            {
                "step_id": "verify-saved",
                "capability": "screen.verify_text",
                "target_platform": "desktop",
                "title": "Verify saved status",
                "arguments": {"expected_text": "Saved successfully"},
            },
        ],
    )
    runtime.approve_step(task["task_id"], "click-save")
    original_claim = runtime.claim_next_step(
        task["task_id"], "desktop-old", "desktop",
        {"device.ui.click_named_element", "screen.verify_text"},
    )
    assert original_claim["step_id"] == "click-save"

    stale_timestamp = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    with runtime._connect() as db:
        db.execute(
            "UPDATE agent_steps SET claimed_at = ? WHERE task_id = ? AND step_id = ?",
            (stale_timestamp, task["task_id"], "click-save"),
        )

    recovered_claim = runtime.claim_next_step(
        task["task_id"], "desktop-recovered", "desktop",
        {"device.ui.click_named_element", "screen.verify_text"},
    )
    assert recovered_claim["step_id"] == "click-save"

    with pytest.raises(AgentRuntimeError, match="active execution claim"):
        _record_step_result(runtime,
            task["task_id"], "click-save", "desktop-old",
            True, True, {"verification": {"verified": True}},
        )

    _record_step_result(runtime,
        task["task_id"], "click-save", "desktop-recovered",
        True, True,
        {"verification": {
            "verified": True,
            "method": "windows_uia_exact_unique_label_click",
            "detail": "Input delivery acknowledged.",
        }},
    )
    updated = runtime.get_task(task["task_id"])
    assert updated["steps"][0]["state"] == "completed"
    assert updated["steps"][1]["state"] == "awaiting_approval"
    assert updated["next_step"]["step_id"] == "verify-saved"
