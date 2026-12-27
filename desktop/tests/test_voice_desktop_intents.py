"""Phase E voice proposal tests."""
from desktop.voice_desktop_intents import propose_voice_desktop_steps


def test_open_allowlisted_app():
    result = propose_voice_desktop_steps("open notepad")
    assert result["execution_authorized"] is False
    assert result["steps"][0]["capability"] == "device.app.launch"
    assert result["steps"][0]["arguments"]["app"] == "notepad"
    assert result["steps"][0]["verification_required"] is True


def test_reject_shell():
    result = propose_voice_desktop_steps("open powershell")
    assert result["steps"] == []
    assert "allow-list" in result["error"]


def test_press_enter():
    result = propose_voice_desktop_steps("press enter")
    assert result["steps"][0]["arguments"]["shortcut"] == "ENTER"


def test_reject_alt_f4():
    result = propose_voice_desktop_steps("press alt f4")
    assert result["steps"] == []


def test_scroll_observes_first():
    result = propose_voice_desktop_steps("scroll down")
    assert result["steps"][0]["capability"] == "screen.observe"
    assert result["steps"][1]["capability"] == "device.mouse.scroll"
    assert result["steps"][1]["arguments"]["delta"] == -240


def test_refuse_password_typing():
    result = propose_voice_desktop_steps("type my password is hunter2")
    assert result["steps"] == []


def test_look_at_screen():
    result = propose_voice_desktop_steps("what's on the screen")
    assert result["steps"][0]["capability"] == "screen.observe"


def test_unrelated_phrase():
    assert propose_voice_desktop_steps("what is the weather") is None
