"""Phase 7.7 independent outcome verification and completion receipt tests."""
from datetime import datetime, timezone

import pytest

from agent_runtime import AgentRuntime, AgentRuntimeError

def _approve_ready_launches(runtime, task_id):
    """These tests cover sequencing, not the launch approval gate."""
    task = runtime.get_task(task_id)
    for step in task["steps"]:
        if (
            step["capability"] == "device.app.launch"
            and step["state"] == "awaiting_approval"
            and not step.get("depends_on")
        ):
            runtime.approve_step(task_id, step["step_id"])




def _steps():
    return [
        {
            "step_id": "launch", "capability": "device.app.launch",
            "target_platform": "desktop", "title": "Launch calculator",
            "arguments": {"app": "calculator"}, "depends_on": [],
            "expected_outcome": "Calculator is visible in the foreground",
            "verification_required": True,
        },
        {
            "step_id": "type", "capability": "device.keyboard.type_text",
            "target_platform": "desktop", "title": "Type 42",
            "arguments": {"text": "42"}, "depends_on": ["launch"],
            "expected_outcome": "The text 42 is visible",
        },
    ]


def _record_step_result(runtime, task_id, step_id, device_id, *args, **kwargs):
    """Supply the active claim generation for legacy behavior-focused test calls."""
    if "claim_attempt" not in kwargs:
        step = next(
            item for item in runtime.get_task(task_id)["steps"]
            if item["step_id"] == step_id
        )
        kwargs["claim_attempt"] = step["attempt_count"]
    return runtime.record_step_result(task_id, step_id, device_id, *args, **kwargs)


