"""One-app capture, password-manager masking, and provider consent.

Nothing here captures the screen. Callers apply the decision before a frame
is sent. Consent is a name and an acceptance, never an API key.
"""
from __future__ import annotations

import re
from typing import Any

from desktop.screen_privacy import is_sensitive_foreground_window

_PROVIDER = re.compile(r"^[A-Za-z][A-Za-z0-9 ._()\-]{0,60}$")
_SECRET_PROVIDER = re.compile(r"(sk-|bearer|api[_-]?key|secret)", re.I)


def _window_sensitive(window: dict[str, Any]) -> bool:
    app = window.get("application_name")
    title = window.get("title")
    if not isinstance(app, str) or not app.strip() or not isinstance(title, str) or not title.strip():
        return False
    return is_sensitive_foreground_window(app, title)


def redaction_rects(windows: list[Any] | None) -> list[dict[str, int]]:
    """Rectangles that must be blacked out before a frame leaves the computer."""
    rects: list[dict[str, int]] = []
    for window in windows or []:
        if not isinstance(window, dict) or not _window_sensitive(window):
            continue
        bounds = window.get("bounds")
        if not isinstance(bounds, dict):
            continue
        rect: dict[str, int] = {}
        for key in ("left", "top", "right", "bottom"):
            value = bounds.get(key)
            if type(value) is not int:
                rect = {}
                break
            rect[key] = value
        if len(rect) == 4 and rect["right"] > rect["left"] and rect["bottom"] > rect["top"]:
            rects.append(rect)
    return rects


def capture_decision(
    *,
    private: bool,
    target_app: str | None,
    foreground_app: str | None,
    windows: list[Any] | None,
) -> dict[str, Any]:
    masks = redaction_rects(windows)
    items = [window for window in (windows or []) if isinstance(window, dict)]
    if items and all(_window_sensitive(window) for window in items):
        return {"allow": False, "reason": "sensitive_windows_only", "mask": masks, "capture": "none"}
    if private:
        target = target_app.strip().casefold() if isinstance(target_app, str) else ""
        foreground = foreground_app.strip().casefold() if isinstance(foreground_app, str) else ""
        if not target or target != foreground:
            return {"allow": False, "reason": "private_mode_requires_target_app", "mask": masks, "capture": "none"}
        return {"allow": True, "reason": "one_app", "mask": masks, "capture": "target_window_only"}
    return {"allow": True, "reason": "whole_screen", "mask": masks, "capture": "display_with_masks"}


class ProviderConsent:
    """Per-account acceptance of a named provider. Keys are rejected as names."""

    def __init__(self) -> None:
        self._accepted: set[tuple[str, str]] = set()

    def statement(self, provider: str) -> str:
        name = self._provider(provider)
        return (
            f"CHERRY AI sends the screen, and the text of the app you asked it to use, "
            f"to {name} while this session is running. Nothing is captured until you accept."
        )

    def accept(self, account_id: str, provider: str) -> None:
        account = self._account(account_id)
        name = self._provider(provider)
        self._accepted.add((account, name.casefold()))

    def allows(self, account_id: str, provider: str) -> bool:
        try:
            account = self._account(account_id)
            name = self._provider(provider)
        except ValueError:
            return False
        return (account, name.casefold()) in self._accepted

    @staticmethod
    def _account(account_id: str) -> str:
        if not isinstance(account_id, str) or not 1 <= len(account_id.strip()) <= 80:
            raise ValueError("An account id is required.")
        return account_id.strip()

    @staticmethod
    def _provider(provider: str) -> str:
        if not isinstance(provider, str) or not _PROVIDER.fullmatch(provider.strip()):
            raise ValueError("Provider name is not allowed.")
        name = provider.strip()
        if _SECRET_PROVIDER.search(name) or max(len(part) for part in name.split()) > 24:
            raise ValueError("Provider name must not contain a key or token.")
        return name
