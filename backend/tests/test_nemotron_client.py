from __future__ import annotations

from nemotron_client import NemotronClient, nemotron_base_url, nemotron_config
from nemotron_mock_server import MockNemotronServer


def test_loopback_default_and_public_url_refused():
    assert nemotron_base_url("http://127.0.0.1:8000") == "http://127.0.0.1:8000/v1"
    assert nemotron_base_url("https://integrate.api.nvidia.com/v1") is None
    assert nemotron_base_url("https://integrate.api.nvidia.com/v1", allow_remote=True)


def test_config_prefers_nemotron_env():
    config = nemotron_config({
        "CHERRY_NEMOTRON_BASE_URL": "http://127.0.0.1:8123/v1",
        "CHERRY_NEMOTRON_MODEL": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
        "CHERRY_NEMOTRON_API_KEY": "local-test",
    })
    assert config["base_url"] == "http://127.0.0.1:8123/v1"
    assert "nemotron" in config["model"]


def test_mock_server_plan_and_unreachable_degrades():
    server = MockNemotronServer().start()
    try:
        client = NemotronClient(base_url=server.base_url, model="nvidia/nemotron-3-nano-omni-30b-a3b-reasoning")
        status = client.status()
        assert status["reachable"] is True
        plan = client.plan(jpeg_bytes=b"\xff\xd8fakejpeg", transcript="open notepad")
        assert plan["ok"] is True
        assert plan["steps"][0]["capability"] == "screen.observe"
        assert plan["watching"]
    finally:
        server.stop()

    missing = NemotronClient(base_url="http://127.0.0.1:9/v1", timeout_seconds=0.3)
    degraded = missing.plan(jpeg_bytes=None, transcript="hello")
    assert degraded["degraded"] is True
    assert degraded["steps"] == []
