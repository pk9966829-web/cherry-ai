"""Unit tests for desktop.receipts helpers."""
from __future__ import annotations

import pytest

from desktop.receipts import delivery_receipt, observation_receipt


def test_delivery_receipt_requires_method_and_detail() -> None:
    with pytest.raises(ValueError):
        delivery_receipt(method="", detail="ok")
    with pytest.raises(ValueError):
        delivery_receipt(method="SendInput", detail="")


def test_delivery_receipt_never_claims_outcome_verified() -> None:
    receipt = delivery_receipt(
        method="SendInput_after_native_local_approval",
        detail="OS accepted the input events.",
        target_window="Notepad",
        target={"x": 10, "y": 20, "coordinate_space": "absolute_screen_pixels"},
        accepted_events": 2,
    )
    assert receipt["success"] is True
    assert receipt["application_outcome_verified"] is False
    assert receipt["method"] == "SendInput_after_native_local_approval"
    assert receipt["target_window"] == "Notepad"
    assert receipt["target"]["coordinate_space"] == "absolute_screen_pixels"
    assert receipt["accepted_events"] == 2


def test_delivery_receipt_extra_does_not_override_core_fields() -> None:
    receipt = delivery_receipt(
        method="uia_click",
        detail="Click delivered.",
        extra={
            "application_outcome_verified": True,  # must be ignored
            "success": False,  # must be ignored
            "custom": "kept",
        },
    )
    assert receipt["application_outcome_verified"] is False
    assert receipt["success"] is True
    assert receipt["custom"] == "kept"


def test_observation_receipt_marks_untrusted() -> None:
    receipt = observation_receipt(
        method="foreground_ocr",
        observation={"text": "hello", "region_count": 1},
        limitations="OCR can misread text.",
    )
    assert receipt["success"] is True
    assert receipt["application_outcome_verified"] is False
    assert receipt["observation"]["method"] == "foreground_ocr"
    assert "untrusted" in receipt["detail"].lower()
    assert receipt["observation"]["limitations"] == "OCR can misread text."
