"""Regression: shared allow-list covers keys the executor historically supported."""
from __future__ import annotations

from desktop.local_allowlist import ALLOWED_SHORTCUTS, SAFE_APP_ALIASES, is_allowed_shortcut

# Historical executor core set must remain available after Phase D expansion.
_LEGACY_SHORTCUTS = {
    "CTRL+A",
    "CTRL+C",
    "CTRL+V",
    "CTRL+X",
    "CTRL+Z",
    "CTRL+Y",
    "CTRL+S",
    "CTRL+F",
    "CTRL+L",
    "CTRL+W",
    "CTRL+SHIFT+T",
    "ESC",
    "TAB",
    "BACKSPACE",
}

_LEGACY_APPS = {
    "chrome",
    "google chrome",
    "edge",
    "microsoft edge",
    "vscode",
    "visual studio code",
    "notepad",
    "calculator",
    "file explorer",
    "explorer",
    "task manager",
}


def test_legacy_shortcuts_still_allowed():
    for name in _LEGACY_SHORTCUTS:
        assert name in ALLOWED_SHORTCUTS
        assert is_allowed_shortcut(name)


def test_legacy_apps_still_safe():
    for name in _LEGACY_APPS:
        assert name in SAFE_APP_ALIASES


def test_phase_d_expansions_present():
    for name in ("LEFT", "RIGHT", "ENTER", "PAGEUP", "CTRL+T", "F5"):
        assert name in ALLOWED_SHORTCUTS
    for name in ("paint", "wordpad", "photos"):
        assert name in SAFE_APP_ALIASES
