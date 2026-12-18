from types import SimpleNamespace

from autonomous_task_intelligence import (
    evaluate_execution_evidence,
    evaluate_plan_quality,
)


def _plan(*steps):
    return SimpleNamespace(steps=steps)


def _step(step_id="s1", title="Research the topic", outcome="A sourced research summary exists",
          capability="browser.research_public_web", target_platform="browser"):
    return SimpleNamespace(step_id=step_id, title=title, expected_outcome=outcome,
                           capability=capability, target_platform=target_platform)


def test_plan_quality_reports_goal_coverage_and_is_not_authorization():
    result = evaluate_plan_quality(
        _plan(_step()),
        "Research the topic and produce a sourced research summary",
    )
    assert result["goal_term_coverage"] > 0
    assert result["execution_authorized"] is False
    assert result["recommendation"] in {"review", "acceptable_for_policy_checks"}


def test_plan_quality_flags_duplicate_steps_and_weak_outcomes():
    result = evaluate_plan_quality(
        _plan(_step("a", "Research topic", "done"),
              _step("b", "Research topic", "done")),
        "Research topic",
    )
    codes = {issue["code"] for issue in result["issues"]}
    assert "duplicate_steps" in codes
    assert "weak_outcome" in codes
    assert result["recommendation"] == "review"


def test_empty_plan_is_flagged():
    result = evaluate_plan_quality(_plan(), "Complete project")
    assert result["score"] == 0.0
    assert result["issues"][0]["code"] == "empty_plan"


def test_execution_evidence_requires_verified_completion():
    result = evaluate_execution_evidence([
        {"status": "completed", "verified": True},
        {"status": "completed", "verified": False},
    ])
    assert result["state"] == "incomplete_or_unverified"
    assert result["success_claim_allowed"] is False


def test_execution_evidence_detects_failure_and_no_evidence():
    failed = evaluate_execution_evidence([{"status": "failed", "verified": False}])
    empty = evaluate_execution_evidence([])
    assert failed["state"] == "needs_attention"
    assert failed["success_claim_allowed"] is False
    assert empty["state"] == "no_evidence"
    assert empty["success_claim_allowed"] is False


def test_all_steps_must_have_verified_receipts_before_success_claim():
    result = evaluate_execution_evidence([
        {"status": "completed", "verified": True},
        {"status": "completed", "verified": True},
    ])
    assert result["state"] == "verified_complete"
    assert result["success_claim_allowed"] is True
