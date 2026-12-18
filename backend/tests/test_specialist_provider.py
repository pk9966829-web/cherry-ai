from types import SimpleNamespace

import specialist_provider


def test_configured_runner_uses_server_provider_and_returns_worker_adapter(monkeypatch, tmp_path):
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

    store = SimpleNamespace(database_path=":memory:")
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


def test_configured_runner_fails_when_no_provider(monkeypatch, tmp_path):
    monkeypatch.setattr(specialist_provider, "_provider_candidates", lambda: [])
    try:
        specialist_provider.configured_specialist_runner(store=SimpleNamespace(database_path=":memory:"), task={"goal": "x"})
    except RuntimeError as exc:
        assert "No specialist model provider" in str(exc)
    else:
        raise AssertionError("missing provider was accepted")
