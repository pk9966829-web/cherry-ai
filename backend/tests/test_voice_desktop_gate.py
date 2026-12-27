"""Spoken desktop commands become approval plans and never execute here."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

from voice_desktop_gate import prepare_voice_desktop_plan


def test_ordinary_chat_is_not_a_desktop_command():
    assert prepare_voice_desktop_plan("what is the weather") is None


def test_open_notepad_is_a_plan_not_an_execution():
    prepared = prepare_voice_desktop_plan("open notepad")
    assert prepared["status"] == "plan"
    step = prepared["plan"]["steps"][0]
    assert step["capability"] == "device.app.launch"
    assert step["arguments"] == {"app": "notepad"}
    assert step["title"]
    assert "approve" in prepared["answer"].lower()


def test_press_enter_uses_the_canonical_shortcut():
    prepared = prepare_voice_desktop_plan("press enter")
    assert prepared["plan"]["steps"][0]["arguments"]["shortcut"] == "ENTER"


def test_scroll_uses_the_foreground_window_instead_of_a_guessed_point():
    prepared = prepare_voice_desktop_plan("scroll down")
    steps = prepared["plan"]["steps"]
    assert [step["capability"] for step in steps] == ["screen.observe", "device.mouse.scroll"]
    assert steps[1]["arguments"] == {"delta": -240, "anchor": "foreground_center"}
    assert "x" not in steps[1]["arguments"]


def test_secret_typing_is_refused():
    prepared = prepare_voice_desktop_plan("type my password is hunter2")
    assert prepared["status"] == "refused"
    assert prepared.get("plan") is None


def test_shell_app_is_refused():
    prepared = prepare_voice_desktop_plan("open powershell")
    assert prepared["status"] == "refused"
