from companion_brain import (
    _embedding_cost_budget,
    _match_plan_requirements_with_optional_embeddings,
    _persist_reasoning_artifacts,
)
from reasoning_store import SQLiteReasoningStore


def test_embedding_budget_requires_explicit_price_and_ceiling():
    assert _embedding_cost_budget(["requirement", "step"], {}) is None
    budget = _embedding_cost_budget(
        ["requirement", "step"],
        {
            "VOSI_EMBEDDING_COST_PER_1K_TOKENS_USD": "0.01",
            "VOSI_EMBEDDING_MAX_REQUEST_COST_USD": "0.02",
        },
    )
    assert budget is not None
    assert budget[0] > 0
    assert budget[0] <= budget[1]


def test_plan_embedding_match_is_opt_in_and_requires_cost_budget():
    called = []
    def factory(_env):
        return lambda texts, timeout_seconds=8.0: called.append(texts) or [[1.0, 0.0] for _ in texts]

    requirements = [{"text": "Create a new report"}]
    steps = [{"step_id": "s1", "title": "Create the report"}]
    no_budget = _match_plan_requirements_with_optional_embeddings(
        requirements, steps,
        environ={"VOSI_EMBEDDING_API_KEY": "k"},
        adapter_factory=factory,
    )
    assert no_budget["provider_invoked"] is False
    assert no_budget["fallback_reason"] == "explicit_embedding_cost_budget_required"
    assert called == []

    result = _match_plan_requirements_with_optional_embeddings(
        requirements, steps,
        environ={
            "VOSI_EMBEDDING_COST_PER_1K_TOKENS_USD": "0.01",
            "VOSI_EMBEDDING_MAX_REQUEST_COST_USD": "0.02",
        },
        adapter_factory=factory,
    )
    assert result["method"] == "embedding_cosine"
    assert result["provider_invoked"] is True
    assert result["coverage_ratio"] == 1.0
    assert called and len(called[0]) == 2
    assert result["execution_authorized"] is False


def test_plan_embedding_cost_ceiling_prevents_provider_call():
    called = []
    def factory(_env):
        return lambda texts, timeout_seconds=8.0: called.append(texts) or [[1.0] for _ in texts]

    result = _match_plan_requirements_with_optional_embeddings(
        [{"text": "a" * 1000}],
        [{"step_id": "s1", "title": "b" * 1000}],
        environ={
            "VOSI_EMBEDDING_COST_PER_1K_TOKENS_USD": "10",
            "VOSI_EMBEDDING_MAX_REQUEST_COST_USD": "0.0001",
        },
        adapter_factory=factory,
    )
    assert result["fallback_reason"] == "embedding_cost_ceiling_exceeded"
    assert result["provider_invoked"] is False
    assert called == []


def test_reasoning_artifacts_persist_per_account_and_keep_unverified_sources_unverified(tmp_path):
    store = SQLiteReasoningStore(tmp_path / "reasoning.db")
    plan = [{
        "step_id": "step-1", "title": "Research", "capability": "browser.research_public_web",
        "target_platform": "browser", "arguments": {"query": "private input"},
        "depends_on": [], "expected_outcome": "Sources are collected",
    }]
    sources = [
        {"source_id": "source-1", "url": "https://example.com/article",
         "snippet": "A bounded evidence snippet.", "verified": True},
        {"source_id": "bad", "url": "http://localhost/private", "snippet": "unsafe"},
    ]
    first = _persist_reasoning_artifacts(store, "account-a", "mission-1", "Research", plan, sources)
    second = _persist_reasoning_artifacts(store, "account-a", "mission-1", "Research revised", plan, [])
    assert first["plan_revision"] == 1
    assert first["evidence_saved"] == 1
    assert first["evidence_rejected"] == 1
    assert second["plan_revision"] == 2
    revisions = store.list_plan_revisions("account-a", "mission-1")
    assert [item["revision"] for item in revisions] == [1, 2]
    assert "arguments" not in revisions[0]["snapshot"]["steps"][0]
    evidence = store.list_evidence("account-a", "mission-1")
    assert len(evidence) == 1
    assert evidence[0]["verified"] is False
    assert store.list_plan_revisions("account-b", "mission-1") == []
    assert store.list_evidence("account-b", "mission-1") == []


