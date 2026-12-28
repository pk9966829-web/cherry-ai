from __future__ import annotations

from desktop.screen_context import compose_screen_context


def test_composes_matching_sources_and_preserves_coordinate_spaces():
    ocr = {"success": True, "observation": {
        "window_title": "Settings", "text": "Network", "regions": [{"text": "Network", "confidence": 91}],
    }}
    uia = {"success": True, "observation": {
        "window_title": "Settings", "elements": [{"element_id": "a" * 20, "name": "Network"}],
    }}
    result = compose_screen_context(ocr, uia, ocr_captured_at="t1", ui_captured_at="t2")
    observation = result["observation"]
    assert result["success"] is True
    assert observation["window_consistent"] is True
    assert observation["text"] == "Network"
    assert observation["interactive_elements"][0]["name"] == "Network"
    assert observation["coordinate_spaces"]["ocr"] == "window_relative_pixels"
    assert observation["coordinate_spaces"]["ui_automation"] == "absolute_screen_pixels"
    assert observation["source_captured_at"] == {"ocr": "t1", "ui_automation": "t2"}
    assert observation["screenshot_retained"] is False


def test_does_not_merge_observations_when_window_titles_disagree():
    ocr = {"observation": {"window_title": "Browser", "text": "Private page", "regions": [{"text": "x"}]}}
    uia = {"observation": {"window_title": "Notepad", "elements": [{"name": "Save"}]}}
    observation = compose_screen_context(ocr, uia)["observation"]
    assert observation["window_consistent"] is False
    assert observation["window_title"] is None
    assert observation["text"] == ""
    assert observation["text_regions"] == []
    assert observation["interactive_elements"] == []
    assert observation["source_observations"]["ocr"]["text"] == "Private page"


def test_supports_partial_source_failure_without_fabricating_missing_data():
    ocr = {"observation": {"window_title": "Editor", "text": "Document"}}
    observation = compose_screen_context(ocr, None)["observation"]
    assert observation["source_status"] == {"ocr": "available", "ui_automation": "unavailable"}
    assert observation["window_consistent"] is None
    assert observation["window_title"] == "Editor"
    assert observation["text"] == "Document"
    assert observation["interactive_elements"] == []


def test_rejects_malformed_observation_shape():
    import pytest
    with pytest.raises(ValueError):
        compose_screen_context({"observation": "not-an-object"}, None)


def test_foreground_app_title_must_match_source_window_title():
    ocr = {"observation": {"window_title": "Old title", "text": "stale text"}}
    uia = {"observation": {"window_title": "Old title", "elements": [{"name": "Save"}]}}
    observation = compose_screen_context(
        ocr, uia,
        foreground_window={"application_name": "editor.exe", "window_title": "New title"},
        window_identity_consistent=True,
    )["observation"]
    assert observation["window_consistent"] is False
    assert observation["window_title"] is None
    assert observation["text"] == ""
    assert observation["interactive_elements"] == []
