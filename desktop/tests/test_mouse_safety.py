"""Unit tests for desktop.mouse_safety (no live Windows input required)."""
from __future__ import annotations

import pytest

from desktop.mouse_safety import MouseSafetyError, dispatch_approved_mouse


def test_rejects_out_of_range_coordinates() -> None:
    with pytest.raises(MouseSafetyError, match="coordinates"):
        dispatch_approved_mouse("click", -1, 10, "left")
    with pytest.raises(MouseSafetyError, match="coordinates"):
        dispatch_approved_mouse("click", 10, 40000, "left")


def test_rejects_unsupported_click_button() -> None:
    with pytest.raises(MouseSafetyError, match="left and right"):
        dispatch_approved_mouse("click", 100, 100, "middle")


def test_rejects_invalid_scroll_deltas() -> None:
    with pytest.raises(MouseSafetyError, match="Scroll"):
        dispatch_approved_mouse("scroll", 100, 100, 0)
    with pytest.raises(MouseSafetyError, match="Scroll"):
        dispatch_approved_mouse("scroll", 100, 100, 50)  # not multiple of 120
    with pytest.raises(MouseSafetyError, match="Scroll"):
        dispatch_approved_mouse("scroll", 100, 100, 2400)  # over bound


def test_non_windows_platform_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    import desktop.mouse_safety as mod

    monkeypatch.setattr(mod, "_is_windows", lambda: False)
    with pytest.raises(MouseSafetyError, match="Windows"):
        dispatch_approved_mouse("click", 100, 100, "left")
