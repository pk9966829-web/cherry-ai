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
