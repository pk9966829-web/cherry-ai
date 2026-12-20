import pytest

from reasoning_store import SQLiteClarificationRepository, SQLiteReasoningStore


def test_clarification_sessions_persist_and_are_account_partitioned(tmp_path):
    store = SQLiteReasoningStore(tmp_path / "reasoning.sqlite3")
    store.save_clarification("acct-a", "session-1", {
        "turns": [{"question": str(i), "answer": "answer"} for i in range(14)],
        "unresolved_fields": ["date", "time", "date"],
    })
    saved = store.load_clarification("acct-a", "session-1")
    assert len(saved["turns"]) == 10
    assert saved["unresolved_fields"] == ["date", "time"]
    assert store.load_clarification("acct-b", "session-1") is None


def test_plan_revisions_are_append_only_and_account_scoped(tmp_path):
    store = SQLiteReasoningStore(tmp_path / "reasoning.sqlite3")
    store.append_plan_revision("acct-a", "mission-1", 1, {"steps": ["a"]})
    store.append_plan_revision("acct-a", "mission-1", 2, {"steps": ["a", "b"]})
    history = store.list_plan_revisions("acct-a", "mission-1")
    assert [item["revision"] for item in history] == [1, 2]
    assert history[-1]["snapshot"]["steps"] == ["a", "b"]
    assert store.list_plan_revisions("acct-b", "mission-1") == []
    with pytest.raises(Exception):
        store.append_plan_revision("acct-a", "mission-1", 2, {"steps": ["mutated"]})


def test_plan_revision_history_is_bounded(tmp_path):
    store = SQLiteReasoningStore(tmp_path / "reasoning.sqlite3")
    for revision in range(1, 54):
        store.append_plan_revision("acct", "mission", revision, {"revision": revision})
    history = store.list_plan_revisions("acct", "mission", 100)
    assert len(history) == 50
    assert history[0]["revision"] == 4


def test_evidence_is_immutable_versioned_and_tenant_scoped(tmp_path):
    store = SQLiteReasoningStore(tmp_path / "reasoning.sqlite3")
    first = store.save_evidence("acct-a", "mission", {
        "source_id": "s1", "url": "https://example.org/report", "snippet": "First excerpt", "verified": True,
    })
    second = store.save_evidence("acct-a", "mission", {
        "source_id": "s1", "url": "https://example.org/report", "snippet": "Changed excerpt", "verified": False,
    })
    assert first["content_hash"] != second["content_hash"]
    records = store.list_evidence("acct-a", "mission")
    assert len(records) == 2
    assert store.list_evidence("acct-b", "mission") == []


@pytest.mark.parametrize("url", [
    "http://example.org", "https://localhost/a", "https://127.0.0.1/a",
    "https://user:pass@example.org/a", "https://example.org:444/a", "https://router.local/a",
])
def test_evidence_store_rejects_unsafe_source_urls(tmp_path, url):
    store = SQLiteReasoningStore(tmp_path / "reasoning.sqlite3")
    with pytest.raises(ValueError):
        store.save_evidence("acct", "mission", {
            "source_id": "s", "url": url, "snippet": "text", "verified": True,
        })


def test_evidence_store_rejects_non_finite_json_and_oversized_artifacts(tmp_path):
    store = SQLiteReasoningStore(tmp_path / "reasoning.sqlite3")
    with pytest.raises(ValueError):
        store.append_plan_revision("acct", "mission", 1, {"bad": float("nan")})
    with pytest.raises(ValueError):
        store.append_plan_revision("acct", "mission", 1, {"payload": "x" * 1_000_001})
    saved = store.save_clarification("acct", "session", {"turns": [{"question": "x" * 20000, "answer": "ok"}]})
    assert len(saved["turns"][0]["question"]) == 500


def test_sqlite_clarification_repository_implements_platform_contract(tmp_path):
    from reasoning_platform import load_clarification_session, save_clarification_session

    repository = SQLiteClarificationRepository(tmp_path / "reasoning.sqlite3")
    saved = save_clarification_session(repository, "account", "session", {
        "turns": [{"question": "Which date?", "answer": "Tomorrow"}],
        "unresolved_fields": ["location"],
    })
    loaded = load_clarification_session(repository, "account", "session")
    assert saved["turns"] == loaded["turns"]
    assert loaded["unresolved_fields"] == ["location"]
