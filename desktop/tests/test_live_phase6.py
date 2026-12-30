from __future__ import annotations

import time

from desktop.live_goal import GoalTracker
from desktop.live_suggest import suggest_from_watching
from desktop.live_voice import StreamingTranscript
from desktop.live_loop import LiveObserveActLoop, RecordingActionSink, ScriptedPlanner
from desktop.live_capture import FakeFrameSource, LiveCapturePipeline
from PIL import Image


def test_partial_speech_waits_for_a_pause_before_acting():
    transcript = StreamingTranscript()
    transcript.update("open notepad and write", final=False)
    assert transcript.ready_for_partial_plan() is False
    time.sleep(0.65)
    assert transcript.ready_for_partial_plan() is True
    transcript.update("open notepad and write the list", final=True)
    assert transcript.ready_for_partial_plan() is True


def test_screen_suggestion_never_includes_steps():
    suggestion = suggest_from_watching([{"label": "Notepad"}])
    assert suggestion["suggest_only"] is True
    assert suggestion["steps"] == []
    assert "will not act" in suggestion["text"]
    asked = suggest_from_watching([{"label": "Notepad"}], transcript="open notepad")
    assert asked["suggest_only"] is False


def test_multi_app_goal_gets_separate_subgoals():
    tracker = GoalTracker()
    snap = tracker.start("open notepad then chrome")
    labels = [item["label"] for item in snap["subgoals"]]
    assert any("notepad" in label for label in labels)
    assert any("chrome" in label for label in labels)


def test_watching_without_a_request_does_not_execute():
    source = FakeFrameSource(frames=[Image.new("RGB", (160, 90), (20, 40, 80))])
    capture = LiveCapturePipeline(source, target_fps=10.0, heartbeat_seconds=0.05)
    sink = RecordingActionSink()
    planner = ScriptedPlanner([{
        "speak": "",
        "watching": [{"label": "Notepad", "x": 10, "y": 10, "w": 20, "h": 10}],
        "steps": [{"capability": "device.app.launch", "arguments": {"app": "notepad"}, "title": "Open Notepad"}],
    }])
    loop = LiveObserveActLoop(capture=capture, planner=planner, sink=sink, planner_interval=0.05)
    loop.capture.grant_consent()
    status = loop.tick_once()
    assert sink.executed == []
    assert status["suggestion"]["suggest_only"] is True
    assert status["execution_authorized"] is False
