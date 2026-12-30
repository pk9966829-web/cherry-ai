from __future__ import annotations

import time

from PIL import Image

from desktop.live_capture import FakeFrameSource, LiveCapturePipeline
from desktop.live_drive import FakeDesktopExecutor, GatedExecutorSink
from desktop.live_loop import LiveObserveActLoop, ScriptedPlanner
from desktop.live_monitors import map_screen_point


def _drive_loop(turns, *, delay=0.0):
    source = FakeFrameSource(frames=[
        Image.new("RGB", (320, 180), (index * 20, 40, 80)) for index in range(20)
    ])
    capture = LiveCapturePipeline(source, target_fps=10.0, heartbeat_seconds=0.05)
    executor = FakeDesktopExecutor(delay_seconds=delay)
    loop = LiveObserveActLoop(capture=capture, planner=ScriptedPlanner(turns), planner_interval=0.05)
    loop.update_transcript("do the requested desktop step", final=True)
    loop.bind_drive(executor)
    return loop, executor


def test_unknown_capability_never_reaches_the_executor():
    executor = FakeDesktopExecutor()
    sink = GatedExecutorSink(executor)
    outcome = sink.execute({"step_id": "bad-1", "capability": "device.shell.run", "arguments": {"cmd": "calc"}})
    assert outcome["posted"] is False
    assert executor.executed == []


def test_high_risk_action_waits_for_panel_approval_before_executor():
    step = {
        "step_id": "pay-1",
        "capability": "device.ui.click_named_element",
        "arguments": {"name": "Place order"},
        "title": "Place order",
    }
    loop, executor = _drive_loop([{"steps": [step]}])
    loop.capture.grant_consent()
    loop.tick_once()
    assert executor.executed == []
    assert loop.status()["held"]
    direct = loop.sink.execute(step)
    assert direct["posted"] is False
    assert executor.executed == []
    loop.approve("pay-1")
    loop._drain_ready_once()
    assert executor.executed and executor.executed[0]["step_id"] == "pay-1"
    assert loop.status()["receipts"][-1]["args_sha256"]


def test_allowed_click_reaches_fake_executor_only_after_gates():
    loop, executor = _drive_loop([{
        "steps": [{
            "step_id": "click-1",
            "capability": "device.mouse.click",
            "arguments": {"x": 40, "y": 50, "button": "left"},
            "title": "Click editor",
        }],
        "watching": [{"label": "editor", "x": 40, "y": 50, "w": 30, "h": 20}],
    }])
    loop.capture.grant_consent()
    loop.tick_once()
    assert executor.executed and executor.executed[0]["capability"] == "device.mouse.click"
    assert loop.status()["mode"] == "drive"


def test_pause_kill_switch_interrupts_mid_action_and_clears_plan():
    loop, executor = _drive_loop(
        [{
            "steps": [{
                "step_id": "click-slow",
                "capability": "device.mouse.click",
                "arguments": {"x": 12, "y": 14, "button": "left"},
            }],
        }],
        delay=0.6,
    )
    loop.start(consent=True)
    deadline = time.time() + 2.0
    while time.time() < deadline and not loop.status()["acting"]:
        time.sleep(0.02)
    loop.pause()
    time.sleep(0.15)
    status = loop.status()
    loop.stop()
    assert status["paused"] is True
    assert status["ready"] == []
    assert executor.executed == []


def test_highlight_is_published_for_the_pending_target():
    mapped = map_screen_point(100, 200, source_width=1920, source_height=1080)
    assert mapped["norm_x"] > 0 and mapped["overlay_x"] == 100
    loop, _executor = _drive_loop([{
        "steps": [{
            "step_id": "click-h",
            "capability": "device.mouse.click",
            "arguments": {"x": 100, "y": 80, "button": "left"},
            "title": "Save",
        }],
    }])
    seen = {}

    original = loop.sink.execute

    def wrapped(step):
        seen["highlight"] = loop.status().get("highlight")
        return original(step)

    loop.sink.execute = wrapped  # type: ignore[method-assign]
    loop.capture.grant_consent()
    loop.tick_once()
    assert seen["highlight"]["phase"] == "before_action"
    assert seen["highlight"]["point"] == {"x": 100, "y": 80}
