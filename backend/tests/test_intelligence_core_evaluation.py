from types import SimpleNamespace

from autonomous_task_intelligence import (
    assess_plan,
    recovery_guidance,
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
        {"step_id": "a", "status": "completed", "verified": True},
        {"step_id": "b", "status": "completed", "verified": False},
    ])
    assert result["state"] == "incomplete_or_unverified"
    assert result["success_claim_allowed"] is False


def test_execution_evidence_detects_failure_and_no_evidence():
    failed = evaluate_execution_evidence([{"step_id": "a", "status": "failed", "verified": False}])
    empty = evaluate_execution_evidence([])
    assert failed["state"] == "needs_attention"
    assert failed["success_claim_allowed"] is False
    assert empty["state"] == "no_evidence"
    assert empty["success_claim_allowed"] is False


def test_all_steps_must_have_verified_receipts_before_success_claim():
    result = evaluate_execution_evidence([
        {"step_id": "a", "status": "completed", "verified": True},
        {"step_id": "b", "status": "completed", "verified": True},
    ])
    assert result["state"] == "verified_complete"
    assert result["success_claim_allowed"] is True



def test_plan_quality_uses_exact_tokens_not_substring_matches():
    result = evaluate_plan_quality(
        _plan(_step(title="Researching topics", outcome="A sourced summary exists")),
        "Research topic",
    )
    assert result["goal_term_coverage"] == 0.0
    assert result["unmatched_goal_terms"] == ["research", "topic"]
    assert result["execution_authorized"] is False


def test_plan_quality_exposes_matched_and_unmatched_terms():
    result = evaluate_plan_quality(
        _plan(_step(title="Research project", outcome="A sourced research summary exists")),
        "Research the project and verify delivery",
    )
    assert result["matched_goal_terms"] == ["project", "research"]
    assert result["unmatched_goal_terms"] == ["delivery", "verify"]


def test_plan_quality_handles_goals_without_searchable_terms():
    result = evaluate_plan_quality(_plan(_step()), "the and or")
    assert result["goal_term_coverage"] == 0.0
    assert "empty_goal_terms" in {issue["code"] for issue in result["issues"]}
    assert result["recommendation"] == "review"


def test_expected_execution_evidence_requires_every_unique_step():
    result = evaluate_execution_evidence(
        [{"step_id": "a", "status": "completed", "verified": True}],
        expected_step_ids=["a", "b"],
    )
    assert result["state"] == "incomplete_or_unverified"
    assert result["missing_step_ids"] == ["b"]
    assert result["success_claim_allowed"] is False


def test_expected_execution_evidence_rejects_duplicate_and_unexpected_steps():
    result = evaluate_execution_evidence(
        [
            {"step_id": "a", "status": "completed", "verified": True},
            {"step_id": "a", "status": "completed", "verified": True},
            {"step_id": "extra", "status": "completed", "verified": True},
        ],
        expected_step_ids=["a"],
    )
    assert result["state"] == "needs_attention"
    assert result["duplicate_step_ids"] == ["a"]
    assert result["unexpected_step_ids"] == ["extra"]
    assert result["success_claim_allowed"] is False


def test_expected_execution_evidence_allows_success_only_for_exact_verified_set():
    result = evaluate_execution_evidence(
        [
            {"step_id": "a", "status": "completed", "verified": True},
            {"step_id": "b", "status": "completed", "verified": True},
        ],
        expected_step_ids=["a", "b"],
    )
    assert result["state"] == "verified_complete"
    assert result["completion_ratio"] == 1.0
    assert result["success_claim_allowed"] is True


def test_expected_execution_evidence_flags_missing_ids_and_failed_steps():
    result = evaluate_execution_evidence(
        [
            {"step_id": "a", "status": "failed", "verified": False},
            {"status": "completed", "verified": True},
        ],
        expected_step_ids=["a", "b"],
    )
    assert result["state"] == "needs_attention"
    assert result["failed_steps"] == 1
    assert result["missing_step_ids"] == ["b"]
    assert result["success_claim_allowed"] is False



def test_plan_quality_flags_duplicate_step_ids_and_forward_dependencies():
    first = _step("same", "Research topic", "A sourced summary exists")
    second = SimpleNamespace(
        step_id="same", title="Verify result",
        expected_outcome="A verified result exists",
        capability="browser.research_public_web",
        target_platform="browser", depends_on=("later",),
    )
    result = evaluate_plan_quality(_plan(first, second), "Research and verify topic")
    codes = {issue["code"] for issue in result["issues"]}
    assert "duplicate_step_id" in codes
    assert "unknown_or_forward_dependency" in codes
    assert result["recommendation"] == "review"
    assert result["execution_authorized"] is False


