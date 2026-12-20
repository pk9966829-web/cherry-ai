from task_decomposition import DecomposedPlan, DecomposedStep
from autonomous_task_intelligence import assess_plan, recovery_guidance


def _plan(capability="sample.action"):
    return DecomposedPlan(
        goal="Perform a bounded action",
        steps=(DecomposedStep(
            step_id="step-1",
            title="Perform action",
            capability=capability,
            target_platform="desktop",
            arguments={},
            depends_on=(),
            expected_outcome="The action is completed",
        ),),
    )


def _policy(**overrides):
    result = {
        "platforms": ["desktop"],
        "risk": "low",
        "requires_permission": True,
        "requires_approval": False,
        "reversible": True,
    }
    result.update(overrides)
    return {"sample.action": result}


def test_policy_gate_accepts_explicit_reversible_low_risk_policy():
    result = assess_plan(_plan(), _policy())
    assert result["decision"] == "eligible_for_permission_checks"
    assert result["low_risk_steps"] == ["step-1"]
    assert result["execution_authorized"] is False


def test_policy_gate_requires_approval_for_high_risk_actions():
    result = assess_plan(
        _plan(),
        _policy(risk="high", requires_approval=True, reversible=False),
    )
    assert result["decision"] == "approval_required"
    assert result["approval_required_steps"] == ["step-1"]


def test_policy_gate_blocks_high_risk_action_without_approval():
    result = assess_plan(_plan(), _policy(risk="high", requires_approval=False))
    assert result["decision"] == "blocked"
    assert result["blocked_steps"] == [{
        "step_id": "step-1",
        "reason": "approval_policy_too_permissive",
    }]


def test_policy_gate_blocks_irreversible_action_without_approval():
    result = assess_plan(_plan(), _policy(reversible=False))
    assert result["decision"] == "blocked"
    assert result["blocked_steps"][0]["reason"] == "approval_policy_too_permissive"


def test_policy_gate_blocks_missing_or_malformed_risk_fields():
    missing_risk = _policy()
    del missing_risk["sample.action"]["risk"]
    malformed_approval = _policy(requires_approval=1)
    malformed_reversibility = _policy(reversible="false")
    for policy in (missing_risk, malformed_approval, malformed_reversibility):
        result = assess_plan(_plan(), policy)
        assert result["decision"] == "blocked"
        assert result["blocked_steps"]


def test_policy_gate_blocks_unknown_capability_and_wrong_platform():
    unknown = assess_plan(_plan("not.registered"), _policy())
    wrong_platform = assess_plan(_plan(), {
        "sample.action": {**_policy()["sample.action"], "platforms": ["android"]}
    })
    assert unknown["blocked_steps"][0]["reason"] == "unknown_capability"
    assert wrong_platform["blocked_steps"][0]["reason"] == "platform_not_supported"


def test_recovery_never_retries_after_action_may_have_started():
    result = recovery_guidance("running", "network_timeout", action_started=True)
    assert result == {
        "strategy": "stop_and_verify",
        "retry": False,
        "user_confirmation_required": True,
    }


def test_recovery_uses_bounded_retry_only_before_dispatch():
    result = recovery_guidance("running", "network_timeout")
    assert result["strategy"] == "bounded_backoff"
    assert result["retry"] is True


def test_recovery_never_retries_terminal_task_states():
    for state in ("completed", "cancelled", "failed", "skipped"):
        result = recovery_guidance(state, "network_timeout")
        assert result["strategy"] == "surface_failure"
        assert result["retry"] is False
        assert result["user_confirmation_required"] is False



def test_terminal_state_overrides_stale_action_started_recovery_signal():
    for state in ("completed", "cancelled", "failed", "skipped"):
        result = recovery_guidance(state, "connection_lost_after_dispatch", action_started=True)
        assert result == {
            "strategy": "surface_failure",
            "retry": False,
            "user_confirmation_required": False,
        }


def test_plan_quality_rewards_clear_goal_aligned_observable_steps():
    from autonomous_task_intelligence import evaluate_plan_quality
    plan = DecomposedPlan(
        goal="Set phone volume and create morning alarm",
        steps=(
            DecomposedStep("volume", "Set phone volume", "device.volume.set", "android",
                           {"volume": 60}, (), "Phone media volume is set to 60 percent"),
            DecomposedStep("alarm", "Create morning alarm", "device.alarm.create", "android",
                           {"hour": 7, "minute": 0}, ("volume",), "A 7:00 alarm appears on the phone"),
        ),
    )
    result = evaluate_plan_quality(plan)
    assert result["score"] == 100
    assert result["band"] == "strong"
    assert result["execution_authorized"] is False


def test_plan_quality_flags_duplicate_actions_and_vague_outcomes():
    from autonomous_task_intelligence import evaluate_plan_quality
    plan = DecomposedPlan(
        goal="Set the phone volume",
        steps=(
            DecomposedStep("one", "Set volume", "device.volume.set", "android",
                           {"volume": 60}, (), "Done"),
            DecomposedStep("two", "Set volume again", "device.volume.set", "android",
                           {"volume": 60}, ("one",), "Successful"),
        ),
    )
    result = evaluate_plan_quality(plan)
    codes = [issue["code"] for issue in result["issues"]]
    assert "duplicate_action" in codes
    assert "vague_expected_outcome" in codes
    assert result["score"] < 100


