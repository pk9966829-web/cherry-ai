from __future__ import annotations

import time

from PIL import Image

from desktop.live_capture import FakeFrameSource, LiveCapturePipeline
from desktop.live_loop import LiveObserveActLoop, RecordingActionSink, ScriptedPlanner
from desktop.live_safety import gate_live_steps
from desktop.live_voice import StreamingTranscript


def _loop(turns, *, delay=0.0) -> tuple[LiveObserveActLoop, RecordingActionSink, ScriptedPlanner]:
    source = FakeFrameSource(frames=[
        Image.new("RGB", (320, 180), (index * 20, 40, 80)) for index in range(12)
    ])
    capture = LiveCapturePipeline(source, target_fps=10.0, heartbeat_seconds=0.05)
    sink = RecordingActionSink()
    sink.delay_seconds = delay
    planner = ScriptedPlanner(turns)
    loop = LiveObserveActLoop(capture=capture, planner=planner, sink=sink, planner_interval=0.05)
    loop.update_transcript("do the requested desktop step", final=True)
    return loop, sink, planner


def test_unknown_capability_never_reaches_the_sink():
    loop, sink, _planner = _loop([
        {"steps": [{"capability": "device.shell.run", "arguments": {"cmd": "calc"}}]},
    ])
    loop.capture.grant_consent()
    status = loop.tick_once()
    assert sink.executed == []
    assert status["last_gate_ok"] is False


def test_high_risk_named_click_is_held_until_approval():
    step = {
        "step_id": "pay-1",
        "capability": "device.ui.click_named_element",
        "arguments": {"name": "Place order"},
        "title": "Place order",
    }
    gated = gate_live_steps([step])
    assert gated["ok"] is True
    assert gated["held"] and gated["held"][0]["step_id"] == "pay-1"
    assert gated["ready"] == []

    loop, sink, _planner = _loop([{"steps": [step]}])
    loop.capture.grant_consent()
    loop.tick_once()
    assert sink.executed == []
    assert loop.status()["held"]
    loop.approve("pay-1")
    loop._drain_ready_once()
    assert sink.executed and sink.executed[0]["capability"] == "device.ui.click_named_element"
    assert loop.status()["receipts"]
    assert loop.status()["receipts"][-1]["args_sha256"]


def test_observation_barrier_blocks_fourth_input_without_observe():
    clicks = [
        {
            "step_id": f"click-{index}",
            "capability": "device.mouse.click",
            "arguments": {"x": 10 + index, "y": 12, "button": "left"},
        }
        for index in range(4)
    ]
    gated = gate_live_steps(clicks)
    assert gated["ok"] is False
    assert any("observation" in issue for issue in gated["issues"])


def test_live_loop_observes_while_acting():
    loop, sink, _planner = _loop(
        [{
            "steps": [{
                "step_id": "scroll-1",
                "capability": "device.mouse.scroll",
                "arguments": {"x": 20, "y": 20, "delta": 120},
            }],
            "watching": [{"label": "editor", "x": 10, "y": 10, "w": 40, "h": 20}],
        }],
        delay=0.25,
    )
    loop.start(consent=True)
    deadline = time.time() + 2.0
    while time.time() < deadline and not sink.executed:
        time.sleep(0.05)
    captured_during_action = loop.capture.stats.captured
    time.sleep(0.15)
    status = loop.status()
    loop.stop()
    assert sink.executed
    assert status["observing_while_acting"] is True
    assert loop.capture.stats.captured >= captured_during_action
    assert status["watching"]


def test_partial_transcript_can_start_planning_before_final():
    transcript = StreamingTranscript(min_partial_chars=8)
    loop, _sink, planner = _loop([{"steps": [], "speak": "heard partial"}])
    loop.transcript = transcript
    loop.update_transcript("open note", final=False)
    assert transcript.ready_for_partial_plan() is False
    time.sleep(0.65)
    assert transcript.ready_for_partial_plan() is True
    loop.capture.grant_consent()
    loop.tick_once()
    assert planner.calls
    assert "open note" in planner.calls[0]["transcript"]


def test_receipts_are_emitted_for_preview_actions():
    loop, sink, _planner = _loop([{
        "steps": [{
            "step_id": "obs-1",
            "capability": "screen.observe",
            "arguments": {},
        }],
    }])
    loop.capture.grant_consent()
    status = loop.tick_once()
    assert status["receipts"]
    receipt = status["receipts"][-1]
    assert receipt["capability"] == "screen.observe"
    assert receipt["evidence"]["screenshot_retained"] is False
    assert sink.executed == []
