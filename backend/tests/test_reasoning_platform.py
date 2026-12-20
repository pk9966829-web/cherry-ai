from reasoning_platform import (
    build_evidence_ledger, detect_cross_source_contradictions,
    evaluate_unified_mission_reasoning, match_requirements_with_embeddings,
    normalize_clarification_session, refine_plan_with_history,
    save_clarification_session, load_clarification_session,
)


def _step(step_id, title, depends_on=()):
    return {"step_id": step_id, "title": title, "depends_on": list(depends_on)}


def test_embedding_adapter_is_bounded_and_falls_back_when_cost_exceeds_ceiling():
    calls = []
    def embed(texts, *, timeout_seconds):
        calls.append((texts, timeout_seconds))
        return [[1.0, 0.0], [1.0, 0.0]]
    result = match_requirements_with_embeddings(["Create a report"], [_step("a", "Create a report")],
                                                embedder=embed, estimated_cost_usd=0.03, max_cost_usd=0.01)
    assert result["method"] == "lexical_fallback"
    assert calls == []


def test_embedding_adapter_validates_dimensions_and_returns_semantic_matches():
    def embed(texts, *, timeout_seconds):
        return [[1.0, 0.0], [0.99, 0.01]]
    result = match_requirements_with_embeddings(["Make a summary"], [_step("a", "Create a concise overview")],
                                                embedder=embed, threshold=0.9)
    assert result["method"] == "embedding_cosine"
    assert result["matches"][0]["step_id"] == "a"
    assert result["execution_authorized"] is False


def test_embedding_adapter_rejects_invalid_vectors_and_uses_lexical_fallback():
    result = match_requirements_with_embeddings(["Build a service"], [_step("a", "Build service")],
                                                embedder=lambda *_args, **_kwargs: [[float("nan")], [1.0]])
    assert result["method"] == "lexical_fallback"
    assert result["fallback_reason"] == "ValueError"


def test_clarification_session_is_bounded_and_account_scoped():
    class Store:
        def __init__(self): self.data = {}
        def load(self, account_id, session_id): return self.data.get((account_id, session_id))
        def save(self, account_id, session_id, state): self.data[(account_id, session_id)] = dict(state)
    store = Store()
    state = normalize_clarification_session({"turns": [{"question": str(i), "answer": "ok"} for i in range(20)],
                                             "unresolved_fields": ["date", "time", "date"]})
    assert len(state["turns"]) == 10
    assert state["unresolved_fields"] == ["date", "time"]
    save_clarification_session(store, "account-a", "session-1", state)
    assert load_clarification_session(store, "account-a", "session-1")["turns"][-1]["question"] == "19"
    assert load_clarification_session(store, "account-b", "session-1")["turns"] == []


def test_plan_refinement_preserves_completed_steps_and_records_revision():
    old = [_step("a", "Build service"), _step("b", "Verify service", ["a"])]
    changed = [_step("a", "Build something else"), _step("b", "Verify service", ["a"])]
    rejected = refine_plan_with_history(old, changed, completed_step_ids=["a"])
    assert rejected["accepted"] is False
    accepted = refine_plan_with_history(old, old + [_step("c", "Publish report", ["b"])],
                                        completed_step_ids=["a"])
    assert accepted["accepted"] is True
    assert accepted["added_step_ids"] == ["c"]
    assert len(accepted["history"]) == 1


def test_evidence_ledger_links_claims_to_verified_sources_and_fingerprints_content():
    sources = [{"source_id": "s1", "url": "https://example.org/report", "snippet": "Evidence excerpt",
                "verified": True}]
    ledger = build_evidence_ledger(sources, [{"text": "The report says X", "source_ids": ["s1"]},
                                             {"text": "Unsupported assertion", "source_ids": ["missing"]}])
    assert ledger["claims"] == [
        {
            "text": "The report says X",
            "source_ids": ["s1"],
            "supported": True,
            "source_hashes": [ledger["sources"][0]["sha256"]],
        },
        {
            "text": "Unsupported assertion",
            "source_ids": ["missing"],
            "supported": False,
            "source_hashes": [],
        },
    ]
    assert ledger["unsupported_claims"] == ["Unsupported assertion"]
    assert ledger["all_claims_supported"] is False
    assert len(ledger["sources"][0]["sha256"]) == 64
    assert ledger["truth_guaranteed"] is False


