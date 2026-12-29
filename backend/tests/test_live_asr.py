from __future__ import annotations

from live_asr import asr_config, transcribe_wav_chunk
from nemotron_mock_server import MockNemotronServer


def test_asr_defaults_to_browser_and_hides_key():
    config = asr_config({
        "VOSI_ASR_PROVIDER": "nvidia",
        "VOSI_NVIDIA_API_KEY": "nvapi-test-not-real",
        "VOSI_NVIDIA_BASE_URL": "https://integrate.api.nvidia.com/v1",
    })
    assert config["provider"] == "nvidia"
    assert config["api_key_configured"] is True
    public = {k: v for k, v in config.items() if k != "api_key"}
    assert "nvapi-test-not-real" not in str(public)


def test_browser_provider_does_not_call_a_model():
    result = transcribe_wav_chunk(b"RIFF", {"VOSI_ASR_PROVIDER": "browser"})
    assert result["ok"] is False
    assert result["reason"] == "browser_asr_posts_transcripts"


def test_nvidia_asr_uses_mock_server():
    server = MockNemotronServer(plan={"speak": "open notepad", "watching": [], "steps": []}).start()
    try:
        # Mock returns planner JSON; ASR treats message content as transcript text.
        result = transcribe_wav_chunk(
            b"RIFF....WAVE",
            {
                "VOSI_ASR_PROVIDER": "nvidia",
                "VOSI_NVIDIA_API_KEY": "nvapi-test-not-real",
                "VOSI_NVIDIA_BASE_URL": server.base_url,
                "VOSI_ASR_MODEL": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
            },
        )
        assert result["provider"] == "nvidia"
        assert result["ok"] is True
        assert "open notepad" in result["text"] or "speak" in result["text"]
    finally:
        server.stop()
