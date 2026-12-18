from __future__ import annotations

import pytest

from desktop.screen_verification import verify_expected_screen_text


def _observation(words, application_name="notepad.exe"):
    return {
        "application_name": application_name,
        "text_regions": [
            {"text": word, "confidence": confidence}
            for word, confidence in words
        ],
    }


def test_verifies_contiguous_exact_phrase_only_when_every_token_confident():
    result = verify_expected_screen_text(
        _observation([("Saved", 92.0), ("successfully", 88.0), ("today", 99.0)]),
        "Saved successfully",
        minimum_confidence=80,
        expected_application_name="Notepad.exe",
    )
    assert result["verified"] is True
    assert result["minimum_observed_confidence"] == 88.0
    assert result["matched_occurrences"] == 1


def test_phrase_verification_rejects_noncontiguous_and_low_confidence_words():
    separated = verify_expected_screen_text(
        _observation([("Saved", 95.0), ("today", 95.0), ("successfully", 95.0)]),
        "Saved successfully",
    )
    assert separated["verified"] is False
    assert "not found" in separated["detail"]

    low_confidence = verify_expected_screen_text(
        _observation([("Saved", 95.0), ("successfully", 54.0)]),
        "Saved successfully",
        minimum_confidence=70,
    )
    assert low_confidence["verified"] is False
    assert low_confidence["minimum_observed_confidence"] == 54.0
    assert "below" in low_confidence["detail"]


def test_phrase_verification_rejects_wrong_foreground_application():
    result = verify_expected_screen_text(
        _observation([("Saved", 99.0)], "chrome.exe"),
        "Saved",
        expected_application_name="notepad.exe",
    )
    assert result["verified"] is False
    assert "foreground executable" in result["detail"]


@pytest.mark.parametrize(
    ("expected_text", "minimum_confidence"),
    [
        ("", 70),
        ("x" * 201, 70),
        ("\n", 70),
        ("Saved", 34),
        ("Saved", 96),
        ("Saved", True),
    ],
)
def test_phrase_verification_rejects_invalid_criteria(expected_text, minimum_confidence):
    with pytest.raises(ValueError):
        verify_expected_screen_text(
            _observation([("Saved", 99.0)]),
            expected_text,
            minimum_confidence=minimum_confidence,
        )


def _uia_observation(elements, application_name="notepad.exe"):
    return {"application_name": application_name, "elements": elements}


def _element(name, control_type="Button", enabled=True, visible=True):
    return {
        "name": name,
        "control_type": control_type,
        "enabled": enabled,
        "visible": visible,
        "bounds": {"left": 0, "top": 0, "right": 20, "bottom": 20},
        "coordinate_space": "absolute_screen_pixels",
    }


def test_ui_control_verifier_matches_exact_unique_visible_enabled_control():
    from desktop.screen_verification import verify_expected_control

    result = verify_expected_control(
        _uia_observation([_element("Save   As")]),
        " save as ",
        expected_application_name="Notepad.EXE",
    )
    assert result["verified"] is True
    assert result["matching_control_count"] == 1
    assert result["matched_control"]["name"] == "Save   As"


def test_ui_control_verifier_fails_closed_for_duplicate_missing_or_inaccessible_controls():
    from desktop.screen_verification import verify_expected_control

    duplicate = verify_expected_control(
        _uia_observation([_element("Save"), _element("Save", "MenuItem")]),
        "Save",
    )
    assert duplicate["verified"] is False
    assert duplicate["matching_control_count"] == 2

    missing = verify_expected_control(_uia_observation([_element("Cancel")]), "Save")
    assert missing["verified"] is False
    assert missing["matching_control_count"] == 0

    disabled = verify_expected_control(_uia_observation([_element("Save", enabled=False)]), "Save")
    assert disabled["verified"] is False
    hidden = verify_expected_control(_uia_observation([_element("Save", visible=False)]), "Save")
    assert hidden["verified"] is False


def test_ui_control_verifier_fails_closed_when_observation_is_truncated():
    from desktop.screen_verification import verify_expected_control

    observation = _uia_observation([_element("Save")])
    observation["truncated"] = True
    result = verify_expected_control(observation, "Save")
    assert result["verified"] is False
    assert result["matching_control_count"] is None
    assert result["observation_truncated"] is True
    assert "truncated" in result["detail"]


def test_ui_control_verifier_binds_optional_type_and_foreground_app():
    from desktop.screen_verification import verify_expected_control

    typed = verify_expected_control(
        _uia_observation([_element("Save", "MenuItem"), _element("Save", "Button")]),
        "Save",
        control_type="Button",
        expected_application_name="notepad.exe",
    )
    assert typed["verified"] is True
    assert typed["matched_control"]["control_type"] == "Button"

    wrong_app = verify_expected_control(
        _uia_observation([_element("Save")], "chrome.exe"),
        "Save",
        expected_application_name="notepad.exe",
    )
    assert wrong_app["verified"] is False
    assert "did not match" in wrong_app["detail"]


@pytest.mark.parametrize(
    ("expected_name", "control_type"),
    [
        ("", None),
        ("x" * 161, None),
        ("Save\nDelete", None),
        ("Save", "Edit"),
    ],
)
def test_ui_control_verifier_rejects_malformed_criteria(expected_name, control_type):
    from desktop.screen_verification import verify_expected_control

    with pytest.raises(ValueError):
        verify_expected_control(
            _uia_observation([_element("Save")]),
            expected_name,
            control_type=control_type,
        )


