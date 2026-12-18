from __future__ import annotations

import pytest

from desktop.screen_vision import ScreenVisionError, capture_foreground_ocr, parse_ocr_data


def test_visual_capture_is_windows_only(monkeypatch):
    monkeypatch.setattr("desktop.screen_vision.os.name", "posix")
    with pytest.raises(ScreenVisionError, match="only on Windows"):
        capture_foreground_ocr()


def test_ocr_parser_filters_low_confidence_and_maps_scaled_boxes():
    text, regions = parse_ocr_data({
        "text": ["Settings", "noise", "Save"],
        "conf": ["92.5", "12.0", "87"],
        "left": [20, 10, 200],
        "top": [10, 10, 40],
        "width": [80, 30, 50],
        "height": [20, 10, 20],
    }, scale=2.0)
    assert text == "Settings Save"
    assert len(regions) == 2
    assert regions[0]["bounds"] == {"left": 10, "top": 5, "right": 50, "bottom": 15}
    assert regions[0]["confidence"] == 92.5
    assert regions[0]["coordinate_space"] == "window_relative_pixels"


def test_ocr_parser_enforces_character_and_region_limits():
    data = {
        "text": ["one", "two", "three"],
        "conf": ["90", "90", "90"],
        "left": [0, 10, 20],
        "top": [0, 0, 0],
        "width": [5, 5, 5],
        "height": [5, 5, 5],
    }
    text, regions = parse_ocr_data(data, max_chars=7, max_regions=2)
    assert text == "one two"
    assert len(regions) == 2


def test_ocr_parser_rejects_invalid_output_bounds():
    with pytest.raises(ValueError):
        parse_ocr_data({}, scale=0)
    with pytest.raises(ValueError):
        parse_ocr_data({}, max_regions=0)

def test_sensitive_ocr_detector_blocks_high_confidence_secret_patterns():
    from desktop.screen_vision import contains_sensitive_ocr_content

    assert contains_sensitive_ocr_content("Your verification code: 482913")
    assert contains_sensitive_ocr_content("API token sk-abcdefghijklmnopqrstuvwxyz123456")
    assert contains_sensitive_ocr_content("Authorization eyJabcdefghijk.abcdefghijk.abcdefghijk")
    assert contains_sensitive_ocr_content("Private key")
    assert contains_sensitive_ocr_content("Card 4111 1111 1111 1111")
    assert not contains_sensitive_ocr_content("Open Settings and choose Display")
    assert not contains_sensitive_ocr_content("Order reference 1234567890123456")
    # Detection must scan the complete local OCR stream, not just the first
    # 4,000 characters or the first 30 UI regions returned to the caller.
    dense_window = ("ordinary interface text " * 250) + "verification code 482913"
    assert len(dense_window) > 4000
    assert contains_sensitive_ocr_content(dense_window)


def test_sensitive_ocr_detector_handles_invalid_input_safely():
    from desktop.screen_vision import contains_sensitive_ocr_content

    assert contains_sensitive_ocr_content("") is False
    assert contains_sensitive_ocr_content("ordinary text") is False
    assert contains_sensitive_ocr_content(None) is False


def test_sensitive_ocr_detector_blocks_account_email_addresses():
    from desktop.screen_vision import contains_sensitive_ocr_content

    assert contains_sensitive_ocr_content("Signed in as cherry.user@example.com")
    assert contains_sensitive_ocr_content("Contact: cherry.user+work@example.co.in")
    assert not contains_sensitive_ocr_content("Open Settings and choose Display")


def test_sensitive_ocr_detector_blocks_password_and_credential_assignments():
    from desktop.screen_vision import contains_sensitive_ocr_content

    assert contains_sensitive_ocr_content("Password: " + "x" * 12)
    assert contains_sensitive_ocr_content("passcode=" + "8" * 6)
    assert contains_sensitive_ocr_content("API key: " + "k" * 20)
    assert contains_sensitive_ocr_content("client_secret=" + "s" * 20)
    assert not contains_sensitive_ocr_content("Change your password in Settings")
    assert not contains_sensitive_ocr_content("API key settings are available")