def test_plan_quality_flags_self_and_duplicate_dependencies():
    step = SimpleNamespace(
        step_id="a", title="Research topic",
        expected_outcome="A sourced research summary exists",
        capability="browser.research_public_web",
        target_platform="browser", depends_on=("a", "a"),
    )
    result = evaluate_plan_quality(_plan(step), "Research topic")
    codes = {issue["code"] for issue in result["issues"]}
    assert "self_dependency" in codes
    assert "duplicate_dependencies" in codes


def test_dependency_receipt_requires_verified_predecessor():
    result = evaluate_execution_evidence(
        [
            {"step_id": "prepare", "status": "failed", "verified": False},
            {"step_id": "publish", "status": "completed", "verified": True},
        ],
        expected_step_ids=["prepare", "publish"],
        expected_dependencies={"prepare": [], "publish": ["prepare"]},
    )
    assert result["verified_steps"] == 0
    assert result["state"] == "needs_attention"
    assert result["success_claim_allowed"] is False


def test_dependency_receipt_accepts_verified_predecessor():
    result = evaluate_execution_evidence(
        [
            {"step_id": "prepare", "status": "completed", "verified": True},
            {"step_id": "publish", "status": "completed", "verified": True},
        ],
        expected_step_ids=["prepare", "publish"],
        expected_dependencies={"prepare": [], "publish": ["prepare"]},
    )
    assert result["verified_steps"] == 2
    assert result["state"] == "verified_complete"


def test_retry_guidance_has_capped_exponential_backoff():
    result = recovery_guidance(
        "running", "network_timeout", attempt=4, max_attempts=5,
        base_delay_seconds=2, max_delay_seconds=10,
    )
    assert result["retry"] is True
    assert result["retry_after_seconds"] == 10


def test_retry_guidance_stops_when_attempt_budget_exhausted():
    result = recovery_guidance("running", "device_busy", attempt=3, max_attempts=3)
    assert result["retry"] is False
    assert result["reason"] == "retry_budget_invalid_or_exhausted"


def test_retry_guidance_never_replays_ambiguous_dispatch():
    assert recovery_guidance("running", "outcome_unknown")["retry"] is False
    assert recovery_guidance("running", "network_timeout", action_started=True)["retry"] is False


def test_retry_guidance_rejects_invalid_delay_bounds():
    result = recovery_guidance("running", "network_timeout", base_delay_seconds=float("nan"))
    assert result["retry"] is False


def test_dependency_evidence_propagates_transitively():
    result = evaluate_execution_evidence(
        [
            {"step_id": "a", "status": "failed", "verified": False},
            {"step_id": "b", "status": "completed", "verified": True},
            {"step_id": "c", "status": "completed", "verified": True},
        ],
        expected_step_ids=["a", "b", "c"],
        expected_dependencies={"a": [], "b": ["a"], "c": ["b"]},
    )
    assert result["verified_steps"] == 0
    assert result["success_claim_allowed"] is False


def test_dependency_cycle_prevents_false_completion():
    result = evaluate_execution_evidence(
        [
            {"step_id": "a", "status": "completed", "verified": True},
            {"step_id": "b", "status": "completed", "verified": True},
        ],
        expected_step_ids=["a", "b"],
        expected_dependencies={"a": ["b"], "b": ["a"]},
    )
    assert result["state"] == "needs_attention"
    assert result["success_claim_allowed"] is False
    assert "dependency_cycle" in {issue["code"] for issue in result["issues"]}


def test_malformed_receipt_status_or_verification_flag_is_not_success():
    result = evaluate_execution_evidence(
        [{"step_id": "a", "status": "complete", "verified": "true"}],
        expected_step_ids=["a"],
    )
    assert result["state"] == "needs_attention"
    assert result["success_claim_allowed"] is False

def test_plan_quality_handles_non_string_or_missing_step_fields():
    malformed = SimpleNamespace(
        step_id="bad", title=None, expected_outcome=None,
        capability=None, target_platform=None,
    )
    result = evaluate_plan_quality(_plan(malformed), "Research a topic")
    codes = {issue["code"] for issue in result["issues"]}
    assert "invalid_step_title" in codes
    assert "weak_outcome" in codes
    assert "missing_execution_contract" in codes
    assert result["execution_authorized"] is False