def _change_observation(identity="window-1", text="Document saved", label="Save"):
    return {
        "application_name": "notepad.exe",
        "window_identity_consistent": True,
        "window_consistent": True,
        "foreground_window": {"window_identity": identity},
        "source_status": {"ocr": "available", "ui_automation": "available"},
        "source_captured_at": {
            "ocr": "2026-12-04T10:00:00+00:00",
            "ui_automation": "2026-12-04T10:00:01+00:00",
        },
        "source_observations": {"ui_automation": {"truncated": False}},
        "text_regions": [{
            "text": text,
            "confidence": 92.0,
            "bounds": {"left": 10, "top": 10, "right": 150, "bottom": 30},
        }],
        "interactive_elements": [{
            "name": label,
            "control_type": "Button",
            "enabled": True,
            "visible": True,
            "bounds": {"left": 10, "top": 40, "right": 80, "bottom": 60},
        }],
    }


def test_screen_change_uses_ephemeral_same_window_fingerprints():
    from desktop.screen_verification import (
        build_screen_change_baseline,
        verify_screen_context_change,
    )

    before = _change_observation()
    baseline = build_screen_change_baseline(before)
    assert baseline is not None
    assert "Document saved" not in repr(baseline)
    assert "Save" not in repr(baseline)

    unchanged = verify_screen_context_change(baseline, before, minimum_change_score=10)
    assert unchanged["verified"] is False
    assert unchanged["change_score"] == 0.0

    changed = verify_screen_context_change(
        baseline,
        _change_observation(text="Document exported", label="Open"),
        minimum_change_score=10,
        expected_application_name="Notepad.exe",
    )
    assert changed["verified"] is True
    assert changed["change_score"] == 100.0
    assert "not proof" in changed["detail"]


def test_screen_change_fails_closed_for_stale_identity_or_truncated_evidence():
    from desktop.screen_verification import (
        build_screen_change_baseline,
        verify_screen_context_change,
    )

    baseline = build_screen_change_baseline(_change_observation())
    assert baseline is not None
    changed_window = verify_screen_context_change(
        baseline, _change_observation(identity="another-window")
    )
    assert changed_window["verified"] is False
    assert "identity changed" in changed_window["detail"]

    truncated = _change_observation()
    truncated["source_observations"]["ui_automation"]["truncated"] = True
    assert build_screen_change_baseline(truncated) is None

def test_failed_verification_includes_safe_diagnostic_and_recommended_action():
    from desktop.screen_verification import add_verification_guidance

    result = add_verification_guidance({
        "verified": False,
        "method": "foreground_app_and_ocr_exact_token_phrase",
        "detail": "The expected text phrase was not found as a contiguous OCR token sequence.",
    })
    assert result["diagnostic_code"] == "expected_result_not_visible"
    assert "Re-inspect" in result["recommended_action"]
    assert result["retry_safety"] == "observation_only_native_action_not_replayed"


def test_focus_change_diagnostic_never_recommends_repeating_the_action():
    from desktop.screen_verification import add_verification_guidance

    result = add_verification_guidance({
        "verified": False,
        "detail": "Foreground application changed during post-action verification; result discarded.",
    })
    assert result["diagnostic_code"] == "foreground_changed"
    assert "Do not repeat" in result["recommended_action"]


def test_successful_verification_does_not_receive_failure_guidance():
    from desktop.screen_verification import add_verification_guidance

    result = add_verification_guidance({"verified": True, "detail": "Exact result observed."})
    assert result["diagnostic_code"] is None
    assert result["recommended_action"] is None


def test_verification_rejects_sensitive_expected_text_and_control_labels():
    from desktop.screen_verification import verify_expected_control

    with pytest.raises(ValueError, match="non-sensitive"):
        verify_expected_screen_text(
            _observation([("ordinary", 99.0)]), "cherry.user@example.com"
        )
    with pytest.raises(ValueError, match="non-sensitive"):
        verify_expected_control(
            _uia_observation([_element("Open")]), "cherry.user+work@example.co.in"
        )


def test_screen_change_baseline_is_withheld_for_sensitive_observation_values():
    from desktop.screen_verification import build_screen_change_baseline

    observation = _change_observation()
    observation["text_regions"][0]["text"] = "Account: cherry.user@example.com"
    assert build_screen_change_baseline(observation) is None

    observation = _change_observation()
    observation["interactive_elements"][0]["name"] = "Signed in as cherry.user@example.com"
    assert build_screen_change_baseline(observation) is None


def test_screen_change_fingerprint_scans_all_observation_metadata_fields():
    from desktop.screen_verification import build_screen_change_baseline

    for field, value in [
        ("text", "Account: cherry.user@example.com"),
        ("window_title", "Inbox cherry.user@example.com"),
        ("foreground_window", {"window_title": "Inbox cherry.user@example.com"}),
        ("source_observations", {"ocr": {"debug": "Password: " + "x" * 12}}),
    ]:
        observation = _change_observation()
        observation[field] = value
        assert build_screen_change_baseline(observation) is None, field


def test_screen_change_rejects_sensitive_expected_application_name():
    from desktop.screen_verification import verify_screen_context_change

    with pytest.raises(ValueError, match="Expected application name"):
        verify_screen_context_change(
            _change_observation(), _change_observation(),
            expected_application_name="cherry.user@example.com",
        )


def test_text_and_control_verification_reject_sensitive_expected_application_names():
    from desktop.screen_verification import verify_expected_control

    with pytest.raises(ValueError, match="non-sensitive"):
        verify_expected_screen_text(
            _observation([("ordinary", 99.0)]), "ordinary",
            expected_application_name="cherry.user@example.com",
        )
    with pytest.raises(ValueError, match="non-sensitive"):
        verify_expected_control(
            _uia_observation([_element("Open")]), "Open",
            expected_application_name="API_KEY=" + "x" * 24,
        )
