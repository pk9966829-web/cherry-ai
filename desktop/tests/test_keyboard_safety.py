"""Unit tests for desktop.keyboard_safety (no live Windows input required)."""
from __future__ import annotations

import pytest

from desktop.keyboard_safety import KeyboardSafetyError, dispatch_approved_keyboard


def test_rejects_unknown_shortcut() -> None:
    with pytest.raises(KeyboardSafetyError, match="allow-list"):
        dispatch_approved_keyboard("shortcut", "CTRL+ALT+DEL")


def test_rejects_empty_or_oversized_text() -> None:
    with pytest.raises(KeyboardSafetyError, match="1–500"):
        dispatch_approved_keyboard("text", "")
    with pytest.raises(KeyboardSafetyError, match="1–500"):
        dispatch_approved_keyboard("text", "x" * 501)


def test_rejects_control_characters_in_text() -> None:
    with pytest.raises(KeyboardSafetyError, match="control"):
        dispatch_approved_keyboard("text", "hello\nworld")


def test_rejects_unknown_kind() -> None:
    with pytest.raises(KeyboardSafetyError, match="Unknown"):
        dispatch_approved_keyboard("paste", "x")


def test_non_windows_platform_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    import desktop.keyboard_safety as mod

    monkeypatch.setattr(mod, "_is_windows", lambda: False)
    with pytest.raises(KeyboardSafetyError, match="Windows"):
        dispatch_approved_keyboard("shortcut", "CTRL+C")
