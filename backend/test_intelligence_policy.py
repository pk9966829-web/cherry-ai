from intelligence_policy import classify_task, order_provider_candidates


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
