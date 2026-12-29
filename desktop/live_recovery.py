"""Detect stuck screens, unexpected dialogs, and wrong-window focus.

Recovery never executes an action. It only recommends replan, ask the user,
or an undo hint. The live loop still gates any later step.
"""
from __future__ import annotations

from typing import Any

DIALOG_MARKERS = (
    "save changes",
    "do you want to save",
    "don't save",
    "allow this app",
    "user account control",
    "are you sure",
)
UNDO_HINTS = {
    "device.keyboard.type_text": "CTRL+Z can undo the last typed text if the app supports it.",
    "device.clipboard.write": "The previous clipboard contents were replaced.",
    "device.window.focus": "Focus the previous window if this was the wrong target.",
    "device.browser.open_url": "CTRL+W closes the tab only after approval.",
}


def assess_recovery(
    *,
    before_digest: str,
    after_digest: str,
    capability: str,
    expected_window: str = "",
    foreground_title: str = "",
    visible_text: str = "",
    success: bool = True,
) -> dict[str, Any]:
    text = f"{visible_text} {foreground_title}".casefold()
    dialog = next((marker for marker in DIALOG_MARKERS if marker in text), "")
    unchanged = bool(before_digest and after_digest and before_digest == after_digest and capability not in {
        "screen.observe",
        "device.window.list",
        "device.clipboard.read",
    })
    wrong_window = bool(
        expected_window
        and foreground_title
        and expected_window.casefold() not in foreground_title.casefold()
    )
    if dialog:
        action = "ask_user"
        reason = f"Unexpected dialog detected: {dialog}."
    elif wrong_window:
        action = "replan"
        reason = f"Foreground window '{foreground_title}' does not match '{expected_window}'."
    elif not success or unchanged:
        action = "replan"
        reason = "The screen did not change after the action, or the action failed."
    else:
        action = "continue"
        reason = ""
    return {
        "action": action,
        "reason": reason,
        "stuck": unchanged,
        "dialog": dialog,
        "wrong_window": wrong_window,
        "undo_hint": UNDO_HINTS.get(capability, ""),
        "ask_user": action == "ask_user",
    }
