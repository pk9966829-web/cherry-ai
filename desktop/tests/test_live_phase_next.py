from __future__ import annotations

from desktop.live_eval import run_all
from desktop.live_frames import crop_changed_region
from desktop.live_goal import GoalTracker
from desktop.live_grounding import FakeAccessibilityTree, ground_click
from desktop.live_narration import LiveNarrator
from desktop.live_safety import gate_live_steps
from PIL import Image
import io


def _jpeg(color):
    image = Image.new("RGB", (80, 40), color)
    buf = io.BytesIO()
    image.save(buf, format="JPEG")
    return buf.getvalue()


def test_goal_tracker_retries_then_gives_up():
    tracker = GoalTracker(max_retries=1)
    tracker.start("open Notepad and write a shopping list")
    tracker.note_action({"capability": "device.app.launch"}, {"success": False}, verified=False)
    assert tracker.status == "replanning"
    tracker.note_action({"capability": "device.app.launch"}, {"success": False}, verified=False)
    assert tracker.status == "gave_up"
    assert tracker.give_up_reason


def test_grounding_prefers_unique_accessibility_match():
    tree = FakeAccessibilityTree([
        {"name": "Save", "bounds": {"left": 10, "top": 20, "right": 50, "bottom": 40}},
    ])
    grounded = ground_click(
        {"step_id": "s1", "capability": "device.mouse.click", "arguments": {"x": 1, "y": 1, "button": "left"}, "title": "Save"},
        tree=tree,
    )
    assert grounded["arguments"]["x"] == 30
    assert grounded["arguments"]["y"] == 30
    assert grounded["grounding"]["method"] == "uia"


def test_narration_barge_in_marks_interrupt():
    narrator = LiveNarrator()
    narrator.barge_in()
    result = narrator.say("Opening Notepad.")
    assert result["interrupted"] is True


def test_crop_changed_region_shrinks_a_local_change():
    before = _jpeg((10, 10, 10))
    image = Image.new("RGB", (80, 40), (10, 10, 10))
    image.putpixel((20, 10), (200, 10, 10))
    buf = io.BytesIO()
    image.save(buf, format="JPEG", quality=95)
    cropped, box = crop_changed_region(before, buf.getvalue())
    assert box is not None
    assert len(cropped) <= len(buf.getvalue()) + 200


def test_safety_cache_still_rejects_unknown_capability():
    first = gate_live_steps([{"capability": "device.shell.run", "arguments": {}}])
    second = gate_live_steps([{"capability": "device.shell.run", "arguments": {}}])
    assert first["ok"] is False and second["ok"] is False


def test_eval_harness_reports_success_and_latency():
    report = run_all()
    assert report["count"] >= 1
    assert report["scenarios"][0]["elapsed_ms"] >= 0
    assert "success_rate" in report
