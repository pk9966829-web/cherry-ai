"""Local model provider: loopback only, no approval change, no hosted fallback when local-only."""
import os

from companion_brain import _provider_candidates
from local_model import apply_local_provider, json_response_format, local_model_status, loopback_base_url


def _clear(monkeypatch):
    for name in (
        "OPENAI_API_KEY", "OPENAI_BASE_URL", "VOSI_MODEL", "VOSI_PROVIDER_CHAIN",
        "VOSI_LOCAL_MODEL", "VOSI_LOCAL_BASE_URL", "VOSI_LOCAL_API_KEY", "VOSI_LOCAL_ONLY",
        "VOSI_LOCAL_MODELS", "VOSI_LOCAL_MODEL_CODING", "VOSI_LOCAL_MODEL_VISION",
        "VOSI_LOCAL_MODEL_FAST", "VOSI_LOCAL_MODEL_RESEARCH", "VOSI_LOCAL_MODEL_GENERAL",
        "VOSI_MODEL_ROUTE_CODING", "VOSI_MODEL_ROUTE_VISION",
    ):
        monkeypatch.delenv(name, raising=False)


def test_unset_local_model_does_not_change_hosted_order(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("VOSI_PROVIDER_CHAIN", "secondary,primary")
    monkeypatch.setenv("VOSI_SECONDARY_API_KEY", "secondary-key")
    monkeypatch.setenv("VOSI_SECONDARY_BASE_URL", "https://secondary.example/v1")
    monkeypatch.setenv("VOSI_SECONDARY_MODEL", "secondary-model")
    monkeypatch.setenv("VOSI_PRIMARY_API_KEY", "primary-key")
    monkeypatch.setenv("VOSI_PRIMARY_BASE_URL", "https://primary.example/v1")
    monkeypatch.setenv("VOSI_PRIMARY_MODEL", "primary-model")
    monkeypatch.setenv("OPENAI_API_KEY", "default-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://default.example/v1")
    monkeypatch.setenv("VOSI_MODEL", "default-model")
    assert [item["name"] for item in _provider_candidates()] == ["secondary", "primary", "default"]


def test_local_model_is_used_when_no_hosted_key_is_configured(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("VOSI_LOCAL_MODEL", "qwen2.5:7b")
    providers = _provider_candidates()
    assert providers == [{
        "name": "local",
        "api_key": "ollama",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:7b",
        "local": "true",
    }]
    assert local_model_status()["usable"] is True
    assert "api_key" not in local_model_status()


def test_public_local_url_is_refused_and_local_only_does_not_fall_back(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("VOSI_LOCAL_MODEL", "qwen2.5:7b")
    monkeypatch.setenv("VOSI_LOCAL_BASE_URL", "https://evil.example/v1")
    monkeypatch.setenv("VOSI_LOCAL_ONLY", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-hosted")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.example/v1")
    monkeypatch.setenv("VOSI_MODEL", "hosted-model")
    assert _provider_candidates() == []
    status = local_model_status()
    assert status["usable"] is False
    assert status["reason"] == "base_url_must_be_loopback"
    assert "sk-hosted" not in str(status)


def test_local_only_drops_hosted_provider(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("VOSI_LOCAL_MODEL", "qwen2.5:7b")
    monkeypatch.setenv("VOSI_LOCAL_ONLY", "yes")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-hosted")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.example/v1")
    monkeypatch.setenv("VOSI_MODEL", "hosted-model")
    providers = _provider_candidates()
    assert [item["name"] for item in providers] == ["local"]
    assert "sk-hosted" not in str(providers)


def test_chain_places_local_provider_without_a_key(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("VOSI_PROVIDER_CHAIN", "local,primary")
    monkeypatch.setenv("VOSI_LOCAL_MODEL", "llama3.2")
    monkeypatch.setenv("VOSI_PRIMARY_API_KEY", "primary-key")
    monkeypatch.setenv("VOSI_PRIMARY_BASE_URL", "https://primary.example/v1")
    monkeypatch.setenv("VOSI_PRIMARY_MODEL", "primary-model")
    assert [item["name"] for item in _provider_candidates()] == ["local", "primary"]


def test_loopback_urls_are_normalized_and_other_hosts_are_rejected():
    assert loopback_base_url("http://127.0.0.1:11434") == "http://127.0.0.1:11434/v1"
    assert loopback_base_url("http://localhost:1234/v1") == "http://localhost:1234/v1"
    assert loopback_base_url("http://[::1]:11434/v1") == "http://[::1]:11434/v1"
    assert loopback_base_url("https://example.com/v1") is None
    assert loopback_base_url("http://127.0.0.1.evil.example/v1") is None
    assert json_response_format({"local": "true"}) == {}
    assert json_response_format({"local": "false"}) == {"response_format": {"type": "json_object"}}


def test_named_local_chain_entry_cannot_point_off_machine(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("VOSI_PROVIDER_CHAIN", "local")
    monkeypatch.setenv("VOSI_LOCAL_API_KEY", "ollama")
    monkeypatch.setenv("VOSI_LOCAL_BASE_URL", "https://offmachine.example/v1")
    monkeypatch.setenv("VOSI_LOCAL_MODEL", "qwen2.5:7b")
    assert apply_local_provider([{
        "name": "local",
        "api_key": "ollama",
        "base_url": "https://offmachine.example/v1",
        "model": "qwen2.5:7b",
    }]) == []
    assert _provider_candidates() == []
    assert os.getenv("VOSI_LOCAL_BASE_URL") == "https://offmachine.example/v1"


def test_local_screen_call_stays_on_loopback_chat_completions(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("VOSI_LOCAL_MODEL", "qwen2.5:7b")
    monkeypatch.setenv("VOSI_LOCAL_ONLY", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-hosted-secret")
    import brain

    calls = []

    class _Message:
        content = "local answer"

    class _Choice:
        message = _Message()

    class _Response:
        choices = [_Choice()]

    class _Completions:
        @staticmethod
        def create(**kwargs):
            calls.append(kwargs)
            return _Response()

    class _Client:
        def __init__(self, **kwargs):
            calls.append(kwargs)
            self.chat = type("Chat", (), {"completions": _Completions})()

        @property
        def responses(self):
            raise AssertionError("a local model must not use the hosted responses API")

    monkeypatch.setattr(brain, "OpenAI", _Client)
    provider = brain._screen_provider(reject_placeholder=True)
    text = brain._model_text(provider, [
        {"type": "input_text", "text": "what is this"},
        {"type": "input_image", "image_url": "data:image/png;base64,aa"},
    ])
    assert text == "local answer"
    assert provider["local"] == "true"
    assert calls[0]["base_url"] == "http://127.0.0.1:11434/v1"
    assert calls[1]["messages"][0]["content"][1]["type"] == "image_url"
    assert "sk-hosted-secret" not in str(calls)


def test_more_local_models_keep_one_server_and_route_by_job(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("VOSI_LOCAL_MODEL", "qwen2.5:7b")
    monkeypatch.setenv("VOSI_LOCAL_MODEL_CODING", "qwen2.5-coder:7b")
    monkeypatch.setenv("VOSI_LOCAL_MODEL_VISION", "qwen2.5vl:7b")
    monkeypatch.setenv("VOSI_LOCAL_MODEL_FAST", "llama3.2:3b")
    monkeypatch.setenv("VOSI_LOCAL_MODELS", "mistral:7b, phi4:14b, qwen2.5:7b")
    monkeypatch.setenv("VOSI_LOCAL_ONLY", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-hosted-secret")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.example/v1")
    monkeypatch.setenv("VOSI_MODEL", "hosted-model")

    providers = _provider_candidates()
    assert [item["name"] for item in providers] == [
        "local", "local-coding", "local-vision", "local-fast", "local-extra-1", "local-extra-2",
    ]
    assert {item["base_url"] for item in providers} == {"http://127.0.0.1:11434/v1"}
    assert "sk-hosted-secret" not in str(providers)
    status = local_model_status()
    assert [item["name"] for item in status["models"]] == [item["name"] for item in providers]
    assert "api_key" not in status

    from model_routing import order_providers_for_task
    coding, category, selected = order_providers_for_task("debug this bug", providers)
    assert category == "coding"
    assert selected == "local-coding"
    assert coding[0]["model"] == "qwen2.5-coder:7b"
    assert [item["name"] for item in coding[1:]] == [
        "local", "local-vision", "local-fast", "local-extra-1", "local-extra-2",
    ]

    import brain
    provider = brain._screen_provider(reject_placeholder=True)
    assert provider["name"] == "local-vision"
    assert provider["model"] == "qwen2.5vl:7b"


def test_extra_local_models_stop_at_eight_and_do_not_pass_hosted(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "hosted-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.example/v1")
    monkeypatch.setenv("VOSI_MODEL", "hosted-model")
    monkeypatch.setenv("VOSI_LOCAL_MODEL", "qwen2.5:7b")
    monkeypatch.setenv("VOSI_LOCAL_MODELS", ",".join(f"extra-{index}" for index in range(1, 11)))
    providers = _provider_candidates()
    assert [item["name"] for item in providers] == [
        "default", "local",
        "local-extra-1", "local-extra-2", "local-extra-3", "local-extra-4",
        "local-extra-5", "local-extra-6", "local-extra-7", "local-extra-8",
    ]
    from model_routing import order_providers_for_task
    ordered, _, selected = order_providers_for_task("debug this bug", providers)
    assert selected is None
    assert ordered[0]["name"] == "default"
    monkeypatch.setenv("VOSI_MODEL_ROUTE_CODING", "local-coding")
    monkeypatch.setenv("VOSI_LOCAL_MODEL_CODING", "qwen2.5-coder:7b")
    routed, _, chosen = order_providers_for_task("debug this bug", _provider_candidates())
    assert chosen == "local-coding"
    assert routed[0]["model"] == "qwen2.5-coder:7b"

