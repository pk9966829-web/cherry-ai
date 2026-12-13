from desktop.tests.test_executor import make_executor


def test_direct_ocr_executor_passes_foreground_identity_to_privacy_guard(monkeypatch):
    executor, _, _ = make_executor()
    foreground = {
        "application_name": "notepad.exe",
        "window_title": "Untitled - Notepad",
        "window_identity": "identity-123",
        "bounds": {"left": 0, "top": 0, "right": 800, "bottom": 600},
    }
    received = {}

    monkeypatch.setattr(
        "desktop.screen_context._read_foreground_window_metadata",
        lambda: foreground,
    )

    def capture(metadata=None):
        received["metadata"] = metadata
        return {"success": True, "observation": {
            "window_title": "Untitled - Notepad",
            "text": "hello",
            "screenshot_retained": False,
        }}

    monkeypatch.setattr("desktop.screen_vision.capture_foreground_ocr", capture)
    outcome = executor.execute_step({
        "capability": "screen.capture_ocr",
        "arguments": {},
    })

    assert received["metadata"] is foreground
    assert outcome["success"] is True
    assert outcome["receipt"]["local_result"]["observation"]["text"] == "hello"