def test_plan_quality_flags_high_risk_steps_without_checkpoint():
    from autonomous_task_intelligence import evaluate_plan_quality
    plan = DecomposedPlan(
        goal="Click the destructive control",
        steps=(DecomposedStep(
            "click", "Click destructive control", "device.ui.click_element", "desktop",
            {"element_id": "a" * 20}, (), "The selected control changes state",
        ),),
    )
    policy = {"device.ui.click_element": {
        "risk": "high", "reversible": False, "requires_approval": True,
    }}
    result = evaluate_plan_quality(plan, policy)
    assert result["issues"] == [{
        "code": "missing_risk_checkpoint", "step_id": "click",
    }]
    assert result["execution_authorized"] is False


def test_plan_quality_is_bounded_and_handles_empty_goal_terms():
    from autonomous_task_intelligence import evaluate_plan_quality
    plan = DecomposedPlan(
        goal="the and for",
        steps=(DecomposedStep(
            "step", "Perform action", "sample.action", "desktop", {}, (),
            "The action is completed",
        ),),
    )
    result = evaluate_plan_quality(plan)
    assert 0 <= result["score"] <= 100
    assert result["goal_term_coverage"] == 1.0



def _mission_step(step_id, state, *, receipt=None, verification_required=False):
    return {
        "step_id": step_id, "title": f"Step {step_id}", "state": state,
        "expected_outcome": f"{step_id} result is visible",
        "receipt": receipt, "verification_required": verification_required,
    }


def test_mission_resume_context_only_marks_receipt_backed_completion():
    from autonomous_task_intelligence import build_mission_resume_context
    task = {
        "task_id": "mission-1", "goal": "Prepare and verify the report", "state": "paused",
        "steps": [
            _mission_step("verified", "completed", receipt={"execution_success": True, "outcome_verified": True}),
            _mission_step("unverified", "completed", receipt={"execution_success": False}),
            _mission_step("pending", "pending"),
        ],
    }
    result = build_mission_resume_context(task)
    assert [item["step_id"] for item in result["verified_completed"]] == ["verified"]
    assert {item["step_id"] for item in result["outstanding"]} == {"unverified", "pending"}
    assert next(item for item in result["outstanding"] if item["step_id"] == "unverified")["state"] == "unverified_completion"
    assert result["mode"] == "verify_before_continuing"
    assert result["execution_authorized"] is False
    assert result["automatic_resume"] is False


def test_mission_resume_context_requires_independent_verification_when_required():
    from autonomous_task_intelligence import build_mission_resume_context
    task = {
        "task_id": "mission-2", "goal": "Verify the result", "state": "running",
        "steps": [
            _mission_step("check", "completed", receipt={
                "execution_success": True, "outcome_verified": False, "verification": {"verified": False},
            }, verification_required=True),
            _mission_step("next", "pending"),
        ],
    }
    result = build_mission_resume_context(task)
    assert result["verified_completed"] == []
    assert result["outstanding"][0]["step_id"] == "check"


def test_mission_resume_context_stops_on_ambiguous_active_work_and_terminal_state():
    from autonomous_task_intelligence import build_mission_resume_context
    active = {
        "task_id": "mission-3", "goal": "Run a task", "state": "running",
        "steps": [_mission_step("active", "awaiting_verification")],
    }
    terminal = {**active, "state": "completed"}
    assert build_mission_resume_context(active)["mode"] == "verify_before_continuing"
    assert build_mission_resume_context(terminal)["mode"] == "terminal_no_resume"


def test_mission_resume_context_is_bounded_and_omits_arguments_and_raw_errors():
    import pytest
    from autonomous_task_intelligence import build_mission_resume_context
    task = {
        "task_id": "mission-4", "goal": "A" * 1000, "state": "paused",
        "steps": [{
            **_mission_step("one", "pending"),
            "arguments": {"secret": "must-not-appear"},
            "error": "private raw error",
        }],
    }
    result = build_mission_resume_context(task, max_steps=1)
    rendered = repr(result)
    assert len(result["goal"]) == 500
    assert "secret" not in rendered
    assert "must-not-appear" not in rendered
    assert "private raw error" not in rendered
    with pytest.raises(ValueError):
        build_mission_resume_context(task, max_steps=0)


def test_failed_terminal_mission_requires_review_not_automatic_resume():
    from autonomous_task_intelligence import build_mission_resume_context
    task = {
        "task_id": "mission-failed", "goal": "Complete a report", "state": "failed",
        "steps": [_mission_step("write", "failed")],
    }
    result = build_mission_resume_context(task)
    assert result["mode"] == "terminal_failure_review"
    assert result["automatic_resume"] is False
    assert result["execution_authorized"] is False


def test_recovery_wait_gates_override_transient_errors():
    for state in ("awaiting_approval", "awaiting_verification", "paused"):
        result = recovery_guidance(state, "network_timeout")
        assert result == {
            "strategy": "wait_for_user_or_evidence",
            "retry": False,
            "user_confirmation_required": True,
        }


def test_recovery_retries_only_known_nonterminal_execution_states():
    for state in ("scheduled", "planned", "ready", "running"):
        result = recovery_guidance(state, "device_busy")
        assert result["strategy"] == "bounded_backoff"
        assert result["retry"] is True
    for state in ("", "unknown", "pending", "running" * 20):
        result = recovery_guidance(state, "network_timeout")
        assert result["retry"] is False


def test_recovery_malformed_inputs_fail_closed_without_raising():
    for state, error_code, action_started in (
        ([], "network_timeout", False),
        ("running", {"error": "network_timeout"}, False),
        ("running", "network_timeout", "false"),
        ("unknown-state", None, False),
    ):
        result = recovery_guidance(state, error_code, action_started=action_started)
        assert result == {
            "strategy": "stop_and_verify",
            "retry": False,
            "user_confirmation_required": True,
        }
