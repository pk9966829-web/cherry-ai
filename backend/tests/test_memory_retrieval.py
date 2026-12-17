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
