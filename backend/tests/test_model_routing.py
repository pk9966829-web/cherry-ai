from model_routing import classify_task, order_providers_for_task


def _providers():
    return [
        {"name": "default", "model": "general-model", "base_url": "https://default.invalid/v1", "api_key": "secret-a"},
        {"name": "coding", "model": "code-model", "base_url": "https://coding.invalid/v1", "api_key": "secret-b"},
        {"name": "research", "model": "research-model", "base_url": "https://research.invalid/v1", "api_key": "secret-c"},
    ]


def test_classify_task_selects_specialist_categories():
    assert classify_task("Debug this Python code and fix the bug") == "coding"
    assert classify_task("Research sources and compare citations") == "research"
    assert classify_task("Analyze this screenshot") == "vision"
    assert classify_task("Tell me a joke") == "general"


def test_configured_task_route_moves_provider_first_and_preserves_failover():
    original = _providers()
    ordered, category, selected = order_providers_for_task(
        "Debug this code",
        original,
        {"coding": "coding"},
    )

    assert category == "coding"
    assert selected == "coding"
    assert [item["name"] for item in ordered] == ["coding", "default", "research"]
    assert [item["name"] for item in original] == ["default", "coding", "research"]


def test_missing_route_target_falls_back_to_default_provider_order():
    ordered, category, selected = order_providers_for_task(
        "Research sources and compare citations",
        _providers(),
        {"research": "not-configured"},
    )

    assert category == "research"
    assert selected is None
    assert [item["name"] for item in ordered] == ["default", "coding", "research"]


def test_unconfigured_route_preserves_failover_order():
    ordered, category, selected = order_providers_for_task("Debug code", _providers(), {})

    assert category == "coding"
    assert selected is None
    assert [item["name"] for item in ordered] == ["default", "coding", "research"]


def test_empty_provider_list_is_safe():
    ordered, category, selected = order_providers_for_task("Research sources", [])

    assert ordered == []
    assert category == "research"
    assert selected is None


def test_classifier_uses_word_boundaries_to_avoid_substring_false_positives():
    assert classify_task("Please encode this file") == "general"
    assert classify_task("The screen is frozen") == "vision"