def test_dependency_cycle_detection_handles_deep_plans_without_recursion():
    ids = [f"step-{index}" for index in range(1000)]
    receipts = [
        {"step_id": step_id, "status": "completed", "verified": True}
        for step_id in ids
    ]
    dependencies = {
        ids[0]: [],
        **{ids[index]: [ids[index - 1]] for index in range(1, len(ids))},
    }
    result = evaluate_execution_evidence(
        receipts, expected_step_ids=ids, expected_dependencies=dependencies,
    )
    assert result["state"] == "verified_complete"
    assert result["verified_steps"] == len(ids)


def test_retry_guidance_rejects_fractional_or_string_attempt_budgets():
    fractional = recovery_guidance("running", "network_timeout", attempt=1.5)
    textual = recovery_guidance("running", "network_timeout", max_attempts="4")
    assert fractional["retry"] is False
    assert textual["retry"] is False

def test_mission_outcome_requires_plan_structure_and_verified_receipts():
    from autonomous_task_intelligence import evaluate_mission_outcome
    plan = _plan(
        SimpleNamespace(step_id="a", title="Research topic",
                        expected_outcome="A sourced research summary exists",
                        capability="browser.research_public_web",
                        target_platform="browser", depends_on=()),
        SimpleNamespace(step_id="b", title="Verify research",
                        expected_outcome="A verified research summary exists",
                        capability="browser.research_public_web",
                        target_platform="browser", depends_on=("a",)),
    )
    result = evaluate_mission_outcome(plan, "Research topic and verify summary", [
        {"step_id": "a", "status": "completed", "verified": True},
        {"step_id": "b", "status": "completed", "verified": True},
    ])
    assert result["state"] == "verified_complete"
    assert result["success_claim_allowed"] is True
    assert result["execution_authorized"] is False


def test_mission_outcome_blocks_claim_when_dependency_receipt_is_unverified():
    from autonomous_task_intelligence import evaluate_mission_outcome
    plan = _plan(
        SimpleNamespace(step_id="a", title="Research topic",
                        expected_outcome="A sourced research summary exists",
                        capability="browser.research_public_web",
                        target_platform="browser", depends_on=()),
        SimpleNamespace(step_id="b", title="Verify research",
                        expected_outcome="A verified research summary exists",
                        capability="browser.research_public_web",
                        target_platform="browser", depends_on=("a",)),
    )
    result = evaluate_mission_outcome(plan, "Research topic and verify summary", [
        {"step_id": "a", "status": "completed", "verified": False},
        {"step_id": "b", "status": "completed", "verified": True},
    ])
    assert result["success_claim_allowed"] is False
    assert result["execution_evidence"]["verified_steps"] == 0

 
def test_capability_assessment_fails_closed_on_malformed_step_and_approval_policy():
    malformed = SimpleNamespace(step_id="s1", capability="browser.search",
                                target_platform="browser")
    plan = _plan(malformed)
    result = assess_plan(plan, {
        "browser.search": {
            "platforms": ["browser"],
            "requires_permission": True,
            "requires_approval": "false",
        }
    })
    assert result["decision"] == "blocked"
    assert result["blocked_steps"][0]["reason"] == "approval_policy_missing"
    assert result["execution_authorized"] is False


def test_capability_assessment_rejects_malformed_policy_platforms():
    result = assess_plan(
        _plan(_step()),
        {"browser.research_public_web": {
            "platforms": ["browser", None],
            "requires_permission": True,
            "requires_approval": False,
        }},
    )
    assert result["decision"] == "blocked"
    assert result["blocked_steps"][0]["reason"] == "platform_not_supported"


def test_plan_quality_bounds_extremely_large_step_lists():
    result = evaluate_plan_quality(_plan(*[_step(f"s{i}") for i in range(1001)]),
                                   "Research topic")
    assert result["step_count"] == 1000
    assert "step_count_exceeds_evaluation_limit" in {issue["code"] for issue in result["issues"]}
    assert result["recommendation"] == "review"


def test_evidence_without_receipt_ids_cannot_claim_success():
    result = evaluate_execution_evidence([
        {"status": "completed", "verified": True},
        {"status": "completed", "verified": True},
    ])
    assert result["state"] == "needs_attention"
    assert result["success_claim_allowed"] is False
    assert "missing_step_id" in {issue["code"] for issue in result["issues"]}


def test_evidence_rejects_non_sequence_receipt_collection():
    result = evaluate_execution_evidence(None)  # type: ignore[arg-type]
    assert result["state"] == "needs_attention"
    assert result["success_claim_allowed"] is False
    assert "invalid_step_results" in {issue["code"] for issue in result["issues"]}


