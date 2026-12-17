from types import SimpleNamespace

import planner


def test_action_planner_uses_task_route_and_keeps_provider_failover(monkeypatch):
    providers = [
        {"name": "default", "model": "general-model", "base_url": "https://default.invalid/v1", "api_key": "a"},
        {"name": "coding", "model": "code-model", "base_url": "https://coding.invalid/v1", "api_key": "b"},
        {"name": "research", "model": "research-model", "base_url": "https://research.invalid/v1", "api_key": "c"},
    ]
    calls = []
    opened = []

    class FakeCompletions:
        def create(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"plan": {}}'))])

    class FakeOpenAI:
        def __init__(self, *, api_key, base_url, timeout, max_retries):
            self.chat = SimpleNamespace(completions=FakeCompletions())
            self.base_url = base_url
            opened.append(base_url)

    monkeypatch.setattr(planner, "_provider_candidates", lambda: providers)
    monkeypatch.setattr(planner, "_system_prompt", lambda _message: "test")
    monkeypatch.setenv("VOSI_MODEL_ROUTE_CODING", "coding")
    monkeypatch.setitem(__import__("sys").modules, "openai", SimpleNamespace(OpenAI=FakeOpenAI))

    result = planner._call_model("Debug this Python code")

    assert result == {"plan": {}}
    # The first request uses the coding model selected by the task route.
    assert calls[0]["messages"][1]["content"] == "Debug this Python code"
    assert opened == ["https://coding.invalid/v1"]
    assert providers[0]["name"] == "default"  # routing does not mutate shared provider config


def test_action_planner_falls_back_after_routed_provider_failure(monkeypatch):
    providers = [
        {"name": "default", "model": "general-model", "base_url": "https://default.invalid/v1", "api_key": "a"},
        {"name": "coding", "model": "code-model", "base_url": "https://coding.invalid/v1", "api_key": "b"},
    ]
    opened = []

    class FakeCompletions:
        def __init__(self, base_url):
            self.base_url = base_url

        def create(self, **kwargs):
            if "coding.invalid" in self.base_url:
                raise RuntimeError("routed provider unavailable")
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"fallback": true}'))])

    class FakeOpenAI:
        def __init__(self, *, api_key, base_url, timeout, max_retries):
            opened.append(base_url)
            self.chat = SimpleNamespace(completions=FakeCompletions(base_url))

    monkeypatch.setattr(planner, "_provider_candidates", lambda: providers)
    monkeypatch.setattr(planner, "_system_prompt", lambda _message: "test")
    monkeypatch.setenv("VOSI_MODEL_ROUTE_CODING", "coding")
    monkeypatch.setitem(__import__("sys").modules, "openai", SimpleNamespace(OpenAI=FakeOpenAI))

    result = planner._call_model("Debug this code")

    assert result == {"fallback": True}
    assert opened == ["https://coding.invalid/v1", "https://default.invalid/v1"]
