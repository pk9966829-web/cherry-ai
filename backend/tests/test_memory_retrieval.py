from memory_retrieval import select_relevant_memories


def _memory(content, category="other"):
    return {"content": content, "category": category}


def test_retrieval_ranks_relevant_project_memory_before_recent_unrelated_items():
    memories = [
        _memory("Prefers concise technical answers", "preference"),
        _memory("CHERRY AI Android pairing and device orchestration project", "project"),
        _memory("Uses a morning planning workflow", "workflow"),
    ]

    selected = select_relevant_memories(memories, "Continue work on CHERRY AI Android pairing")

    assert selected[0]["content"].startswith("CHERRY AI Android pairing")
    assert len(selected) == 1


def test_retrieval_is_bounded_and_never_mutates_stored_rows():
    memories = [
        {**_memory(f"CHERRY AI project note number {index}", "project"), "id": index}
        for index in range(30)
    ]
    original = [dict(item) for item in memories]

    selected = select_relevant_memories(memories, "CHERRY AI project", limit=50)

    assert len(selected) == 12
    assert memories == original
    assert selected[0] == memories[0]


def test_retrieval_uses_small_recent_fallback_when_no_terms_match():
    memories = [
        _memory("CHERRY AI desktop automation"),
        _memory("Android pairing verification"),
        _memory("Personal memory settings"),
        _memory("Specialist worker queue"),
        _memory("Browser research workflow"),
        _memory("Older note outside fallback window"),
    ]

    selected = select_relevant_memories(memories, "Can you help me?")

    assert [item["content"] for item in selected] == [
        "CHERRY AI desktop automation",
        "Android pairing verification",
        "Personal memory settings",
        "Specialist worker queue",
        "Browser research workflow",
    ]


def test_retrieval_handles_empty_and_malformed_inputs():
    assert select_relevant_memories([], "CHERRY AI") == []
    assert select_relevant_memories(None, "CHERRY AI") == []
    assert select_relevant_memories([None, _memory("CHERRY AI project")], "CHERRY AI") == [
        _memory("CHERRY AI project")
    ]


def test_retrieval_ties_preserve_existing_recency_order():
    memories = [
        _memory("CHERRY AI desktop project"),
        _memory("CHERRY AI Android project"),
    ]

    selected = select_relevant_memories(memories, "CHERRY AI project")

    assert selected == memories


def test_category_hint_alone_never_returns_unrelated_memory_content():
    memories = [
        _memory("Prefers short answers", "project"),
        _memory("CHERRY AI Android project architecture", "project"),
    ]

    selected = select_relevant_memories(memories, "Continue the project")

    assert [item["content"] for item in selected] == [
        "CHERRY AI Android project architecture"
    ]


def test_exact_phrase_match_ranks_above_scattered_token_overlap():
    memories = [
        _memory("Android pairing is one part of a larger project"),
        _memory("CHERRY AI Android pairing"),
    ]

    selected = select_relevant_memories(memories, "CHERRY AI Android pairing")

    assert selected[0]["content"] == "CHERRY AI Android pairing"


def test_confidence_is_a_bounded_tiebreaker_not_a_relevance_override():
    memories = [
        {**_memory("CHERRY AI Android pairing project"), "confidence": 0.1},
        {**_memory("CHERRY AI Android pairing project"), "confidence": 0.95},
    ]

    selected = select_relevant_memories(memories, "CHERRY AI Android pairing project")

    assert selected[0]["confidence"] == 0.95
    assert len(selected) == 2


def test_missing_or_invalid_confidence_keeps_legacy_memory_compatible():
    memories = [
        _memory("CHERRY AI Android project"),
        {**_memory("CHERRY AI desktop project"), "confidence": float("nan")},
    ]

    selected = select_relevant_memories(memories, "CHERRY AI project")

    assert len(selected) == 2
    assert selected[0]["content"] == memories[0]["content"]
