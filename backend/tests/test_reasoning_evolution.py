from datetime import datetime, timezone, timedelta

from reasoning_evolution import (
    evaluate_claim_support,
    evaluate_end_to_end_mission,
    match_requirements_with_embeddings,
    rank_memory_conflicts_by_provenance,
    refine_unexecuted_plan,
    update_clarification_context,
)


def test_embedding_matching_uses_caller_vectors_and_cosine_similarity():
    result = match_requirements_with_embeddings(
        [{"text": "Create a secure app", "embedding": [1.0, 0.0]}],
        [{"step_id": "s1", "title": "Build protected app", "embedding": [0.99, 0.01]}],
        threshold=0.9,
    )
    assert result["coverage_ratio"] == 1.0
    assert result["matches"][0]["match_method"] == "caller_supplied_embedding_cosine"
    assert result["embedding_provider_invoked"] is False


def test_embedding_matching_rejects_bad_vectors_and_dimension_mismatch():
    result = match_requirements_with_embeddings(
        [{"text": "Need match", "embedding": [1.0, 0.0]},
         {"text": "Missing vector"}],
        [{"step_id": "s1", "title": "Plan", "embedding": [1.0, 0.0, 0.0]}],
    )
    assert result["matches"] == []
    assert len(result["unmatched"]) == 2
    assert "missing_or_invalid_requirement_embedding" in result["issues"]


def test_memory_conflict_priority_uses_provenance_and_recency_without_authority():
    now = datetime(2026, 12, 19, tzinfo=timezone.utc)
    result = rank_memory_conflicts_by_provenance([
        {"source": "model_inferred", "updated_at": now.isoformat(), "text": "old?"},
        {"source": "user_explicit", "updated_at": now.isoformat(), "text": "confirmed"},
    ], now=now)
    assert result["conflicts"][0]["conflict"]["source"] == "user_explicit"
    assert result["conflicts"][0]["memory_is_authoritative"] is False


def test_clarification_context_preserves_unresolved_fields_and_bounds_turn_history():
    prior = {"turns": [{"question": "q", "answer": "a"}] * 12,
             "unresolved_fields": ["time", "location"]}
    result = update_clarification_context(
        prior, question="When?", answer="Tomorrow", resolved_fields=["time"]
    )
    assert result["turn_count"] == 10
    assert result["unresolved_fields"] == ["location"]
    assert result["ready_for_reassessment"] is False


def test_plan_refinement_preserves_completed_steps_and_reports_delta():
    first = {"step_id": "s1", "title": "Completed", "depends_on": []}
    result = refine_unexecuted_plan(
        [first, {"step_id": "s2", "title": "Old", "depends_on": ["s1"]}],
        [first, {"step_id": "s3", "title": "New", "depends_on": ["s1"]}],
        completed_step_ids=["s1"],
    )
    assert result["accepted"] is True
    assert result["added_step_ids"] == ["s3"]
    assert result["removed_step_ids"] == ["s2"]


def test_plan_refinement_rejects_completed_step_mutation_and_dependency_cycles():
    first = {"step_id": "s1", "title": "Done", "depends_on": []}
    changed = {"step_id": "s1", "title": "Changed", "depends_on": []}
    mutation = refine_unexecuted_plan([first], [changed], completed_step_ids=["s1"])
    assert "completed_step_mutation_or_removal" in mutation["issues"]
    cycle = refine_unexecuted_plan(
        [], [{"step_id": "a", "depends_on": ["b"]},
             {"step_id": "b", "depends_on": ["a"]}]
    )
    assert "dependency_cycle" in cycle["issues"]


def test_claim_support_withholds_claims_without_verified_linked_evidence():
    result = evaluate_claim_support(
        [{"text": "Claim A", "evidence_ids": ["e1"]},
         {"text": "Claim B", "evidence_ids": []}],
        [{"evidence_id": "e1", "verified": True, "snippet": "supporting text"}],
    )
    assert result["supported_count"] == 1
    assert result["unsupported"] == ["Claim B"]
    assert result["truth_guaranteed"] is False


def test_claim_support_rejects_unknown_or_unverified_evidence():
    result = evaluate_claim_support(
        [{"text": "Claim", "evidence_ids": ["unknown"]}],
        [{"evidence_id": "e2", "verified": False, "snippet": "not verified"}],
    )
    assert result["supported"] == []
    assert result["unsupported"] == ["Claim"]


def test_end_to_end_mission_requires_receipts_and_claim_evidence():
    result = evaluate_end_to_end_mission(
        ["s1"],
        [{"step_id": "s1", "status": "completed", "verified": True}],
        [{"text": "Finished", "evidence_ids": ["e1"]}],
        [{"evidence_id": "e1", "verified": True, "snippet": "verified output"}],
    )
    assert result["state"] == "verified_complete"
    assert result["success_claim_allowed"] is True
    assert result["execution_authorized"] is False


def test_end_to_end_mission_fails_when_either_receipts_or_claim_evidence_is_missing():
    result = evaluate_end_to_end_mission(
        ["s1"], [], [{"text": "Done", "evidence_ids": []}], []
    )
    assert result["success_claim_allowed"] is False
    assert result["state"] == "incomplete_or_unverified"