def test_dependent_step_waits_until_required_outcome_is_independently_verified(tmp_path):
    runtime = AgentRuntime(tmp_path / "verification.db")
    task = runtime.create_task(
        "Launch calculator and type 42", _steps(),
        origin_device_id="pc-a", owner_user_id="account-a",
    )
    _approve_ready_launches(runtime, task["task_id"])
    claimed = runtime.claim_next_step(task["task_id"], "pc-a", "desktop", {"device.app.launch"})
    assert claimed["step_id"] == "launch"
    awaiting = _record_step_result(runtime,
        task["task_id"], "launch", "pc-a", True, False,
        {"executor_accepted": True},
    )
    assert awaiting["state"] == "awaiting_verification"
    assert awaiting["steps"][0]["state"] == "awaiting_verification"
    assert runtime.claim_next_step(task["task_id"], "pc-a", "desktop", {"device.keyboard.type_text"}) is None

    verified = runtime.record_step_verification(
        task["task_id"], "launch", "pc-a",
        {
            "method": "screen.verify_text",
            "evidence": "Calculator foreground contains the expected application title.",
            "observed_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    assert verified["steps"][0]["state"] == "completed"
    # Text entry remains approval-gated even after its dependency is verified.
    runtime.approve_step(task["task_id"], "type")
    next_step = runtime.claim_next_step(
        task["task_id"], "pc-a", "desktop", {"device.keyboard.type_text"}
    )
    assert next_step["step_id"] == "type"


def test_verification_rejects_unapproved_method_or_missing_evidence(tmp_path):
    runtime = AgentRuntime(tmp_path / "bad_evidence.db")
    task = runtime.create_task("Verify an observable outcome", [_steps()[0]])
    _approve_ready_launches(runtime, task["task_id"])
    runtime.claim_next_step(task["task_id"], "pc-a", "desktop", {"device.app.launch"})
    _record_step_result(runtime,task["task_id"], "launch", "pc-a", True, False, {"executor_accepted": True})
    with pytest.raises(AgentRuntimeError, match="not allow-listed"):
        runtime.record_step_verification(
            task["task_id"], "launch", "pc-a",
            {"method": "model_guess", "evidence": "Looks done", "observed_at": datetime.now(timezone.utc).isoformat()},
        )


def test_required_verification_needs_expected_outcome_and_boolean_flag(tmp_path):
    runtime = AgentRuntime(tmp_path / "invalid_contract.db")
    invalid = dict(_steps()[0])
    invalid["expected_outcome"] = None
    with pytest.raises(AgentRuntimeError, match="expected_outcome"):
        runtime.create_task("Invalid verification contract", [invalid])
    invalid = dict(_steps()[0])
    invalid["verification_required"] = "yes"
    with pytest.raises(AgentRuntimeError, match="boolean"):
        runtime.create_task("Invalid verification flag", [invalid])


def test_final_completion_receipt_is_bound_to_task_and_audit_chain(tmp_path):
    runtime = AgentRuntime(tmp_path / "completion_receipt.db")
    task = runtime.create_task("Complete with a receipt", [_steps()[0]])
    _approve_ready_launches(runtime, task["task_id"])
    runtime.claim_next_step(task["task_id"], "pc-a", "desktop", {"device.app.launch"})
    _record_step_result(runtime,task["task_id"], "launch", "pc-a", True, False, {"executor_accepted": True})
    completed = runtime.record_step_verification(
        task["task_id"], "launch", "pc-a",
        {
            "method": "screen.verify_text",
            "evidence": "The requested app is the foreground process.",
            "observed_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    receipt = completed["completion_receipt"]
    assert receipt["task_id"] == task["task_id"]
    assert receipt["step_results"][0]["outcome_verified"] is True
    assert len(receipt["receipt_hash"]) == 64
    assert runtime.verify_audit_chain(task["task_id"])["valid"] is True


def test_verification_api_accepts_only_authenticated_claiming_device(monkeypatch, tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import agent_api

    runtime = AgentRuntime(tmp_path / "verification_api.db")
    task = runtime.create_task(
        "Verify through authenticated API", [_steps()[0]],
        origin_device_id="pc-a", owner_user_id="account-a",
    )
    _approve_ready_launches(runtime, task["task_id"])
    runtime.claim_next_step(task["task_id"], "pc-a", "desktop", {"device.app.launch"})
    _record_step_result(runtime,
        task["task_id"], "launch", "pc-a", True, False,
        {"executor_accepted": True},
    )
    monkeypatch.setattr(agent_api, "runtime", runtime)
    monkeypatch.setattr(
        agent_api, "_authorize_device",
        lambda _authorization: {"device_id": "pc-a", "user_id": "account-a", "capabilities": ["screen.verify_text"]},
    )
    app = FastAPI()
    app.include_router(agent_api.router)
    response = TestClient(app).post(
        f"/agent/tasks/{task['task_id']}/steps/launch/verify",
        headers={"Authorization": "Bearer test"},
        json={
            "method": "screen.verify_text",
            "evidence": "Calculator title is visible in the foreground.",
            "observed_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    assert response.status_code == 200
    assert response.json()["task"]["state"] == "completed"


def test_completion_receipt_remains_stable_after_sensitive_step_receipt_redaction(tmp_path):
    runtime = AgentRuntime(tmp_path / "stable_receipt.db")
    task = runtime.create_task("Stable completion receipt", [_steps()[0]])
    _approve_ready_launches(runtime, task["task_id"])
    runtime.claim_next_step(task["task_id"], "pc-a", "desktop", {"device.app.launch"})
    _record_step_result(runtime,task["task_id"], "launch", "pc-a", True, False, {"executor_accepted": True})
    completed = runtime.record_step_verification(
        task["task_id"], "launch", "pc-a",
        {
            "method": "screen.verify_text",
            "evidence": "The requested app is foreground.",
            "observed_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    original = completed["completion_receipt"]["receipt_hash"]
    with runtime._connect() as db:
        db.execute(
            "UPDATE agent_steps SET receipt_json = ? WHERE task_id = ? AND step_id = ?",
            ('{"evidence_redacted":true}', task["task_id"], "launch"),
        )
    after_redaction = runtime.get_task(task["task_id"])
    assert after_redaction["completion_receipt"]["receipt_hash"] == original


def test_untrusted_verified_boolean_or_receipt_cannot_bypass_required_verification(tmp_path):
    runtime = AgentRuntime(tmp_path / "verification_bypass.db")
    task = runtime.create_task("Require independent verification", [_steps()[0]])
    _approve_ready_launches(runtime, task["task_id"])
    runtime.claim_next_step(task["task_id"], "pc-a", "desktop", {"device.app.launch"})
    result = _record_step_result(runtime,
        task["task_id"], "launch", "pc-a", True, True,
        {
            "executor_accepted": True,
            "verification": {"verified": True, "method": "model_guess", "evidence": "Looks good"},
        },
    )
    assert result["state"] == "awaiting_verification"
    assert result["steps"][0]["receipt"]["outcome_verified"] is False
    with pytest.raises(AgentRuntimeError, match="holding the step claim"):
        runtime.record_step_verification(
            task["task_id"], "launch", "different-device",
            {
                "method": "screen.verify_text",
                "evidence": "The app is foreground.",
                "observed_at": datetime.now(timezone.utc).isoformat(),
            },
        )


def test_decomposition_contract_carries_checkpoint_and_verification_flags():
    from task_decomposition import decompose_goal_plan, DecompositionValidationError

    payload = {
        "goal": "Open and verify calculator",
        "intent": "actionable",
        "steps": [{
            "step_id": "launch", "title": "Launch calculator",
            "capability": "device.app.launch", "target_platform": "desktop",
            "arguments": {"app": "calculator"}, "depends_on": [],
            "expected_outcome": "Calculator is visible",
            "checkpoint_after": True, "verification_required": True,
        }],
    }
    step = decompose_goal_plan(payload).steps[0]
    assert step.checkpoint_after is True
    assert step.verification_required is True
    payload["steps"][0]["verification_required"] = "yes"
    with pytest.raises(DecompositionValidationError, match="boolean"):
        decompose_goal_plan(payload)


def test_verification_rejects_stale_observation(tmp_path):
    runtime = AgentRuntime(tmp_path / "stale_evidence.db")
    task = runtime.create_task("Reject stale verification", [_steps()[0]])
    _approve_ready_launches(runtime, task["task_id"])
    runtime.claim_next_step(task["task_id"], "pc-a", "desktop", {"device.app.launch"})
    _record_step_result(runtime,task["task_id"], "launch", "pc-a", True, False, {"executor_accepted": True})
    with pytest.raises(AgentRuntimeError, match="fresh"):
        runtime.record_step_verification(
            task["task_id"], "launch", "pc-a",
            {
                "method": "screen.verify_text",
                "evidence": "Old observation must not count.",
                "observed_at": "2020-01-01T00:00:00+00:00",
            },
        )


def test_verification_must_be_submitted_by_device_holding_claim(tmp_path):
    runtime = AgentRuntime(tmp_path / "wrong_device.db")
    task = runtime.create_task("Reject another device", [_steps()[0]])
    _approve_ready_launches(runtime, task["task_id"])
    runtime.claim_next_step(task["task_id"], "pc-a", "desktop", {"device.app.launch"})
    _record_step_result(runtime,task["task_id"], "launch", "pc-a", True, False, {"executor_accepted": True})
    with pytest.raises(AgentRuntimeError, match="holding the step claim"):
        runtime.record_step_verification(
            task["task_id"], "launch", "phone-b",
            {
                "method": "screen.verify_text",
                "evidence": "A different device cannot attest to the local screen.",
                "observed_at": datetime.now(timezone.utc).isoformat(),
            },
        )


def test_completion_receipt_not_issued_while_verification_is_pending(tmp_path):
    runtime = AgentRuntime(tmp_path / "pending_receipt.db")
    task = runtime.create_task("Wait for verification", [_steps()[0]])
    _approve_ready_launches(runtime, task["task_id"])
    runtime.claim_next_step(task["task_id"], "pc-a", "desktop", {"device.app.launch"})
    pending = _record_step_result(runtime,
        task["task_id"], "launch", "pc-a", True, False, {"executor_accepted": True}
    )
    assert pending["state"] == "awaiting_verification"
    assert pending["completion_receipt"] is None


def test_checkpoint_blocks_new_claims_and_pauses_after_existing_work_settles(tmp_path):
    runtime = AgentRuntime(tmp_path / "checkpoint_barrier.db")
    steps = [
        {
            "step_id": "checkpoint", "capability": "device.app.launch",
            "target_platform": "desktop", "title": "Open the app",
            "arguments": {"app": "calculator"}, "depends_on": [],
            "expected_outcome": "Calculator is open", "checkpoint_after": True,
        },
        {
            "step_id": "already_running", "capability": "device.volume.set",
            "target_platform": "desktop", "title": "Set volume",
            "arguments": {"level": 30}, "depends_on": [],
            "expected_outcome": "Volume is set",
        },
        {
            "step_id": "must_wait", "capability": "device.app.launch",
            "target_platform": "desktop", "title": "Open another app",
            "arguments": {"app": "notepad"}, "depends_on": [],
            "expected_outcome": "Notepad is open",
        },
    ]
    task = runtime.create_task("Pause at the checkpoint", steps, origin_device_id="pc-a")
    _approve_ready_launches(runtime, task["task_id"])
    first = runtime.claim_next_step(task["task_id"], "pc-a", "desktop", {"device.app.launch"})
    second = runtime.claim_next_step(task["task_id"], "pc-b", "desktop", {"device.volume.set"})
    assert first["step_id"] == "checkpoint"
    assert second["step_id"] == "already_running"

    _record_step_result(runtime,task["task_id"], "checkpoint", "pc-a", True, False, {"accepted": True})
    _approve_ready_launches(runtime, task["task_id"])
    assert runtime.claim_next_step(task["task_id"], "pc-c", "desktop", {"device.app.launch"}) is None

    paused = _record_step_result(runtime,
        task["task_id"], "already_running", "pc-b", True, False, {"accepted": True}
    )
    assert paused["state"] == "paused"
    assert paused["checkpoint_step_id"] == "checkpoint"
    assert paused["steps"][2]["state"] == "ready"
