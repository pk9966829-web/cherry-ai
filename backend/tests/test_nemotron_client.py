from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from nemotron_client import (
    DEFAULT_LIGHTNING_MODEL,
    DEFAULT_NVIDIA_MODEL,
    NVIDIA_HOSTED_BASE_URL,
    FallbackPlanner,
    NemotronClient,
    configured_providers,
    fallback_provider_order,
    model_supports_vision,
    nemotron_base_url,
    provider_config,
    selected_provider,
    vision_model_for,
)
from nemotron_mock_server import MockNemotronServer

OWNER_ENV = {
    "VOSI_PROVIDER_CHAIN": "nvidia,groq",
    "VOSI_NVIDIA_API_KEY": "nvapi-test-not-real",
    "VOSI_NVIDIA_BASE_URL": "https://integrate.api.nvidia.com/v1",
    "VOSI_NVIDIA_MODEL": DEFAULT_LIGHTNING_MODEL,
    "VOSI_GROQ_API_KEY": "groq-test-not-real",
    "VOSI_GROQ_BASE_URL": "https://api.groq.com/openai/v1",
    "VOSI_GROQ_MODEL": "llama-3.1-8b-instant",
}


def test_loopback_and_hosted_nvidia_urls():
    assert nemotron_base_url("http://127.0.0.1:8000") == "http://127.0.0.1:8000/v1"
    assert nemotron_base_url("https://integrate.api.nvidia.com/v1") == NVIDIA_HOSTED_BASE_URL
    assert nemotron_base_url("https://example.com/v1") is None
    assert nemotron_base_url("https://example.com/v1", allow_remote=True)


def test_owner_vosi_chain_is_reused_without_new_key_names():
    providers = configured_providers(OWNER_ENV)
    assert [item["name"] for item in providers] == ["nvidia", "groq"]
    assert selected_provider(OWNER_ENV) == "nvidia"
    assert fallback_provider_order(OWNER_ENV) == ["nvidia", "groq"]
    config = provider_config(OWNER_ENV)
    assert config["base_url"] == NVIDIA_HOSTED_BASE_URL
    assert config["model"] == DEFAULT_LIGHTNING_MODEL
    assert config["text_only"] is True
    assert config["vision_model"] == DEFAULT_NVIDIA_MODEL
    dumped = json.dumps({k: v for k, v in config.items() if k != "api_key"})
    assert "nvapi-test-not-real" not in dumped
    assert "groq-test-not-real" not in dumped


def test_lightning_is_text_only_and_omni_is_vision():
    assert model_supports_vision(DEFAULT_LIGHTNING_MODEL) is False
    assert model_supports_vision(DEFAULT_NVIDIA_MODEL) is True
    assert vision_model_for({"name": "nvidia", "model": DEFAULT_LIGHTNING_MODEL}, OWNER_ENV) == DEFAULT_NVIDIA_MODEL
    custom = dict(OWNER_ENV)
    custom["VOSI_NVIDIA_VISION_MODEL"] = "nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert vision_model_for({"name": "nvidia", "model": DEFAULT_LIGHTNING_MODEL}, custom).endswith("super-vl-120b-a12b")


def test_blank_nvidia_key_is_not_treated_as_configured():
    env = {
        "VOSI_PROVIDER_CHAIN": "nvidia",
        "VOSI_NVIDIA_API_KEY": "",
        "VOSI_NVIDIA_BASE_URL": NVIDIA_HOSTED_BASE_URL,
        "VOSI_NVIDIA_MODEL": DEFAULT_LIGHTNING_MODEL,
    }
    assert configured_providers(env) == []
    client = NemotronClient(env=env)
    status = client.public_status()
    assert "VOSI_NVIDIA_API_KEY" not in json.dumps(status)
    assert "api_key" not in status


def test_mock_server_plan_and_unreachable_degrades():
    server = MockNemotronServer().start()
    try:
        client = NemotronClient(
            base_url=server.base_url,
            model=DEFAULT_NVIDIA_MODEL,
            provider="local",
            env={"VOSI_LOCAL_MODEL": DEFAULT_NVIDIA_MODEL, "VOSI_LOCAL_BASE_URL": server.base_url},
        )
        status = client.status()
        assert status["reachable"] is True
        plan = client.plan(jpeg_bytes=b"\xff\xd8fakejpeg", transcript="open notepad")
        assert plan["ok"] is True
        assert plan["steps"][0]["capability"] == "screen.observe"
        assert plan["watching"]
    finally:
        server.stop()

    missing = NemotronClient(
        base_url="http://127.0.0.1:9/v1",
        timeout_seconds=0.3,
        provider="local",
        env={"VOSI_LOCAL_MODEL": "local-model", "CHERRY_PLANNER_MAX_RETRIES": "1"},
    )
    degraded = missing.plan(jpeg_bytes=None, transcript="hello")
    assert degraded["degraded"] is True
    assert degraded["steps"] == []


