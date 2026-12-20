from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from reasoning_runtime import (
    assess_answer_grounding,
    configured_embedding_adapter,
    embedding_configuration,
    rank_hybrid_memories,
)


def test_embedding_configuration_requires_separate_explicit_credentials():
    assert embedding_configuration({}) is None
    assert embedding_configuration({
        "VOSI_EMBEDDING_API_KEY": "key",
        "VOSI_EMBEDDING_BASE_URL": "https://api.example/v1",
        "VOSI_EMBEDDING_MODEL": "embed-small",
    }) == {
        "api_key": "key", "base_url": "https://api.example/v1", "model": "embed-small"
    }


def test_configured_adapter_sends_bounded_text_and_returns_ordered_vectors():
    calls = {}

    class FakeClient:
        def __init__(self, **kwargs):
            calls["client"] = kwargs
            self.embeddings = self

        def create(self, **kwargs):
            calls["request"] = kwargs
            return SimpleNamespace(data=[
                SimpleNamespace(index=1, embedding=[0.0, 1.0]),
                SimpleNamespace(index=0, embedding=[1.0, 0.0]),
            ])

    adapter = configured_embedding_adapter({
        "VOSI_EMBEDDING_API_KEY": "secret",
        "VOSI_EMBEDDING_BASE_URL": "https://embed.example/v1",
        "VOSI_EMBEDDING_MODEL": "embed-v1",
    }, client_factory=FakeClient)
    assert adapter is not None
    assert adapter(["query", "memory"]) == [[1.0, 0.0], [0.0, 1.0]]
    assert calls["request"]["model"] == "embed-v1"
    assert calls["request"]["input"] == ["query", "memory"]
    assert calls["client"]["max_retries"] == 0


def test_hybrid_retrieval_finds_semantic_match_and_keeps_account_scope_caller_owned():
    records = [
        {"content": "The user prefers concise technical explanations.", "updated_at": "2026-12-19T00:00:00Z"},
        {"content": "A completely unrelated gardening note.", "updated_at": "2026-12-19T00:00:00Z"},
    ]

    def embedder(texts, *, timeout_seconds):
        # Query and first memory share a vector despite limited lexical overlap.
        return [[1.0, 0.0], [0.99, 0.01], [0.0, 1.0]]

    result = rank_hybrid_memories("How should responses be phrased?", records, embedder=embedder)
    assert result["method"] == "hybrid"
    assert result["memories"][0]["content"].startswith("The user prefers")
    assert result["execution_authorized"] is False


def test_embedding_failure_falls_back_to_lexical_without_losing_memories():
    result = rank_hybrid_memories(
        "CHERRY AI project", [{"content": "CHERRY AI project preferences"}],
        embedder=lambda *args, **kwargs: (_ for _ in ()).throw(TimeoutError()),
    )
    assert result["method"] == "lexical"
    assert result["memories"]
    assert result["issues"] == ["embedding_fallback_TimeoutError"]


def test_retrieval_deduplicates_content_and_bounds_candidates():
    records = [{"content": "CHERRY AI development"} for _ in range(3)]
    result = rank_hybrid_memories("CHERRY AI", records)
    assert result["candidate_count"] == 1
    assert len(result["memories"]) == 1


def test_freshness_penalizes_old_and_future_dated_memories():
    now = datetime(2026, 12, 20, tzinfo=timezone.utc)
    records = [
        {"content": "CHERRY AI project current", "updated_at": now.isoformat()},
        {"content": "CHERRY AI project old", "updated_at": (now - timedelta(days=900)).isoformat()},
        {"content": "CHERRY AI project future", "updated_at": (now + timedelta(days=5)).isoformat()},
    ]
    result = rank_hybrid_memories("CHERRY AI project", records, now=now)
    scores = {item["content"].split()[-1]: item["retrieval_score"] for item in result["memories"]}
    assert scores["current"] > scores["old"]
    assert "future" not in scores
    assert "future_dated_memory" in result["issues"]


def test_grounding_assessment_requires_verified_non_stale_sources():
    strong = assess_answer_grounding(
        [{"source_ids": ["a"]}, {"source_ids": ["b"]}], ["a", "b"]
    )
    weak = assess_answer_grounding(
        [{"source_ids": ["a"]}, {"source_ids": ["b"]}], ["a", "b"], stale_source_ids=["b"]
    )
    assert strong["band"] == "high"
    assert strong["calibrated_probability"] is False
    # One of two claims is stale: 50% support is below the documented
    # 60% moderate threshold and must remain in the low review band.
    assert weak["band"] == "low"
    assert weak["support_ratio"] == 0.5
    assert weak["review_required"] is True
    assert "stale_source" in weak["issues"]


def test_grounding_fails_closed_for_malformed_or_missing_citations():
    result = assess_answer_grounding(
        [{"source_ids": []}, {"source_ids": ["unknown"]}], ["known"]
    )
    assert result["band"] == "low"
    assert result["review_required"] is True
