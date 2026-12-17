from mission_intelligence import build_mission_snapshot


def step(step_id, state, receipt=None, blocked_by=None):
    return {"step_id": step_id, "title": step_id, "state": state, "receipt": receipt, "blocked_by": blocked_by or []}


def task(state, steps):
    return {"task_id": "task-1", "goal": "Complete a mission", "state": state, "steps": steps}


def test_approval_is_reported_as_the_next_owner_action():
    snapshot = build_mission_snapshot(task=task("awaiting_approval", [step("send", "awaiting_approval")]))
    assert snapshot["next_action"] == "owner_approval_required"
    assert snapshot["blockers"][0]["type"] == "approval"
    assert snapshot["execution_authority"] == "none"


def test_execution_progress_requires_receipts_for_verified_count():
    snapshot = build_mission_snapshot(task=task("running", [
        step("a", "completed", {"execution_success": True}),
        step("b", "completed", {"execution_success": False}),
        step("c", "running"),
    ]))
    assert snapshot["progress"]["percent"] == 67
    assert snapshot["progress"]["verified_execution_receipts"] == 1
    assert snapshot["next_action"] == "wait_for_execution_receipt"


def test_specialist_queue_is_included_without_granting_authority():
    snapshot = build_mission_snapshot(
        task=task("running", [step("a", "running")]),
        work_orders=[{"status": "assigned"}, {"status": "claimed"}, {"status": "completed"}],
    )
    assert snapshot["specialists"] == {"assigned": 1, "claimed": 1, "completed": 1, "blocked": 0, "failed": 0}
    assert snapshot["next_action"] == "wait_for_execution_receipt"
    assert snapshot["read_only"] is True


def test_terminal_completion_requires_successful_receipt_for_every_step():
    good = build_mission_snapshot(task=task("completed", [
        step("a", "completed", {"execution_success": True}),
        step("b", "completed", {"execution_success": True}),
    ]))
    bad = build_mission_snapshot(task=task("completed", [
        step("a", "completed", {"execution_success": True}),
        step("b", "completed", None),
    ]))
    assert good["completion_claim_verified"] is True
    assert bad["completion_claim_verified"] is False


def test_failed_step_requests_parent_recovery_decision():
    snapshot = build_mission_snapshot(task=task("running", [step("a", "failed")]))
    assert snapshot["next_action"] == "parent_recovery_decision"


def test_invalid_task_or_step_state_is_rejected():
    for value in (None, {"steps": []}, task("running", [step("x", "unknown")])):
        try:
            build_mission_snapshot(task=value)
        except ValueError:
            continue
        raise AssertionError("Invalid mission input was accepted")


def test_paused_checkpoint_never_recommends_execution():
    snapshot = build_mission_snapshot(task={
        **task("paused", [step("next", "ready")]),
        "checkpoint_step_id": "checkpoint",
    })
    assert snapshot["next_action"] == "owner_checkpoint_confirmation"
    assert snapshot["ready_step_ids"] == []


def test_scheduled_mission_does_not_expose_runnable_steps():
    snapshot = build_mission_snapshot(task={
        **task("scheduled", [step("first", "ready")]),
        "scheduled_at": "2099-01-01T00:00:00+00:00",
    })
    assert snapshot["next_action"] == "wait_until_scheduled"
    assert snapshot["ready_step_ids"] == []


def test_ready_steps_require_satisfied_dependencies_and_active_task():
    snapshot = build_mission_snapshot(task={
        **task("running", [
            {**step("a", "ready"), "dependencies_satisfied": True, "depends_on": []},
            {**step("b", "ready"), "dependencies_satisfied": False, "depends_on": ["a"], "blocked_by": ["a"]},
            {**step("c", "pending"), "dependencies_satisfied": True, "depends_on": ["a"]},
        ]),
    })
    assert snapshot["ready_step_ids"] == ["a"]


def test_verified_progress_is_distinct_from_state_progress():
    snapshot = build_mission_snapshot(task=task("running", [
        step("a", "completed", {"execution_success": True}),
        step("b", "completed", {"execution_success": False}),
    ]))
    assert snapshot["progress"]["percent"] == 100
    assert snapshot["progress"]["verified_percent"] == 50



def test_readiness_does_not_trust_cached_dependency_flags():
    snapshot = build_mission_snapshot(task=task("running", [
        {**step("first", "ready"), "depends_on": []},
        {**step("second", "ready"), "depends_on": ["first"], "dependencies_satisfied": True},
    ]))
    assert snapshot["ready_step_ids"] == ["first"]


def test_dependency_is_ready_only_after_successful_execution_receipt():
    snapshot = build_mission_snapshot(task=task("running", [
        step("first", "completed", {"execution_success": True}),
        {**step("second", "ready"), "depends_on": ["first"]},
    ]))
    assert snapshot["ready_step_ids"] == ["second"]


def test_inconsistent_dependency_graph_is_rejected():
    invalid_tasks = [
        task("running", [
            step("first", "ready"),
            {**step("second", "ready"), "depends_on": ["missing"]},
        ]),
        task("running", [
            step("first", "ready"),
            {**step("second", "ready"), "depends_on": ["second"]},
        ]),
        task("running", [
            step("same", "ready"),
            step("same", "pending"),
        ]),
    ]
    for invalid in invalid_tasks:
        try:
            build_mission_snapshot(task=invalid)
        except ValueError:
            continue
        raise AssertionError("Inconsistent mission dependency data was accepted")



