from __future__ import annotations

from desktop.screen_context import compose_screen_context


def test_foreground_identity_mismatch_withholds_composed_content():
    ocr = {"observation": {"window_title": "Same title", "text": "OCR data", "regions": []}}
    uia = {"observation": {"window_title": "Same title", "elements": [{"name": "Save"}]}}
    observation = compose_screen_context(
        ocr, uia,
        foreground_window={"application_name": "app.exe", "window_identity": "b" * 24},
        window_identity_consistent=False,
    )["observation"]
    assert observation["window_consistent"] is False
    assert observation["window_identity_consistent"] is False
    assert observation["application_name"] == "app.exe"
    assert observation["text"] == ""
    assert observation["interactive_elements"] == []
    assert observation["source_observations"]["ocr"]["text"] == "OCR data"