def test_contradiction_detection_requires_same_explicit_topic_and_opposing_positions():
    result = detect_cross_source_contradictions([
        {"topic": "policy X permits Y", "stance": "supports", "source_id": "a", "domain": "a.example"},
        {"topic": "policy X permits Y", "stance": "opposes", "source_id": "b", "domain": "b.example"},
    ])
    assert result["review_required"] is True
    assert result["contradictions"][0]["distinct_domains"] == 2
    assert result["independence_proven"] is False


def test_unified_mission_evaluator_never_claims_success_without_receipts_and_evidence():
    result = evaluate_unified_mission_reasoning(
        "Build service. Verify service.",
        [_step("a", "Build service"), _step("b", "Verify service", ["a"])],
        expected_step_ids=["a", "b"],
        receipts=[{"step_id": "a", "status": "completed", "verified": True}],
        claims=[{"text": "The service is ready", "source_ids": ["s1"]}],
        evidence_sources=[{"source_id": "s1", "url": "https://example.org/x",
                           "snippet": "Verified result", "verified": True}],
    )
    assert result["status"] == "review_required"
    assert "execution_receipts_incomplete" in result["blockers"]
    assert result["execution_authorized"] is False


def test_claim_requires_every_unique_reference_to_be_verified():
    sources = [{"source_id": "s1", "url": "https://example.org/a", "snippet": "Verified", "verified": True}]
    result = build_evidence_ledger(sources, [
        {"text": "Claim with a missing citation", "source_ids": ["s1", "missing"]},
        {"text": "Claim with duplicate citations", "source_ids": ["s1", "s1"]},
    ])
    assert result["all_claims_supported"] is False
    assert result["unsupported_claims"]


def test_conflicting_reuse_of_source_id_is_not_silently_overwritten():
    sources = [
        {"source_id": "same", "url": "https://example.org/a", "snippet": "A", "verified": True},
        {"source_id": "same", "url": "https://example.org/b", "snippet": "B", "verified": True},
    ]
    result = build_evidence_ledger(sources, [{"text": "Claim", "source_ids": ["same"]}])
    assert result["all_claims_supported"] is False
    assert "conflicting_source_id" in result["issues"]


def test_same_source_disagreement_is_not_misreported_as_independent_contradiction():
    result = detect_cross_source_contradictions([
        {"topic": "claim X", "stance": "supports", "source_id": "one", "domain": "a.example"},
        {"topic": "claim X", "stance": "opposes", "source_id": "one", "domain": "a.example"},
    ])
    assert result["contradictions"] == []
    assert result["self_conflicts"][0]["sources"] == ["one"]
    assert result["review_required"] is True


def test_unified_evaluator_requires_exact_plan_receipt_identity_and_reviews_contradictions():
    result = evaluate_unified_mission_reasoning(
        "Build service. Verify service.",
        [_step("a", "Build service"), _step("b", "Verify service", ["a"])],
        expected_step_ids=["a"],
        receipts=[{"step_id": "a", "status": "completed", "verified": True}],
        assertions=[
            {"topic": "service is ready", "stance": "supports", "source_id": "s1", "domain": "a.example"},
            {"topic": "service is ready", "stance": "opposes", "source_id": "s2", "domain": "b.example"},
        ],
    )
    assert result["status"] == "review_required"
    assert "expected_step_set_mismatch" in result["blockers"]
    assert "source_contradictions_need_review" in result["blockers"]
    assert result["execution_authorized"] is False