def test_dependency_evidence_requires_explicit_empty_lists_for_root_steps():
    result = evaluate_execution_evidence(
        [
            {"step_id": "root", "status": "completed", "verified": True},
            {"step_id": "child", "status": "completed", "verified": True},
        ],
        expected_step_ids=["root", "child"],
        expected_dependencies={"child": ["root"]},
    )
    assert result["state"] == "needs_attention"
    assert result["success_claim_allowed"] is False
    assert "missing_dependency_definitions" in {issue["code"] for issue in result["issues"]}

def test_mission_outcome_does_not_claim_success_for_weak_plan_outcomes():
    from autonomous_task_intelligence import evaluate_mission_outcome
    plan = _plan(
        SimpleNamespace(step_id="a", title="Research topic",
                        expected_outcome="done", capability="browser.research_public_web",
                        target_platform="browser", depends_on=()),
    )
    result = evaluate_mission_outcome(
        plan, "Research topic",
        [{"step_id": "a", "status": "completed", "verified": True}],
    )
    assert result["state"] == "needs_attention"
    assert result["success_claim_allowed"] is False


def test_capability_assessment_rejects_missing_plan_step_collection():
    result = assess_plan(SimpleNamespace(steps=None), {})
    assert result["decision"] == "blocked"
    assert result["execution_authorized"] is False


def test_receipt_evaluator_rejects_string_expected_ids_instead_of_splitting_characters():
    result = evaluate_execution_evidence(
        [{"step_id": "a", "status": "completed", "verified": True}],
        expected_step_ids="a",  # type: ignore[arg-type]
    )
    assert result["state"] == "needs_attention"
    assert result["success_claim_allowed"] is False
    assert "invalid_expected_step_ids" in {issue["code"] for issue in result["issues"]}


def test_receipt_evaluator_validates_status_even_without_expected_step_ids():
    result = evaluate_execution_evidence([
        {"step_id": "a", "status": "complete", "verified": True},
    ])
    assert result["state"] == "needs_attention"
    assert result["success_claim_allowed"] is False
    assert "invalid_step_status" in {issue["code"] for issue in result["issues"]}


def test_receipt_evaluator_returns_auditable_step_id_sets():
    result = evaluate_execution_evidence([
        {"step_id": "a", "status": "completed", "verified": True},
        {"step_id": "b", "status": "failed", "verified": False},
        {"step_id": "c", "status": "running", "verified": False},
    ])
    assert result["verified_step_ids"] == ["a"]
    assert result["failed_step_ids"] == ["b"]
    assert result["unverified_step_ids"] == ["c"]


def test_receipt_evaluator_bounds_expected_step_and_receipt_counts():
    too_many_ids = [f"s{i}" for i in range(1001)]
    result = evaluate_execution_evidence([], expected_step_ids=too_many_ids)
    assert result["state"] == "needs_attention"
    assert "expected_step_count_exceeds_limit" in {issue["code"] for issue in result["issues"]}
    too_many_receipts = [
        {"step_id": f"s{i}", "status": "pending", "verified": False}
        for i in range(2001)
    ]
    receipt_result = evaluate_execution_evidence(too_many_receipts)
    assert receipt_result["state"] == "needs_attention"
    assert "receipt_count_exceeds_limit" in {issue["code"] for issue in receipt_result["issues"]}


def test_mission_outcome_handles_missing_or_invalid_plan_steps():
    from autonomous_task_intelligence import evaluate_mission_outcome
    result = evaluate_mission_outcome(SimpleNamespace(steps=None), "Research topic", [])
    assert result["state"] == "needs_attention"
    assert result["success_claim_allowed"] is False
    assert result["execution_authorized"] is False


def test_capability_assessment_rejects_duplicate_step_ids():
    duplicate = _step("same")
    second = _step("same", title="Verify result")
    result = assess_plan(
        _plan(duplicate, second),
        {"browser.research_public_web": {
            "platforms": ["browser"],
            "requires_permission": True,
            "requires_approval": False,
        }},
    )
    assert result["decision"] == "blocked"
    assert any(item["reason"] == "duplicate_step_id" for item in result["blocked_steps"])
    assert result["execution_authorized"] is False


def test_capability_assessment_caps_oversized_plan():
    result = assess_plan(
        _plan(*[_step(f"s{i}") for i in range(1001)]),
        {"browser.research_public_web": {
            "platforms": ["browser"],
            "requires_permission": True,
            "requires_approval": False,
        }},
    )
    assert result["decision"] == "blocked"
    assert any(item["reason"] == "plan_step_limit_exceeded" for item in result["blocked_steps"])
