from __future__ import annotations

from desktop import screen_context


def _window(identity="w1"):
    return {
        "application_name": "editor.exe",
        "window_title": "Editor",
        "window_identity": identity,
        "bounds": {"left": 0, "top": 0, "right": 800, "bottom": 600},
        "coordinate_space": "absolute_screen_pixels",
    }


def test_capture_context_keeps_uia_when_ocr_is_unavailable(monkeypatch):
    from desktop.screen_vision import ScreenVisionError

    monkeypatch.setattr(screen_context, "_read_foreground_window_metadata", _window)
    monkeypatch.setattr(
        "desktop.screen_vision.capture_foreground_ocr",
        lambda _metadata=None: (_ for _ in ()).throw(ScreenVisionError("Tesseract missing")),
    )
    monkeypatch.setattr(
        "desktop.ui_automation.inspect_foreground_elements",
        lambda _metadata=None: {"success": True, "observation": {
            "window_title": "Editor", "elements": [{"name": "Save"}],
        }},
    )
    result = screen_context.capture_screen_context()
    observation = result["observation"]
    assert result["success"] is True
    assert observation["source_status"] == {"ocr": "unavailable", "ui_automation": "available"}
    assert observation["interactive_elements"] == [{"name": "Save"}]
    assert observation["text"] == ""
    assert "Tesseract missing" in observation["source_errors"]["ocr"]


def test_capture_context_withholds_data_if_foreground_identity_changes(monkeypatch):
    calls = 0

    def metadata():
        nonlocal calls
        calls += 1
        return _window("before" if calls <= 2 else "after")

    monkeypatch.setattr(screen_context, "_read_foreground_window_metadata", metadata)
    monkeypatch.setattr(
        "desktop.screen_vision.capture_foreground_ocr",
        lambda _metadata=None: {"success": True, "observation": {
            "window_title": "Editor", "text": "stale", "regions": [],
        }},
    )
    ui_called = False

    def forbidden_ui(_metadata=None):
        nonlocal ui_called
        ui_called = True
        raise AssertionError("UIA must be skipped after foreground identity changes.")

    monkeypatch.setattr("desktop.ui_automation.inspect_foreground_elements", forbidden_ui)
    observation = screen_context.capture_screen_context()["observation"]
    assert ui_called is False
    assert observation["window_identity_consistent"] is False
    assert observation["window_consistent"] is False
    assert observation["text"] == ""
    assert observation["interactive_elements"] == []
    assert observation["source_observations"]["ocr"]["text"] == "stale"


def test_capture_context_keeps_ocr_when_uia_raises_unexpectedly(monkeypatch):
    monkeypatch.setattr(screen_context, "_read_foreground_window_metadata", _window)
    monkeypatch.setattr(
        "desktop.screen_vision.capture_foreground_ocr",
        lambda _metadata=None: {"success": True, "observation": {
            "window_title": "Editor", "text": "Current page", "regions": [],
        }},
    )
    monkeypatch.setattr(
        "desktop.ui_automation.inspect_foreground_elements",
        lambda _metadata=None: (_ for _ in ()).throw(RuntimeError("native adapter failure")),
    )
    observation = screen_context.capture_screen_context()["observation"]
    assert observation["source_status"] == {"ocr": "available", "ui_automation": "unavailable"}
    assert observation["text"] == "Current page"
    assert observation["interactive_elements"] == []
    assert "RuntimeError" in observation["source_errors"]["ui_automation"]
