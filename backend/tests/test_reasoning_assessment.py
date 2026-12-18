from reasoning_assessment import (
    adaptive_reasoning_budget,
    decide_clarification,
    detect_memory_instruction_conflicts,
    evaluate_evidence_quality,
    evaluate_goal_satisfaction,
    evaluate_semantic_requirement_matching,
)


def test_semantic_requirement_matching_uses_curated_concepts_and_discloses_method():
    requirements = [{"text": "Create a secure desktop application"}]
    result = evaluate_semantic_requirement_matching(
        requirements, [{"step_id": "s1", "title": "Develop a protected Windows computer program"}]
    )
    assert result["coverage_ratio"] == 1.0
    assert result["matches"][0]["match_method"] == "lexical_and_curated_concepts"
    assert result["is_embedding_semantic"] is False


def test_semantic_requirement_matching_bounds_inputs_and_rejects_invalid_collections():
    invalid = evaluate_semantic_requirement_matching("bad", [])
    assert invalid["issues"] == ["invalid_collections"]
    oversized = evaluate_semantic_requirement_matching(
        [{"text": f"Requirement {i}"} for i in range(51)], []
    )
    assert "requirement_limit_applied" in oversized["issues"]


def test_current_instruction_conflict_with_memory_is_reported_not_overridden():
    result = detect_memory_instruction_conflicts(
        "Exclude CSV export from the report.",
        [{"key": "report_format", "content": "Include CSV export in the report."}],
    )
    assert result["requires_clarification"] is True
    assert result["conflicts"][0]["memory_key"] == "report_format"
    assert "current_instruction" in result["conflicts"][0]


def test_memory_conflict_detector_ignores_unrelated_or_malformed_memories():
    result = detect_memory_instruction_conflicts(
        "Disable notifications for the mobile app.",
        [{"content": "Enable backups on the server."}, None],
    )
    assert result["conflicts"] == []


def test_clarification_policy_prioritizes_missing_facts_and_conflicts():
    result = decide_clarification(
        missing_required_fields=["alarm_time"], conflict_count=1, ambiguity_count=0
    )
    assert result["decision"] == "ask_user"
    assert result["blocking_questions"] == ["alarm_time"]
    assert result["execution_authorized"] is False


def test_clarification_policy_reviews_ambiguity_and_irreversible_actions():
    result = decide_clarification(ambiguity_count=1, irreversible_action=True)
    assert result["decision"] == "review_before_action"
    assert "irreversible_action_requires_review" in result["reasons"]


def test_adaptive_reasoning_budget_increases_with_complexity_and_uncertainty():
    light = adaptive_reasoning_budget(complexity_score=0, uncertainty=0.0)
    deep = adaptive_reasoning_budget(complexity_score=7, uncertainty=0.9)
    assert light["tier"] == "light"
    assert deep["tier"] == "deep"
    assert deep["max_reasoning_passes"] > light["max_reasoning_passes"]
    assert deep["advisory_only"] is True


def test_adaptive_reasoning_budget_handles_invalid_and_latency_sensitive_values():
    result = adaptive_reasoning_budget(complexity_score=True, uncertainty=float("nan"), latency_sensitive=True)
    assert result["tier"] == "deep"
    assert result["max_candidate_steps"] <= 10


def test_evidence_quality_rejects_unsafe_and_incomplete_sources():
    result = evaluate_evidence_quality([
        {"url": "http://example.com", "title": "Title", "snippet": "Text"},
        {"url": "https://user:pass@example.com", "title": "Title", "snippet": "Text"},
        {"url": "https://good.example/article", "title": "Useful title", "snippet": "Evidence"},
        {"url": "https://empty.example", "title": "", "snippet": "No title"},
    ])
    assert result["accepted_count"] == 1
    assert "unsafe_or_invalid_source_url" in result["issues"]
    assert "incomplete_source_content" in result["issues"]
    assert result["is_truth_guaranteed"] is False


def test_evidence_quality_rewards_multiple_independent_domains():
    sources = [
        {"url": f"https://site{i}.example/a", "title": f"Title {i}", "snippet": f"Evidence {i}"}
        for i in range(3)
    ]
    result = evaluate_evidence_quality(sources)
    assert result["quality"] == "strong"
    assert result["distinct_domains"] == 3


def test_goal_satisfaction_requires_exactly_one_verified_completed_receipt_per_step():
    result = evaluate_goal_satisfaction(
        ["a", "b"],
        [{"step_id": "a", "status": "completed", "verified": True},
         {"step_id": "b", "status": "completed", "verified": True}],
    )
    assert result["satisfied"] is True
    assert result["execution_authorized"] is False


def test_goal_satisfaction_rejects_missing_duplicate_failed_and_unexpected_receipts():
    result = evaluate_goal_satisfaction(
        ["a", "b"],
        [{"step_id": "a", "status": "completed", "verified": True},
         {"step_id": "a", "status": "completed", "verified": True},
         {"step_id": "extra", "status": "completed", "verified": True}],
    )
    assert result["satisfied"] is False
    assert "missing_receipts" in result["issues"]
    assert "unexpected_receipts" in result["issues"]
    assert "unverified_or_duplicate_receipts" in result["issues"]


def test_goal_satisfaction_fails_closed_on_invalid_inputs_and_limits():
    assert evaluate_goal_satisfaction("a", [])["satisfied"] is False
    assert "evaluation_limit_exceeded" in evaluate_goal_satisfaction(["a"] * 1001, [])["issues"]


def test_evidence_quality_rejects_non_public_ip_literals():
    result = evaluate_evidence_quality([
        {"url": "https://127.0.0.1/private", "title": "Local", "snippet": "Not public"},
        {"url": "https://8.8.8.8/reference", "title": "Public", "snippet": "Public evidence"},
    ])
    assert result["accepted_count"] == 1
    assert result["accepted"][0]["domain"] == "8.8.8.8"
