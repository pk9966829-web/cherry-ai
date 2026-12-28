import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND_DIR))
from local_command import route_local_command, _calc

def test_youtube_search_routed_locally(monkeypatch):
    opened = []
    monkeypatch.setattr("local_command._open_target", lambda url: opened.append(url) or True)
    result = route_local_command("Search YouTube for best chest workout")
    assert result["local_command"] is True and result["success"] is True
    assert "youtube.com/results" in opened[0] and "chest" in opened[0]

def test_compound_open_youtube_and_search(monkeypatch):
    opened = []
    monkeypatch.setattr("local_command._open_target", lambda url: opened.append(url) or True)
    result = route_local_command("open YouTube and search for xyz song")
    assert result["local_command"] is True and result["success"] is True
    assert "youtube.com/results" in opened[0] and "xyz+song" in opened[0]


def test_open_whitelisted_app(monkeypatch):
    monkeypatch.setattr("local_command._open_target", lambda target: target == "notepad")
    result = route_local_command("open notepad")
    assert result["success"] and result["local_command"]

def test_calculator_safe_expression():
    assert _calc("12 * (4 + 3)") == 84

def test_calculator_rejects_code():
    import pytest
    with pytest.raises(ValueError):
        _calc("__import__('os').system('whoami')")

def test_unknown_message_falls_through():
    assert route_local_command("Explain quantum computing") is None

def test_shutdown_requires_confirmation():
    result = route_local_command("shutdown my pc")
    assert result["requires_confirmation"] is True


def test_volume_percentage_phrase_routes_locally(monkeypatch):
    import local_command
    calls = []
    class WinMM:
        @staticmethod
        def waveOutSetVolume(device, level):
            calls.append((device, level))
    class Windll:
        winmm = WinMM()
    monkeypatch.setattr(local_command.platform, "system", lambda: "Windows")
    monkeypatch.setattr(local_command.ctypes, "windll", Windll(), raising=False)
    result = route_local_command("set my volume to 50 percent")
    assert result["success"] and "50%" in result["understanding"]
    assert calls


def test_brightness_percentage_routes_to_windows_adapter(monkeypatch):
    import local_command
    monkeypatch.setattr(local_command.platform, "system", lambda: "Windows")
    monkeypatch.setattr(local_command, "_set_windows_brightness", lambda pct: (True, f"Set Windows display brightness to {pct}%."))
    result = route_local_command("set screen brightness to 70%")
    assert result["success"] and "70%" in result["understanding"]


def test_brightness_without_percentage_asks_for_value():
    result = route_local_command("increase screen brightness")
    assert result["local_command"] and not result["success"]
    assert "specify a brightness percentage" in result["understanding"]


def test_unsafe_brightness_range_rejected(monkeypatch):
    import local_command
    monkeypatch.setattr(local_command, "_set_windows_brightness", lambda pct: (_ for _ in ()).throw(AssertionError("must not run")))
    result = route_local_command("set brightness to 120%")
    assert result["local_command"] and not result["success"]
    assert "between 0 and 100%" in result["understanding"]


def test_natural_volume_action_aliases_route_locally(monkeypatch):
    import local_command
    calls = []
    class User32:
        @staticmethod
        def keybd_event(key, scan, flags, extra):
            calls.append((key, flags))
    class Windll:
        user32 = User32()
    monkeypatch.setattr(local_command.platform, "system", lambda: "Windows")
    monkeypatch.setattr(local_command.ctypes, "windll", Windll(), raising=False)
    result = route_local_command("increase my volume")
    assert result["success"] and "Windows audio key command" in result["understanding"]
    assert calls



def test_volume_parser_accepts_adjust_and_at_percent_phrases(monkeypatch):
    import local_command
    calls = []
    class WinMM:
        @staticmethod
        def waveOutSetVolume(device, level):
            calls.append(level)
    class Windll:
        winmm = WinMM()
    monkeypatch.setattr(local_command.platform, "system", lambda: "Windows")
    monkeypatch.setattr(local_command.ctypes, "windll", Windll(), raising=False)
    for phrase, expected in [("adjust volume to 40", 40), ("volume at 35 percent", 35)]:
        result = route_local_command(phrase)
        assert result["success"] and f"{expected}%" in result["understanding"]
    assert len(calls) == 2


def test_brightness_parser_accepts_adjust_and_at_percent_phrases(monkeypatch):
    import local_command
    monkeypatch.setattr(local_command.platform, "system", lambda: "Windows")
    monkeypatch.setattr(local_command, "_set_windows_brightness", lambda pct: (True, f"Set Windows display brightness to {pct}%."))
    for phrase, expected in [("adjust my display brightness to 80", 80), ("brightness at 60 percent", 60)]:
        result = route_local_command(phrase)
        assert result["success"] and f"{expected}%" in result["understanding"]
