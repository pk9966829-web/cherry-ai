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