def test_reasoning_artifact_persistence_requires_account_and_mission_identity(tmp_path):
    result = _persist_reasoning_artifacts(
        SQLiteReasoningStore(tmp_path / "reasoning.db"), "", "mission", "goal", [], [],
    )
    assert result["status"] == "skipped"
    assert result["plan_revision_saved"] is False


def test_clarification_context_is_persisted_only_with_memory_consent(tmp_path, monkeypatch):
    import companion_brain

    monkeypatch.setattr(companion_brain, "MEMORY_DB", tmp_path / "companion.db")
    disabled = companion_brain._load_clarification_context(
        "account-a", "shared-chat", False,
        [{"question": "What app?", "answer": "Which one should I use?"}],
        "Calculator",
    )
    assert disabled[1] is None
    assert disabled[2]["status"] == "not_persisted"

    state, repository, status, dirty = companion_brain._load_clarification_context(
        "account-a", "shared-chat", True,
        [{"question": "What app?", "answer": "Which one should I use?"}],
        "Calculator",
    )
    assert status["status"] == "loaded"
    assert dirty is True
    assert state["turns"] == [{"question": "Which one should I use?",
                               "answer": "Calculator"}]

    saved = companion_brain._save_clarification_context(
        repository, "account-a", "shared-chat", state,
        {"decision": "ask_user", "blocking_questions": ["target application"],
         "reasons": ["required_information_missing"]},
        dirty=dirty,
    )
    assert saved["status"] == "saved"
    assert saved["unresolved_count"] == 2

    other = companion_brain.load_clarification_session if hasattr(companion_brain, "load_clarification_session") else None
    assert other is not None
    other_state = other(repository, "account-a", "shared-chat")
    assert other_state["unresolved_fields"] == ["target application", "required_information_missing"]
    assert other(repository, "account-b", "shared-chat")["turns"] == []


def test_clarification_context_does_not_clear_blockers_without_reassessment(tmp_path, monkeypatch):
    import companion_brain

    monkeypatch.setattr(companion_brain, "MEMORY_DB", tmp_path / "companion.db")
    state, repository, _, _ = companion_brain._load_clarification_context(
        "account-a", "session-a", True, [], "Need help",
    )
    saved = companion_brain._save_clarification_context(
        repository, "account-a", "session-a",
        {"turns": [{"question": "Which target?", "answer": "Browser"}],
         "unresolved_fields": ["target application"]},
        None, dirty=True,
    )
    assert saved["persisted"] is True
    loaded = companion_brain.load_clarification_session(repository, "account-a", "session-a")
    assert loaded["unresolved_fields"] == ["target application"]


def test_research_synthesis_preserves_bounded_source_snippets(monkeypatch):
    import companion_brain
    from browser_agent_core import synthesize_research

    monkeypatch.setattr(companion_brain, "_provider_candidates", lambda: [])
    monkeypatch.setattr("browser_agent_core._host_is_public", lambda host: True)
    result = synthesize_research({
        "query": "evidence",
        "sources": [{
            "title": "Example article",
            "url": "https://example.com/article",
            "evidence": "A source excerpt that can be reviewed.",
        }],
    })
    assert result["synthesis_status"] == "evidence_only"
    assert result["sources"][0]["source_id"] == "S1"
    assert result["sources"][0]["snippet"] == "A source excerpt that can be reviewed."


def test_research_sanitizer_preserves_claim_citations_and_normalizes_source_fields():
    from intelligence_policy import sanitize_research_context

    result = sanitize_research_context({
        "query": "research query",
        "summary": "Evidence summary",
        "synthesis_status": "ai_synthesized",
        "key_findings": [{"claim": "Finding one", "source_ids": ["S1"]}],
        "conflicts": [{"description": "Sources disagree", "source_ids": ["S1", "S2"]}],
        "sources": [{
            "id": "S1", "title": "Example", "url": "https://example.com/article",
            "evidence": "Bounded source evidence snippet.",
        }],
    })
    assert result["key_findings"] == ["Finding one [sources: S1]"]
    assert result["conflicts"] == ["Sources disagree [sources: S1, S2]"]
    assert result["sources"] == [{
        "source_id": "S1", "title": "Example", "url": "https://example.com/article",
        "snippet": "Bounded source evidence snippet.",
    }]
