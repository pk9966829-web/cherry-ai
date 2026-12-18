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


from datetime import datetime, timedelta, timezone
import pytest
from desktop.screen_context import enforce_screen_context_freshness


def _freshness_fixture(timestamp):
    return {"success": True, "observation": {
        "window_title": "Editor", "text": "Visible text",
        "text_regions": [{"text": "Visible text"}],
        "interactive_elements": [{"name": "Save"}],
        "source_status": {"ocr": "available", "ui_automation": "available"},
        "source_captured_at": {"ocr": timestamp, "ui_automation": timestamp},
        "source_observations": {
            "ocr": {"text": "Visible text"},
            "ui_automation": {"elements": [{"name": "Save"}]},
        },
    }}


def test_fresh_screen_sources_preserve_data_and_mark_provenance():
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    timestamp = (now - timedelta(seconds=4)).isoformat()
    result = enforce_screen_context_freshness(_freshness_fixture(timestamp), now=now)
    assert result["success"] is True
    assert result["observation"]["text"] == "Visible text"
    assert result["observation"]["interactive_elements"] == [{"name": "Save"}]
    assert result["observation"]["freshness"]["sources"]["ocr"]["status"] == "fresh"


def test_stale_sources_withhold_merged_and_raw_content():
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    timestamp = (now - timedelta(seconds=45)).isoformat()
    result = enforce_screen_context_freshness(_freshness_fixture(timestamp), now=now)
    obs = result["observation"]
    assert result["success"] is False
    assert obs["text"] == "" and obs["text_regions"] == []
    assert obs["interactive_elements"] == []
    assert obs["window_title"] is None
    assert obs["source_observations"]["ocr"] == {"withheld": True, "reason": "stale"}
    assert obs["source_observations"]["ui_automation"] == {"withheld": True, "reason": "stale"}


def test_invalid_or_missing_source_timestamps_fail_closed():
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    result = enforce_screen_context_freshness(_freshness_fixture("bad-timestamp"), now=now)
    assert result["success"] is False
    assert result["observation"]["text"] == ""
    assert result["observation"]["freshness"]["sources"]["ocr"]["status"] == "stale"


@pytest.mark.parametrize("max_age", [0, 121, True, "30"])
def test_freshness_window_bounds_are_validated(max_age):
    with pytest.raises(ValueError):
        enforce_screen_context_freshness(_freshness_fixture(datetime.now(timezone.utc).isoformat()), max_age_seconds=max_age)


def test_fresh_source_can_survive_stale_peer_without_stale_title_or_text():
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    stale = (now - timedelta(seconds=50)).isoformat()
    fresh = (now - timedelta(seconds=2)).isoformat()
    fixture = _freshness_fixture(stale)
    fixture["observation"]["source_captured_at"]["ui_automation"] = fresh
    fixture["observation"]["source_observations"]["ocr"]["window_title"] = "Old sensitive window"
    fixture["observation"]["source_observations"]["ui_automation"]["window_title"] = "Current editor"
    result = enforce_screen_context_freshness(fixture, now=now)
    obs = result["observation"]
    assert result["success"] is True
    assert obs["text"] == ""
    assert obs["interactive_elements"] == [{"name": "Save"}]
    assert obs["window_title"] == "Current editor"
    assert obs["source_observations"]["ocr"] == {"withheld": True, "reason": "stale"}
    assert obs["freshness"]["sources"]["ui_automation"]["status"] == "fresh"


def test_composition_withholds_entire_source_when_sensitive_metadata_is_present():
    ocr = {"observation": {
        "window_title": "Inbox - cherry.user@example.com",
        "text": "Ordinary visible text",
        "regions": [{"text": "Ordinary", "confidence": 95}],
    }}
    uia = {"observation": {
        "window_title": "Inbox - cherry.user@example.com",
        "elements": [{"name": "Open"}],
    }}
    result = compose_screen_context(ocr, uia)
    observation = result["observation"]
    assert result["success"] is False
    assert observation["text"] == ""
    assert observation["text_regions"] == []
    assert observation["interactive_elements"] == []
    assert observation["source_status"] == {"ocr": "unavailable", "ui_automation": "unavailable"}
    assert observation["source_observations"] == {"ocr": None, "ui_automation": None}
    assert "cherry.user@example.com" not in repr(observation)


def test_composition_redacts_sensitive_foreground_title_without_leaking_metadata():
    ocr = {"observation": {"window_title": "Settings", "text": "Network"}}
    foreground = {
        "application_name": "settings.exe",
        "window_title": "Account cherry.user+work@example.co.in",
        "window_identity": "opaque-window-id",
        "bounds": {"left": 0, "top": 0, "right": 100, "bottom": 100},
    }
    observation = compose_screen_context(ocr, None, foreground_window=foreground)["observation"]
    assert observation["foreground_window"]["window_title"] is None
    assert observation["window_title"] == "Settings"
    assert "cherry.user+work@example.co.in" not in repr(observation)


