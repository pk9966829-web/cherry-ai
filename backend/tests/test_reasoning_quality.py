from reasoning_quality import (
    assess_reasoning_confidence,
    detect_instruction_conflicts,
    detect_plan_ambiguities,
    evaluate_goal_coverage,
    evaluate_plan_coherence,
    extract_goal_requirements,
)


def test_extract_goal_requirements_classifies_constraints_verification_and_deliverables():
    result = extract_goal_requirements(
        "Build a desktop assistant. It must preserve the current UI. "
        "Verify Android and Windows builds."
    )
    assert result["count"] == 3
    assert [item["kind"] for item in result["requirements"]] == [
        "deliverable", "constraint", "verification"
    ]


def test_extract_goal_requirements_deduplicates_and_bounds_clauses():
    result = extract_goal_requirements(
        "Create a report; Create a report; Include three charts; Export a PDF",
        max_requirements=2,
    )
    assert result["count"] == 2
    assert result["truncated"] is True


def test_extract_goal_requirements_handles_empty_and_invalid_limits():
    assert extract_goal_requirements("   ")["requirements"] == []
    result = extract_goal_requirements("Build the service; Verify the service", max_requirements=True)
    assert result["count"] == 2


def test_goal_coverage_identifies_uncovered_requirements():
    result = evaluate_goal_coverage(
        "Build a desktop assistant. Verify Android compatibility. Preserve existing UI.",
        [
            {"step_id": "build", "title": "Build desktop assistant"},
            {"step_id": "verify", "title": "Verify Android compatibility"},
        ],
    )
    assert len(result["covered"]) == 2
    assert len(result["uncovered"]) == 1
    assert "uncovered_goal_requirements" in result["issues"]
    assert result["coverage_complete"] is False


def test_goal_coverage_reports_full_coverage_without_authorizing_execution():
    result = evaluate_goal_coverage(
        "Build desktop assistant. Verify Android compatibility.",
        ["Build desktop assistant", "Verify Android compatibility"],
    )
    assert result["coverage_ratio"] == 1.0
    assert result["success_claim_allowed"] is True


def test_goal_coverage_rejects_invalid_plan_collection():
    result = evaluate_goal_coverage("Build a desktop assistant", "not a sequence")  # type: ignore[arg-type]
    assert result["success_claim_allowed"] is False
    assert result["issues"] == ["invalid_plan_steps"]


def test_instruction_conflict_detector_finds_opposing_same_subject_directives():
    result = detect_instruction_conflicts(
        "Include CSV export in the final report. Exclude CSV export from the final report."
    )
    assert result["has_conflict"] is True
    assert result["conflicts"][0]["topic"] == "include"
    assert "csv" in result["conflicts"][0]["shared_subject_terms"]


def test_instruction_conflict_detector_does_not_flag_unrelated_opposites():
    result = detect_instruction_conflicts(
        "Enable notifications for the mobile app. Disable backups for the test server."
    )
    assert result["has_conflict"] is False


def test_plan_ambiguity_detector_flags_vague_and_missing_actions():
    result = detect_plan_ambiguities([
        {"step_id": "a", "title": "Handle it somehow"},
        {"step_id": "b", "title": ""},
        {"step_id": "c", "title": "Open browser and verify the settings page"},
    ])
    codes = [item["code"] for item in result["ambiguities"]]
    assert "vague_instruction" in codes
    assert "missing_step_description" in codes
    assert "unclear_action" in codes


def test_plan_coherence_detects_unknown_dependencies_and_cycles():
    unknown = evaluate_plan_coherence([
        {"step_id": "a", "title": "Build service", "depends_on": ["missing"]},
    ])
    assert unknown["coherent"] is False
    assert "unknown_dependency" in unknown["issues"]
    cycle = evaluate_plan_coherence([
        {"step_id": "a", "title": "Build service", "depends_on": ["b"]},
        {"step_id": "b", "title": "Verify service", "depends_on": ["a"]},
    ])
    assert "dependency_cycle" in cycle["issues"]


def test_plan_coherence_returns_deterministic_dependency_order():
    result = evaluate_plan_coherence([
        {"step_id": "c", "title": "Verify service", "depends_on": ["b"]},
        {"step_id": "a", "title": "Build service", "depends_on": []},
        {"step_id": "b", "title": "Configure service", "depends_on": ["a"]},
    ])
    assert result["coherent"] is True
    assert result["topological_order"] == ["a", "b", "c"]


def test_reasoning_confidence_is_explainable_and_never_claims_calibration():
    result = assess_reasoning_confidence(
        goal_coverage={"coverage_ratio": 1.0},
        plan_coherence={"coherent": True},
        ambiguities={"count": 0},
        instruction_conflicts={"count": 0},
        evidence_count=2,
    )
    assert result["confidence_band"] == "high"
    assert result["is_calibrated_probability"] is False
    assert result["requires_clarification"] is False


def test_reasoning_confidence_drops_for_conflicts_and_invalid_signal_types():
    result = assess_reasoning_confidence(
        goal_coverage={"coverage_ratio": 0.4},
        plan_coherence={"coherent": False},
        ambiguities={"count": "many"},
        instruction_conflicts={"count": 2},
        evidence_count=True,
    )
    assert result["confidence_band"] == "low"
    assert result["requires_clarification"] is True
    assert "instructions_conflict" in result["reasons"]
    assert "plan_not_coherent" in result["reasons"]

def test_requirement_extraction_reports_truncation_only_when_items_remain():
    exact = extract_goal_requirements("Build desktop assistant; Verify desktop assistant", max_requirements=2)
    assert exact["truncated"] is False
    duplicate_tail = extract_goal_requirements(
        "Build desktop assistant; Verify desktop assistant; Build desktop assistant",
        max_requirements=2,
    )
    assert duplicate_tail["truncated"] is False
    limited = extract_goal_requirements(
        "Build desktop assistant; Verify desktop assistant; Document desktop assistant",
        max_requirements=2,
    )
    assert limited["truncated"] is True
    empty_limit = extract_goal_requirements("Build desktop assistant", max_requirements=0)
    assert empty_limit["requirements"] == []
    assert empty_limit["truncated"] is True


def test_plan_diagnostics_bound_oversized_collections_and_reject_bad_dependency_types():
    oversized = [{"step_id": str(i), "title": "Build component"} for i in range(1001)]
    assert "plan_step_limit_exceeded" in evaluate_plan_coherence(oversized)["issues"]
    ambiguous = detect_plan_ambiguities([
        {"step_id": "bad", "title": "Build component", "depends_on": "not-a-list"},
    ])
    assert any(item["code"] == "invalid_dependencies" for item in ambiguous["ambiguities"])

def test_reasoning_confidence_rejects_non_finite_coverage_without_crashing():
    result = assess_reasoning_confidence(
        goal_coverage={"coverage_ratio": float("nan")},
        plan_coherence={"coherent": True},
        ambiguities={"count": 0},
        instruction_conflicts={"count": 0},
        evidence_count=1,
    )
    assert result["diagnostic_score"] == 0.55
    assert result["confidence_band"] == "moderate"
    assert result["is_calibrated_probability"] is False

