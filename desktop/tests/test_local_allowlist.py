"""Tests for Phase D local allow-lists."""
from __future__ import annotations

from desktop.local_allowlist import (
    ALLOWED_SHORTCUTS,
    is_allowed_shortcut,
    is_safe_app_alias,
    normalize_shortcut,
)


def test_core_editing_shortcuts_present():
    for name in ("CTRL+C", "CTRL+V", "CTRL+Z", "CTRL+S", "ENTER", "ESC", "TAB"):
        assert name in ALLOWED_SHORTCUTS
        assert is_allowed_shortcut(name)


def test_navigation_shortcuts_present():
    for name in ("LEFT", "RIGHT", "UP", "DOWN", "HOME", "END", "PAGEUP", "PAGEDOWN"):
        assert name in ALLOWED_SHORTCUTS


def test_browser_tab_shortcuts():
    assert "CTRL+T" in ALLOWED_SHORTCUTS
    assert "CTRL+N" in ALLOWED_SHORTCUTS
    assert "CTRL+SHIFT+T" in ALLOWED_SHORTCUTS


def test_dangerous_shortcuts_absent():
    for name in ("ALT+F4", "CTRL+ALT+DELETE", "WIN+L", "CTRL+SHIFT+ESC"):
        assert name not in ALLOWED_SHORTCUTS
        assert is_allowed_shortcut(name) is False


def test_normalize_shortcut_aliases():
    assert normalize_shortcut("return") == "ENTER"
    assert normalize_shortcut("escape") == "ESC"
    assert normalize_shortcut("pgup") == "PAGEUP"
    assert normalize_shortcut("  ctrl+c  ") == "CTRL+C"


def test_safe_apps_include_phase_d_extras():
    for name in ("paint", "wordpad", "snipping tool", "photos", "settings"):
        assert is_safe_app_alias(name)


def test_shell_not_in_safe_executor_apps():
    assert is_safe_app_alias("cmd") is False
    assert is_safe_app_alias("powershell") is False
    assert is_safe_app_alias("command prompt") is False


def test_shortcut_key_tuples_non_empty():
    for name, codes in ALLOWED_SHORTCUTS.items():
        assert isinstance(codes, tuple) and len(codes) >= 1
        assert all(isinstance(c, int) and 0 < c < 256 for c in codes), name