def test_freshness_boundary_withholds_sensitive_source_metadata_and_title():
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    timestamp = (now - timedelta(seconds=2)).isoformat()
    fixture = _freshness_fixture(timestamp)
    fixture["observation"]["source_observations"]["ui_automation"]["elements"] = [
        {"name": "Account cherry.user@example.com"}
    ]
    fixture["observation"]["foreground_window"] = {
        "application_name": "browser.exe",
        "window_title": "Inbox cherry.user@example.com",
    }
    result = enforce_screen_context_freshness(fixture, now=now)
    observation = result["observation"]
    assert observation["interactive_elements"] == []
    assert observation["source_observations"]["ui_automation"] == {
        "withheld": True, "reason": "sensitive_content"
    }
    assert observation["freshness"]["sources"]["ui_automation"]["status"] == "withheld_sensitive"
    assert observation["foreground_window"]["window_title"] is None
    assert "cherry.user@example.com" not in repr(observation)


def test_freshness_boundary_withholds_sensitive_flattened_ocr_text():
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    timestamp = (now - timedelta(seconds=2)).isoformat()
    fixture = _freshness_fixture(timestamp)
    fixture["observation"]["text"] = "Signed in as cherry.user@example.com"
    fixture["observation"]["source_observations"]["ocr"] = {"text": "Ordinary source record"}
    result = enforce_screen_context_freshness(fixture, now=now)
    observation = result["observation"]
    assert observation["text"] == ""
    assert observation["text_regions"] == []
    assert observation["source_observations"]["ocr"] == {
        "withheld": True, "reason": "sensitive_content"
    }
    assert observation["freshness"]["sources"]["ocr"]["status"] == "withheld_sensitive"
    assert observation["interactive_elements"] == [{"name": "Save"}]
    assert "cherry.user@example.com" not in repr(observation)


def test_freshness_boundary_withholds_sensitive_flattened_uia_metadata():
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    timestamp = (now - timedelta(seconds=2)).isoformat()
    fixture = _freshness_fixture(timestamp)
    fixture["observation"]["interactive_elements"] = [
        {"name": "Open", "automation_id": "account-cherry.user@example.com"}
    ]
    fixture["observation"]["source_observations"]["ui_automation"] = {
        "elements": [{"name": "Open"}]
    }
    result = enforce_screen_context_freshness(fixture, now=now)
    observation = result["observation"]
    assert observation["interactive_elements"] == []
    assert observation["source_observations"]["ui_automation"] == {
        "withheld": True, "reason": "sensitive_content"
    }
    assert observation["freshness"]["sources"]["ui_automation"]["status"] == "withheld_sensitive"
    assert observation["text"] == "Visible text"
    assert "cherry.user@example.com" not in repr(observation)


def test_freshness_boundary_withholds_both_sources_for_sensitive_flattened_title():
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    timestamp = (now - timedelta(seconds=2)).isoformat()
    fixture = _freshness_fixture(timestamp)
    fixture["observation"]["window_title"] = "Inbox - cherry.user@example.com"
    result = enforce_screen_context_freshness(fixture, now=now)
    observation = result["observation"]
    assert observation["window_title"] is None
    assert observation["text"] == ""
    assert observation["interactive_elements"] == []
    assert observation["freshness"]["sources"]["ocr"]["status"] == "withheld_sensitive"
    assert observation["freshness"]["sources"]["ui_automation"]["status"] == "withheld_sensitive"
    assert "cherry.user@example.com" not in repr(observation)

def test_composition_withholds_entire_foreground_metadata_when_any_field_is_sensitive():
    ocr = {"observation": {"window_title": "Settings", "text": "Network"}}
    foreground = {
        "application_name": "settings.exe",
        "window_title": "Settings",
        "window_identity": "account cherry.user@example.com",
        "bounds": {"left": 0, "top": 0, "right": 100, "bottom": 100},
    }
    observation = compose_screen_context(
        ocr, None, foreground_window=foreground
    )["observation"]
    assert observation["foreground_window"] is None
    assert observation["application_name"] is None
    assert observation["window_title"] == "Settings"
    assert "cherry.user@example.com" not in repr(observation)


def test_freshness_withholds_foreground_identity_with_sensitive_non_title_metadata():
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    timestamp = (now - timedelta(seconds=2)).isoformat()
    fixture = _freshness_fixture(timestamp)
    fixture["observation"]["foreground_window"] = {
        "application_name": "browser.exe",
        "window_title": "Inbox",
        "window_identity": "account cherry.user@example.com",
    }
    fixture["observation"]["application_name"] = "cherry.user@example.com"
    result = enforce_screen_context_freshness(fixture, now=now)
    observation = result["observation"]
    assert observation["foreground_window"] is None
    assert observation["application_name"] is None
    assert observation["freshness"]["sources"]["ocr"]["status"] == "withheld_sensitive"
    assert observation["freshness"]["sources"]["ui_automation"]["status"] == "withheld_sensitive"
    assert "cherry.user@example.com" not in repr(observation)

def test_freshness_withholds_foreground_record_when_only_application_name_is_sensitive():
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    timestamp = (now - timedelta(seconds=2)).isoformat()
    fixture = _freshness_fixture(timestamp)
    fixture["observation"]["application_name"] = "cherry.user@example.com"
    fixture["observation"]["foreground_window"] = {
        "application_name": "browser.exe",
        "window_title": "Inbox",
        "window_identity": "opaque-window-id",
    }
    observation = enforce_screen_context_freshness(fixture, now=now)["observation"]
    assert observation["foreground_window"] is None
    assert observation["application_name"] is None
    assert observation["window_title"] is None
    assert "cherry.user@example.com" not in repr(observation)