class _RateLimitHandler(BaseHTTPRequestHandler):
    hits = 0

    def log_message(self, format, *args):  # noqa: A003
        return

    def do_GET(self):  # noqa: N802
        body = b'{"data":[]}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802
        type(self).hits += 1
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        if type(self).hits == 1:
            self.send_response(429)
            self.send_header("Retry-After", "0")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        payload = {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "speak": "recovered",
                        "watching": [],
                        "steps": [],
                    })
                }
            }]
        }
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_hosted_rate_limit_retries_then_succeeds():
    handler = type("RateLimitHandler", (_RateLimitHandler,), {"hits": 0})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        port = httpd.server_address[1]
        client = NemotronClient(
            base_url=f"http://127.0.0.1:{port}/v1",
            model=DEFAULT_NVIDIA_MODEL,
            api_key="nvapi-test-not-real",
            provider="nvidia",
            env={
                "VOSI_PROVIDER_CHAIN": "nvidia",
                "VOSI_NVIDIA_API_KEY": "nvapi-test-not-real",
                "VOSI_NVIDIA_BASE_URL": f"http://127.0.0.1:{port}/v1",
                "VOSI_NVIDIA_MODEL": DEFAULT_LIGHTNING_MODEL,
                "CHERRY_PLANNER_MAX_RETRIES": "3",
            },
        )
        plan = client.plan(jpeg_bytes=None, transcript="wait", attach_image=False)
        assert plan["ok"] is True
        assert plan["speak"] == "recovered"
        assert handler.hits >= 2
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_text_model_falls_back_to_ocr_when_vision_endpoint_fails(monkeypatch):
    server = MockNemotronServer().start()
    monkeypatch.setattr("nemotron_client.ocr_jpeg_text", lambda *_args, **_kwargs: "Notepad File Edit")
    try:
        planner = FallbackPlanner(env={
            "VOSI_PROVIDER_CHAIN": "nvidia",
            "VOSI_NVIDIA_API_KEY": "nvapi-test-not-real",
            "VOSI_NVIDIA_BASE_URL": server.base_url,
            "VOSI_NVIDIA_MODEL": DEFAULT_LIGHTNING_MODEL,
            "VOSI_NVIDIA_VISION_MODEL": "nvidia/missing-vision-model",
            "CHERRY_PLANNER_MAX_RETRIES": "1",
        })
        # Mock accepts any model id, so force the vision pass to fail by pointing
        # the first call at an unreachable vision URL through a stubbed client.
        original = NemotronClient.plan

        def selective(self, **kwargs):
            if kwargs.get("attach_image"):
                return self._degraded("vision unavailable")
            return original(self, **kwargs)

        monkeypatch.setattr(NemotronClient, "plan", selective)
        result = planner.plan(jpeg_bytes=b"\xff\xd8fakejpeg", transcript="open notepad")
        assert result["ok"] is True
        assert result.get("ocr_fallback") is True
        assert any(item.endswith(":text") for item in result.get("tried") or [])
    finally:
        server.stop()


def test_fallback_keeps_primary_reason_when_chain_is_down():
    planner = FallbackPlanner(env={
        "VOSI_PROVIDER_CHAIN": "nvidia,groq",
        "VOSI_NVIDIA_API_KEY": "nvapi-test-not-real",
        "VOSI_NVIDIA_BASE_URL": "http://127.0.0.1:9/v1",
        "VOSI_NVIDIA_MODEL": DEFAULT_LIGHTNING_MODEL,
        "VOSI_GROQ_API_KEY": "groq-test-not-real",
        "VOSI_GROQ_BASE_URL": "http://127.0.0.1:9/v1",
        "VOSI_GROQ_MODEL": "llama-3.1-8b-instant",
        "CHERRY_PLANNER_MAX_RETRIES": "1",
        "CHERRY_NEMOTRON_TIMEOUT_SECONDS": "0.3",
    })
    result = planner.plan(jpeg_bytes=None, transcript="hello")
    assert result["degraded"] is True
    assert result["steps"] == []
    assert "nvapi-test-not-real" not in json.dumps(result)
