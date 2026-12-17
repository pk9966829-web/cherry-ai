from mission_orchestrator import build_parent_mission_decision


def mission(state="running", next_action="execute_dependency_ready_steps", ready=None, blockers=None, complete=False):
    return {
        "task_state": state, "next_action": next_action,
        "ready_step_ids": ready or [], "blockers": blockers or [],
        "progress": {}, "specialists": {},
        "completion_claim_verified": complete,
    }


def test_ready_steps_are_recommendations_not_execution():
    result = build_parent_mission_decision(mission=mission(ready=["step-a"]))
    assert result["status"] == "steps_ready"
    assert result["ready_step_ids"] == ["step-a"]
    assert result["automatic_execution"] is False
    assert result["execution_authority"] == "none"


def test_pause_and_schedule_take_precedence():
    paused = build_parent_mission_decision(mission=mission("paused", "owner_checkpoint_confirmation"))
    scheduled = build_parent_mission_decision(mission=mission("scheduled", "wait_until_scheduled"))
    assert paused["recommended_action"] == "confirm_resume"
    assert scheduled["recommended_action"] == "wait_until_scheduled"


def test_running_execution_and_approval_are_not_bypassed():
    running = build_parent_mission_decision(mission=mission(next_action="wait_for_execution_receipt"))
    approval = build_parent_mission_decision(mission=mission(next_action="owner_approval_required"))
    assert running["status"] == "execution_in_progress"
    assert approval["status"] == "approval_required"


def test_unknown_or_failed_outcome_never_recommends_replay():
    result = build_parent_mission_decision(mission=mission(next_action="parent_recovery_decision"))
    assert result["recommended_action"] == "review_unknown_or_failed_outcomes"
    assert result["automatic_retry"] is False


def test_active_specialist_work_prevents_duplicate_follow_up():
    snapshot = mission()
    snapshot["specialists"] = {"assigned": 1, "claimed": 0}
    result = build_parent_mission_decision(
        mission=snapshot,
        specialist_next_steps={"status": "waiting_for_specialists"},
    )
    assert result["status"] == "waiting_for_specialists"


def test_specialist_conflicts_require_parent_review():
    result = build_parent_mission_decision(
        mission=mission(),
        specialist_next_steps={"status": "follow_up_recommended"},
    )
    assert result["recommended_action"] == "review_follow_up_recommendations"
    assert result["automatic_dispatch"] is False


def test_completion_requires_verified_receipts():
    unverified = build_parent_mission_decision(
        mission=mission("completed", "review_terminal_outcome", complete=False)
    )
    verified = build_parent_mission_decision(
        mission=mission("completed", "review_verified_completion", complete=True)
    )
    assert unverified["status"] == "terminal_review"
    assert verified["status"] == "verified_complete"
    assert verified["completion_verified"] is True


def test_invalid_schedule_blocks_progress():
    result = build_parent_mission_decision(
        mission=mission(blockers=[{"type": "invalid_schedule"}], ready=["step-a"])
    )
    assert result["status"] == "integrity_review"
    assert result["ready_step_ids"] == []


def test_invalid_inputs_rejected():
    try:
        build_parent_mission_decision(mission=None)
    except ValueError:
        pass
    else:
        raise AssertionError("Invalid mission input accepted")


def test_future_schedule_waits_even_when_task_state_is_running():
    snapshot = mission(ready=["step-a"])
    snapshot["scheduled_wait"] = True
    result = build_parent_mission_decision(mission=snapshot)
    assert result["status"] == "scheduled"
    assert result["recommended_action"] == "wait_until_scheduled"
    assert result["ready_step_ids"] == []


def test_waiting_states_do_not_claim_owner_decision_is_needed():
    snapshot = mission(ready=["step-a"])
    scheduled = build_parent_mission_decision(
        mission={**snapshot, "scheduled_wait": True},
    )
    running = build_parent_mission_decision(
        mission=mission(next_action="wait_for_execution_receipt"),
    )
    assert scheduled["owner_decision_required"] is False
    assert running["owner_decision_required"] is False


def test_ready_step_identifiers_are_strictly_validated():
    for invalid in (["ok", 7], ["x" * 101], [""]):
        try:
            build_parent_mission_decision(mission=mission(ready=invalid))
        except ValueError:
            continue
        raise AssertionError("Invalid ready-step identifiers were accepted")


def test_blockers_must_be_structured_objects():
    try:
        build_parent_mission_decision(mission=mission(blockers=["bad-blocker"]))
    except ValueError:
        pass
    else:
        raise AssertionError("Malformed mission blocker was accepted")



def test_invalid_schedule_takes_precedence_over_scheduled_wait():
    snapshot = mission(ready=["step-a"])
    snapshot.update({
        "task_state": "scheduled",
        "next_action": "wait_until_scheduled",
        "schedule_invalid": True,
        "blockers": [{"type": "invalid_schedule"}],
    })
    result = build_parent_mission_decision(mission=snapshot)
    assert result["status"] == "integrity_review"
    assert result["recommended_action"] == "review_schedule_integrity"
    assert result["ready_step_ids"] == []



def test_invalid_schedule_integrity_precedes_paused_checkpoint():
    snapshot = mission("paused", "owner_checkpoint_confirmation", ready=["step-a"])
    snapshot.update({
        "schedule_invalid": True,
        "blockers": [{"type": "invalid_schedule"}],
    })
    result = build_parent_mission_decision(mission=snapshot)
    assert result["status"] == "integrity_review"
    assert result["recommended_action"] == "review_schedule_integrity"
    assert result["ready_step_ids"] == []
    assert result["owner_decision_required"] is True


def test_completion_ledger_mismatch_requires_integrity_review():
    snapshot = mission("completed", "resolve_completion_integrity", ready=["step-a"])
    snapshot.update({
        "completion_integrity_error": True,
        "completion_claim_verified": False,
        "blockers": [{"type": "completion_integrity"}],
    })
    result = build_parent_mission_decision(mission=snapshot)
    assert result["status"] == "integrity_review"
    assert result["recommended_action"] == "review_completion_integrity"
    assert result["ready_step_ids"] == []
    assert result["completion_verified"] is False
    assert result["automatic_retry"] is False
