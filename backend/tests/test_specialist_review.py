from specialist_review import build_specialist_review


_DEFAULT = object()


def result(summary="Completed", deliverables=None, actions=None, status="completed"):
    return {
        "status": status,
        "summary": summary,
        "deliverables": deliverables or {"notes": "Use the existing runtime."},
        "proposed_actions": actions or [],
        "execution_authority": "none",
        "proposed_actions_untrusted": True,
        "requires_parent_runtime_revalidation": True,
    }


def order(role, status="completed", payload=_DEFAULT, order_id=None):
    return {
        "work_order_id": order_id or f"work-{role}",
        "specialist": role,
        "status": status,
        "result": result() if payload is _DEFAULT else payload,
    }


def test_parent_review_aggregates_results_without_granting_authority():
    review = build_specialist_review([
        order("researcher"),
        order("software_engineer", payload=result(
            deliverables={"implementation": "Keep actions behind AgentRuntime."},
            actions=[{"capability": "device.volume.set", "target_platform": "desktop", "arguments": {"volume": 20}}],
        )),
    ])
    assert review["review_status"] == "ready_for_parent_review"
    assert review["counts"]["completed"] == 2
    assert review["execution_authority"] == "none"
    assert review["parent_decision_required"] is True
    assert review["proposed_actions"][0]["execution_authority"] == "none"
    assert review["proposed_actions"][0]["requires_parent_runtime_revalidation"] is True


def test_parent_review_detects_conflicting_deliverables():
    review = build_specialist_review([
        order("researcher", payload=result(deliverables={"notes": "Option A"})),
        order("writer", payload=result(deliverables={"notes": "Option B"})),
    ])
    assert review["deliverable_conflicts"][0]["deliverable"] == "notes"
    assert review["review_status"] == "conflicts_require_resolution"
    assert review["parent_decision_required"] is True
    assert review["execution_authority"] == "none"


def test_parent_review_marks_pending_and_failed_work():
    review = build_specialist_review([
        order("researcher", status="claimed", payload=None),
        order("writer", status="failed", payload=result(status="failed")),
    ])
    assert review["review_status"] == "incomplete"
    assert review["counts"]["claimed"] == 1
    assert review["counts"]["failed"] == 1


def test_parent_review_rejects_result_without_safety_metadata():
    unsafe = {"status": "completed", "summary": "Looks good", "deliverables": {}, "proposed_actions": []}
    try:
        build_specialist_review([order("researcher", payload=unsafe)])
    except ValueError as exc:
        assert "safety boundary" in str(exc)
    else:
        raise AssertionError("unsafe result was accepted")


def test_parent_review_rejects_duplicate_work_order_ids():
    import pytest
    duplicate = order("researcher", order_id="same-order")
    with pytest.raises(ValueError, match="duplicate work order ID"):
        build_specialist_review([duplicate, {**duplicate, "specialist": "writer"}])


def test_parent_review_rejects_unbounded_results_and_action_lists():
    import pytest
    too_many_actions = result(actions=[{"index": i} for i in range(21)])
    with pytest.raises(ValueError, match="proposed-action review limit"):
        build_specialist_review([order("researcher", payload=too_many_actions)])
    too_large = result(deliverables={"notes": "x" * 6001})
    with pytest.raises(ValueError, match="deliverable is invalid"):
        build_specialist_review([order("writer", payload=too_large)])


def test_parent_review_rejects_more_than_one_hundred_orders():
    import pytest
    orders = [order("researcher", order_id=f"order-{index}") for index in range(101)]
    with pytest.raises(ValueError, match="limited to 100"):
        build_specialist_review(orders)
