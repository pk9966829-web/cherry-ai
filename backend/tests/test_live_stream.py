from __future__ import annotations

from live_stream import parse_partial_plan
from nemotron_client import NemotronClient
from nemotron_mock_server import MockNemotronServer


def test_partial_json_yields_complete_steps_only():
    partial = parse_partial_plan('{"speak":"Opening","steps":[{"capability":"device.app.launch","arguments":{"app":"notepad"}')
    assert partial["complete"] is False
    assert partial["steps"] == []
    ready = parse_partial_plan(
        '{"speak":"Opening","steps":[{"capability":"device.app.launch","arguments":{"app":"notepad"}},{"capability":"device.keyboard'
    )
    assert ready["steps"][0]["capability"] == "device.app.launch"
    assert len(ready["steps"]) == 1


def test_mock_sse_stream_calls_partial_before_finish():
    server = MockNemotronServer().start()
    seen: list[int] = []
    try:
        client = NemotronClient(
            base_url=server.base_url,
            model="nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
            provider="local",
            env={"VOSI_LOCAL_MODEL": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning", "VOSI_LOCAL_BASE_URL": server.base_url},
        )
        plan = client.plan(
            jpeg_bytes=None,
            transcript="watch",
            stream=True,
            on_partial=lambda partial: seen.append(len(partial.get("steps") or [])),
        )
        assert plan["ok"] is True
        assert plan["steps"][0]["capability"] == "screen.observe"
        assert seen
    finally:
        server.stop()


def test_partial_stream_step_is_not_queued_twice():
    from PIL import Image

    from desktop.live_capture import FakeFrameSource, LiveCapturePipeline
    from desktop.live_loop import LiveObserveActLoop, RecordingActionSink

    class StreamingPlanner:
        plan_interval_seconds = 0.05

        def plan(self, **kwargs):
            partial = {
                "speak": "Observing",
                "watching": [],
                "steps": [{"capability": "screen.observe", "arguments": {}, "title": "Observe"}],
            }
            kwargs["on_partial"](partial)
            return {"ok": True, "degraded": False, **partial}

    source = FakeFrameSource(frames=[Image.new("RGB", (160, 90), (20, 40, 80))])
    capture = LiveCapturePipeline(source, target_fps=10.0, heartbeat_seconds=0.05)
    sink = RecordingActionSink()
    loop = LiveObserveActLoop(capture=capture, planner=StreamingPlanner(), sink=sink, planner_interval=0.05)
    loop.update_transcript("observe the screen", final=True)
    loop.capture.grant_consent()
    status = loop.tick_once()
    assert len(status["receipts"]) == 1
    assert status["receipts"][0]["capability"] == "screen.observe"
    assert status["execution_authorized"] is False


def test_stream_cancel_stops_before_actions():
    server = MockNemotronServer().start()
    try:
        client = NemotronClient(
            base_url=server.base_url,
            model="local",
            provider="local",
            env={"VOSI_LOCAL_MODEL": "local", "VOSI_LOCAL_BASE_URL": server.base_url},
        )
        plan = client.plan(jpeg_bytes=None, transcript="stop", stream=True, cancel=lambda: True)
        assert plan["degraded"] is True
        assert plan["steps"] == []
    finally:
        server.stop()
