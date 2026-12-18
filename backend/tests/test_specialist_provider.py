from types import SimpleNamespace

import specialist_provider


def test_configured_runner_uses_server_provider_and_returns_worker_adapter(monkeypatch):
    monkeypatch.setattr(specialist_provider, "_provider_candidates", lambda: [{
        "name": "groq", "api_key": "server-secret", "base_url": "https://api.example/v1",
        "model": "test-model",
    }])
    captured = {}
    class FakeOpenAI:
        def __init__(self, **kwargs):
            captured.update(kwargs)
    monkeypatch.setattr(specialist_provider, "OpenAI", FakeOpenAI)
    calls = []
    def fake_run(**kwargs):
        calls.append(kwargs)
        return {"status": "completed"}
    monkeypatch.setattr(specialist_provider, "run_specialist_work_order", fake_run)

    store = object()
    task = {"goal": "Implement code changes"}
    runner, metadata = specialist_provider.configured_specialist_runner(store=store, task=task)
    result = runner(task=task, work_order={"work_order_id": "w1"}, worker_id="worker-1")

    assert captured["api_key"] == "server-secret"
    assert captured["timeout"] == 45.0
    assert captured["max_retries"] == 0
    assert calls[0]["store"] is store
    assert calls[0]["model"] == "test-model"
    assert result["status"] == "completed"
    assert metadata["provider"] == "groq"
    assert "api_key" not in metadata


def test_configured_runner_fails_when_no_provider(monkeypatch):
    monkeypatch.setattr(specialist_provider, "_provider_candidates", lambda: [])
    try:
        specialist_provider.configured_specialist_runner(store=object(), task={"goal": "x"})
    except RuntimeError as exc:
        assert "No specialist model provider" in str(exc)
    else:
        raise AssertionError("missing provider was accepted")


def test_configured_runner_skips_uninitializable_provider_and_keeps_ordered_fallbacks(monkeypatch):
    monkeypatch.setattr(specialist_provider, "_provider_candidates", lambda: [
        {"name": "broken", "api_key": "secret-one", "base_url": "https://one.invalid/v1", "model": "m1"},
        {"name": "healthy", "api_key": "secret-two", "base_url": "https://two.invalid/v1", "model": "m2"},
        {"name": "backup", "api_key": "secret-three", "base_url": "https://three.invalid/v1", "model": "m3"},
    ])
    monkeypatch.setattr(specialist_provider, "order_providers_for_task",
        lambda goal, providers: (providers, "coding", "broken"))
    initialized = []
    class FakeOpenAI:
        def __init__(self, **kwargs):
            initialized.append(kwargs["api_key"])
            if kwargs["api_key"] == "secret-one":
                raise RuntimeError("provider initialization failure")
    monkeypatch.setattr(specialist_provider, "OpenAI", FakeOpenAI)
    calls = []
    monkeypatch.setattr(specialist_provider, "run_specialist_work_order",
        lambda **kwargs: calls.append(kwargs) or {"status": "completed"})
    runner, metadata = specialist_provider.configured_specialist_runner(
        store=object(), task={"goal": "Implement code changes"})
    result = runner(task={"goal": "Implement code changes"},
                    work_order={"work_order_id": "w1"}, worker_id="worker-1")
    assert initialized == ["secret-one", "secret-two", "secret-three"]
    assert calls[0]["model"] == "m2"
    assert calls[0]["fallback_clients"][0][1] == "m3"
    assert metadata["provider"] == "healthy"
    assert metadata["fallback_count"] == 1
    assert "secret" not in str(metadata)
    assert result["status"] == "completed"
