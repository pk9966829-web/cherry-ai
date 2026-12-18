from intelligence_policy import classify_task, order_provider_candidates, select_relevant_memories


def test_classifies_complex_repository_work_as_high_reasoning():
    profile = classify_task(
        "Perform a comprehensive repository audit, implement multiple fixes, "
        "run the full test suite, verify the results, and recover any failures."
    )
    assert profile.category == "coding"
    assert profile.reasoning_tier == "high"
    assert profile.complexity_score >= 4


def test_classifies_simple_conversation_as_fast():
    profile = classify_task("Hi, how are you?")
    assert profile.category == "conversation"
    assert profile.reasoning_tier == "low"
    assert profile.latency_tier == "fast"


def test_detects_multimodal_requirements():
    profile = classify_task("Analyze this screenshot and transcribe the audio")
    assert "vision" in profile.modalities
    assert "audio" in profile.modalities


def test_provider_order_is_unchanged_without_metadata():
    providers = [
        {"name": "first", "model": "model-a"},
        {"name": "second", "model": "model-b"},
    ]
    assert order_provider_candidates(providers, "Explain this briefly") == providers


def test_explicit_task_metadata_prefers_matching_specialist():
    providers = [
        {"name": "general", "model": "general-model"},
        {"name": "coder", "model": "code-model"},
    ]
    env = {
        "VOSI_GENERAL_TASKS": "conversation,general",
        "VOSI_CODER_TASKS": "coding",
        "VOSI_CODER_REASONING_TIER": "advanced",
    }
    ordered = order_provider_candidates(providers, "Debug this Python function", env)
    assert [provider["name"] for provider in ordered] == ["coder", "general"]


def test_metadata_never_discards_fallback_providers():
    providers = [
        {"name": "vision", "model": "vision-model"},
        {"name": "fallback", "model": "text-model"},
    ]
    env = {"VOSI_VISION_MODALITIES": "vision"}
    ordered = order_provider_candidates(providers, "Write a short email", env)
    assert {provider["name"] for provider in ordered} == {"vision", "fallback"}


def test_priority_is_bounded_and_stable():
    providers = [
        {"name": "a", "model": "a"},
        {"name": "b", "model": "b"},
    ]
    env = {"VOSI_B_PRIORITY": "999999"}
    ordered = order_provider_candidates(providers, "Hello", env)
    assert ordered[0]["name"] == "b"


def test_non_string_input_is_safe():
    profile = classify_task(None)  # type: ignore[arg-type]
    assert profile.category == "conversation"



def test_memory_retrieval_prefers_relevant_project_context():
    memories = [
        {"category": "project", "content": "CHERRY AI uses a FastAPI backend and Windows desktop client."},
        {"category": "preference", "content": "The user prefers concise email drafts."},
        {"category": "goal", "content": "Build an Android companion application."},
    ]
    selected = select_relevant_memories(memories, "Help me debug the FastAPI backend")
    assert selected
    assert "FastAPI" in selected[0]["content"]
    assert len(selected) == 1


def test_memory_retrieval_does_not_inject_unrelated_records():
    memories = [
        {"category": "preference", "content": "Prefers concise writing."},
        {"category": "project", "content": "Maintains a Python desktop application."},
    ]
    assert select_relevant_memories(memories, "What is the weather?") == []


def test_memory_retrieval_is_bounded_and_preserves_recent_tie_order():
    memories = [
        {"category": "project", "content": "Python backend development"},
        {"category": "project", "content": "Python backend testing"},
    ] * 12
    selected = select_relevant_memories(memories, "Python backend", limit=50)
    assert len(selected) <= 20
    assert selected[0] == memories[0]



def test_memory_retrieval_does_not_fall_back_to_recent_items_for_empty_query():
    memories = [
        {"category": "project", "content": "CHERRY AI backend architecture"},
        {"category": "preference", "content": "Prefers concise writing"},
    ]
    assert select_relevant_memories(memories, "the and or") == []
    assert select_relevant_memories(memories, "!!!") == []


def test_memory_retrieval_handles_invalid_limit_and_zero_limit():
    memories = [{"category": "project", "content": "Python backend"}]
    assert select_relevant_memories(memories, "Python backend", limit="bad") == memories
    assert select_relevant_memories(memories, "Python backend", limit=0) == []


def test_memory_retrieval_ignores_malformed_records():
    memories = [None, "not a memory", {"category": "project", "content": "Python backend"}]
    selected = select_relevant_memories(memories, "Python backend")
    assert selected == [{"category": "project", "content": "Python backend"}]



def test_memory_retrieval_matches_inflected_words():
    memories = [
        {"category": "project", "content": "The application is debugging network failures."},
        {"category": "preference", "content": "Prefers concise writing."},
    ]
    selected = select_relevant_memories(memories, "debug application network failure")
    assert selected
    assert selected[0] == memories[0]


def test_memory_retrieval_ranks_content_matches_above_category_only_matches():
    memories = [
        {"category": "backend", "content": "Uses a relational database."},
        {"category": "project", "content": "The backend uses Python and FastAPI."},
    ]
    selected = select_relevant_memories(memories, "backend FastAPI")
    assert selected[0] == memories[1]


def test_memory_retrieval_handles_non_string_memory_fields():
    memories = [
        {"category": None, "content": None},
        {"category": "project", "content": "Python application backend"},
    ]
    selected = select_relevant_memories(memories, "Python application")
    assert selected == [memories[1]]