def test_blocked_pending_steps_are_not_reported_as_runnable():
    snapshot = build_mission_snapshot(task=task("running", [
        step("first", "completed", {"execution_success": False}),
        {**step("second", "pending"), "depends_on": ["first"]},
    ]))
    assert snapshot["ready_step_ids"] == []
    assert snapshot["next_action"] == "resolve_dependency_blockers"



def test_task_lifecycle_gates_ready_steps_even_when_step_is_independent():
    for state in ("scheduled", "awaiting_approval", "awaiting_verification", "paused", "completed", "failed", "cancelled"):
        snapshot = build_mission_snapshot(task=task(state, [
            {**step("needs-owner", "awaiting_approval"), "depends_on": []},
            {**step("independent", "ready"), "depends_on": []},
        ]))
        assert snapshot["ready_step_ids"] == [], state


def test_unknown_task_state_is_rejected():
    try:
        build_mission_snapshot(task=task("mystery", [step("a", "ready")]))
    except ValueError:
        pass
    else:
        raise AssertionError("Unknown task lifecycle state was accepted")



def test_safe_retry_ids_are_hidden_when_task_cannot_resume_execution():
    recovery = {"safe_retry_step_ids": ["retry-me"]}
    for state in ("scheduled", "awaiting_approval", "awaiting_verification", "paused", "completed", "failed", "cancelled"):
        snapshot = build_mission_snapshot(task={
            **task(state, [step("retry-me", "running")]),
            "recovery": recovery,
        })
        assert snapshot["safe_retry_step_ids"] == [], state


def test_safe_retry_ids_are_validated_and_bounded():
    for invalid in ([7], ["x" * 101], ["same", "same"], [""]):
        try:
            build_mission_snapshot(task={
                **task("running", [step("a", "running")]),
                "recovery": {"safe_retry_step_ids": invalid},
            })
        except ValueError:
            continue
        raise AssertionError("Invalid safe-retry identifiers were accepted")


def test_running_task_can_surface_only_runtime_authorized_safe_retries():
    snapshot = build_mission_snapshot(task={
        **task("running", [step("retry-me", "running")]),
        "recovery": {"safe_retry_step_ids": ["retry-me"]},
    })
    assert snapshot["safe_retry_step_ids"] == ["retry-me"]



def test_safe_retry_ids_must_reference_a_current_running_claim():
    for task_steps, retry_ids in (([step("a", "failed")], ["a"]), ([step("a", "running")], ["missing"])):
        try:
            build_mission_snapshot(task={
                **task("running", task_steps),
                "recovery": {"safe_retry_step_ids": retry_ids},
            })
        except ValueError:
            continue
        raise AssertionError("Retry recommendation not tied to a running claim was accepted")



def test_invalid_schedule_suppresses_ready_and_safe_retry_recommendations():
    snapshot = build_mission_snapshot(task={
        **task("running", [step("a", "running"), step("b", "ready")]),
        "scheduled_at": "not-a-valid-timestamp",
        "recovery": {"safe_retry_step_ids": ["a"]},
    })
    assert snapshot["next_action"] == "resolve_schedule_integrity"
    assert snapshot["ready_step_ids"] == []
    assert snapshot["safe_retry_step_ids"] == []
    assert snapshot["schedule_invalid"] is True



def test_non_string_or_empty_schedule_values_are_rejected_as_integrity_errors():
    for value in ("", "   ", 123, [], {}):
        snapshot = build_mission_snapshot(task={
            **task("running", [step("a", "ready")]),
            "scheduled_at": value,
        })
        assert snapshot["schedule_invalid"] is True
        assert snapshot["next_action"] == "resolve_schedule_integrity"
        assert snapshot["ready_step_ids"] == []


def test_absent_schedule_remains_valid():
    snapshot = build_mission_snapshot(task=task("running", [step("a", "ready")]))
    assert snapshot["schedule_invalid"] is False
    assert snapshot["ready_step_ids"] == ["a"]


def test_completed_task_with_missing_or_failed_receipt_is_integrity_error():
    for steps in (
        [step("a", "completed", {"execution_success": True}), step("b", "ready")],
        [step("a", "completed", {"execution_success": True}), step("b", "completed", {"execution_success": False})],
        [step("a", "completed", None)],
    ):
        snapshot = build_mission_snapshot(task=task("completed", steps))
        assert snapshot["completion_claim_verified"] is False
        assert snapshot["completion_integrity_error"] is True
        assert snapshot["next_action"] == "resolve_completion_integrity"
        assert snapshot["ready_step_ids"] == []
        assert any(item["type"] == "completion_integrity" for item in snapshot["blockers"])


def test_completed_task_with_successful_receipt_for_every_step_has_no_integrity_error():
    snapshot = build_mission_snapshot(task=task("completed", [
        step("a", "completed", {"execution_success": True}),
        step("b", "completed", {"execution_success": True}),
    ]))
    assert snapshot["completion_claim_verified"] is True
    assert snapshot["completion_integrity_error"] is False
    assert snapshot["next_action"] == "review_verified_completion"
