"""Phase 7.5 bounded retry and recovery policy tests."""
from datetime import datetime, timedelta, timezone

from agent_runtime import AgentRuntime


def _step():
    return {
        "step_id": "volume", "capability": "device.volume.set",
        "target_platform": "android", "title": "Set volume",
        "arguments": {"volume": 40}, "depends_on": [],
        "expected_outcome": "Phone volume is set to 40 percent",
    }


def _record_step_result(runtime, task_id, step_id, device_id, *args, **kwargs):
    """Supply the active claim generation for legacy behavior-focused test calls."""
    if "claim_attempt" not in kwargs:
        step = next(
            item for item in runtime.get_task(task_id)["steps"]
            if item["step_id"] == step_id
        )
        kwargs["claim_attempt"] = step["attempt_count"]
    return runtime.record_step_result(task_id, step_id, device_id, *args, **kwargs)


def test_only_server_allowlisted_transient_errors_are_retried(tmp_path):
    runtime = AgentRuntime(tmp_path / "retry.db")
    task = runtime.create_task("Retry transient device errors", [_step()])
    first = runtime.claim_next_step(task["task_id"], "phone", "android", {"device.volume.set"})
    assert first["attempt_count"] == 1

    after_failure = _record_step_result(runtime,
        task["task_id"], "volume", "phone", False, False,
        {"error_code": "device_busy"}, "Device is temporarily busy.",
        retryable=False,
    )
    step = after_failure["steps"][0]
    assert step["state"] == "pending"
    assert step["attempt_count"] == 1
    assert step["last_error_code"] == "device_busy"
    assert step["retry_at"] is not None
    assert runtime.claim_next_step(task["task_id"], "phone", "android", {"device.volume.set"}) is None


def test_retry_flag_cannot_override_server_error_classification(tmp_path):
    runtime = AgentRuntime(tmp_path / "no_untrusted_retry.db")
    task = runtime.create_task("Do not trust adapter retry flag", [_step()])
    runtime.claim_next_step(task["task_id"], "phone", "android", {"device.volume.set"})
    result = _record_step_result(runtime,
        task["task_id"], "volume", "phone", False, False,
        {"error_code": "permission_denied"}, "Permission denied.",
        retryable=True,
    )
    assert result["steps"][0]["state"] == "failed"
    assert result["state"] == "failed"


def test_retry_becomes_claimable_after_backoff_and_stops_at_attempt_limit(tmp_path):
    runtime = AgentRuntime(tmp_path / "retry_limit.db")
    task = runtime.create_task("Bound retries", [_step()])
    for attempt in range(1, 3):
        claimed = runtime.claim_next_step(task["task_id"], "phone", "android", {"device.volume.set"})
        assert claimed["attempt_count"] == attempt
        if attempt < 2:
            _record_step_result(runtime,
                task["task_id"], "volume", "phone", False, False,
                {"error_code": "network_timeout"}, "Temporary network timeout.",
            )
            with runtime._connect() as db:
                db.execute(
                    "UPDATE agent_steps SET retry_at = ? WHERE task_id = ? AND step_id = ?",
                    ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(), task["task_id"], "volume"),
                )
        else:
            final = _record_step_result(runtime,
                task["task_id"], "volume", "phone", False, False,
                {"error_code": "network_timeout"}, "Still unavailable.",
            )
            assert final["steps"][0]["state"] == "failed"
    assert runtime.get_task(task["task_id"])["state"] == "failed"


def test_success_clears_retry_schedule_and_completes_normally(tmp_path):
    runtime = AgentRuntime(tmp_path / "retry_success.db")
    task = runtime.create_task("Recover successfully", [_step()])
    runtime.claim_next_step(task["task_id"], "phone", "android", {"device.volume.set"})
    _record_step_result(runtime,
        task["task_id"], "volume", "phone", False, False,
        {"error_code": "executor_unavailable"}, "Executor restarting.",
    )
    with runtime._connect() as db:
        db.execute(
            "UPDATE agent_steps SET retry_at = ? WHERE task_id = ? AND step_id = ?",
            ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(), task["task_id"], "volume"),
        )
    runtime.claim_next_step(task["task_id"], "phone", "android", {"device.volume.set"})
    completed = _record_step_result(runtime,
        task["task_id"], "volume", "phone", True, False,
        {"executor_accepted": True},
    )
    assert completed["state"] == "completed"
    assert completed["steps"][0]["retry_at"] is None
