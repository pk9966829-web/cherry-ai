"""Runtime and voice-gate wiring for the desktop session policy."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

from agent_runtime import AgentRuntime
from desktop.plan_guard import validate_desktop_plan
from voice_desktop_gate import prepare_voice_desktop_plan


def test_scroll_uses_the_foreground_window_instead_of_a_guessed_point():
    prepared = prepare_voice_desktop_plan("scroll down")
    steps = prepared["plan"]["steps"]
    assert [step["capability"] for step in steps] == ["screen.observe", "device.mouse.scroll"]
    assert steps[1]["arguments"] == {"delta": -240, "anchor": "foreground_center"}
    assert "x" not in steps[1]["arguments"]


def test_anchored_scroll_passes_the_plan_guard_and_a_mixed_point_does_not():
    ok = validate_desktop_plan([{
        "capability": "device.mouse.scroll",
        "arguments": {"delta": -240, "anchor": "foreground_center"},
    }])
    assert ok.ok
    mixed = validate_desktop_plan([{
        "capability": "device.mouse.scroll",
        "arguments": {"x": 1, "y": 2, "delta": -120, "anchor": "foreground_center"},
    }])
    assert not mixed.ok
    assert any(issue.code == "scroll_anchor" for issue in mixed.issues)


def test_a_send_label_cannot_skip_approval(tmp_path):
    runtime = AgentRuntime(tmp_path / "freefall-approval.sqlite3")
    quiet = runtime.create_task("Set volume", [{
        "capability": "device.volume.set",
        "target_platform": "desktop",
        "title": "Set volume",
        "arguments": {"volume": 20},
        "approval_required": False,
    }])
    assert quiet["steps"][0]["approval_required"] is False
    forced = runtime.create_task("Send from a low-risk step", [{
        "capability": "device.volume.set",
        "target_platform": "desktop",
        "title": "Set volume",
        "arguments": {"volume": 20, "label": "Send"},
        "approval_required": False,
    }])
    assert forced["steps"][0]["approval_required"] is True
    assert forced["steps"][0]["state"] == "awaiting_approval"
