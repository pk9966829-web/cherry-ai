from specialist_orchestrator import build_parent_follow_up_plan


def order(role, status="completed"):
    return {"specialist": role, "status": status}


def review(*, status="ready_for_parent_review", conflicts=None, assigned=0, claimed=0):
    return {
        "review_status": status,
        "counts": {"assigned": assigned, "claimed": claimed},
        "deliverable_conflicts": conflicts or [],
    }


def test_conflict_recommends_independent_specialist_not_already_used():
    plan = build_parent_follow_up_plan(
        task={"state": "running"},
        work_orders=[order("researcher"), order("writer")],
        review=review(conflicts=[
            {"deliverable": "research evidence", "work_orders": ["a", "b"]},
            {"deliverable": "written report", "work_orders": ["a", "b"]},
        ]),
    )
    assert plan["status"] == "follow_up_recommended"
    assert plan["recommendations"][0]["specialist"] == "software_engineer"
    assert len(plan["recommendations"]) <= 2
    assert plan["automatic_assignment"] is False
    assert plan["execution_authority"] == "none"


def test_pending_work_waits_instead_of_branching():
    plan = build_parent_follow_up_plan(
        task={"state": "running"},
        work_orders=[order("researcher", "claimed")],
        review=review(status="incomplete", claimed=1),
    )
    assert plan["status"] == "waiting_for_specialists"
    assert plan["recommendations"] == []


def test_terminal_parent_task_never_recommends_follow_up():
    plan = build_parent_follow_up_plan(
        task={"state": "completed"},
        work_orders=[order("researcher")],
        review=review(conflicts=[{"deliverable": "research notes"}]),
    )
    assert plan["status"] == "parent_task_terminal"
    assert plan["recommendations"] == []


def test_failed_or_blocked_review_requires_parent_decision():
    plan = build_parent_follow_up_plan(
        task={"state": "running"},
        work_orders=[order("researcher", "failed")],
        review=review(status="contains_failures"),
    )
    assert plan["status"] == "parent_decision_required"
    assert plan["recommendations"] == []


def test_clean_review_is_ready_for_parent_review():
    plan = build_parent_follow_up_plan(
        task={"state": "running"},
        work_orders=[order("researcher")],
        review=review(),
    )
    assert plan["status"] == "ready_for_parent_review"
    assert plan["recommendations"] == []


def test_invalid_inputs_are_rejected():
    try:
        build_parent_follow_up_plan(task=None, work_orders=[], review={})
    except ValueError:
        pass
    else:
        raise AssertionError("Invalid orchestration input was accepted")



def test_no_assigned_specialists_is_not_misreported_as_parent_review_ready():
    plan = build_parent_follow_up_plan(
        task={"state": "running"},
        work_orders=[],
        review=review(),
    )
    assert plan["status"] == "no_specialist_work"
    assert plan["recommendations"] == []
