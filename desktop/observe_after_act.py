"""Phase B: observe-after-act helpers for desktop input actions.

After mouse, keyboard, or UI clicks, CHERRY AI must not treat “input delivered”
as “application outcome verified”. These helpers:

1. Capture a lightweight pre-input baseline (foreground window identity).
2. Re-check the foreground after dispatch.
3. Optionally compare a screen-change baseline when one was stored.
4. Always fail closed on outcome verification unless independent evidence exists.

Inspired by Opensky’s “look again after input” pattern (MIT); this module is
original CHERRY AI code.
"""
from __future__ import annotations

import os
from typing import Any

INPUT_KINDS_REQUIRING_OBSERVE = frozenset(
    {
        "mouse_click",
        "mouse_scroll",
        "keyboard_shortcut",
        "keyboard_text",
        "ui_click_element",
        "ui_click_named_element",
    }
)


def _foreground_snapshot() -> dict[str, Any] | None:
    """Return hwnd + title for the current foreground window, or None off-Windows."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        hwnd = int(user32.GetForegroundWindow() or 0)
        if not hwnd:
            return None
        buffer = ctypes.create_unicode_buffer(512)
        length = user32.GetWindowTextW(hwnd, buffer, len(buffer))
        title = buffer.value[: max(0, length)].strip()
        return {"hwnd": hwnd, "title": title[:200]}
    except Exception:
        return None


def capture_pre_input_baseline(
    *,
    screen_baseline: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Snapshot state immediately before an input action is dispatched."""
    foreground = _foreground_snapshot()
    return {
        "foreground": foreground,
        "screen_baseline": screen_baseline,
        "platform": "windows" if os.name == "nt" else os.name,
    }


def verify_post_input_outcome(
    baseline: dict[str, Any] | None,
    local_result: dict[str, Any] | None,
    *,
    kind: str,
    screen_change_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Classify post-input evidence. Never invent a successful application outcome.

    Returns a verification dict compatible with desktop.executor receipts.
    ``verified`` is True only when independent evidence of a meaningful change
    is present (e.g. screen-change check). Delivery alone is never enough.
    """
    if kind not in INPUT_KINDS_REQUIRING_OBSERVE:
        return {
            "verified": False,
            "method": "not_applicable",
            "detail": "This action kind is not covered by observe-after-act.",
        }

    delivered = bool(isinstance(local_result, dict) and local_result.get("success") is True)
    if not delivered:
        return {
            "verified": False,
            "method": "input_not_delivered",
            "detail": "The input action was not accepted by the local dispatcher.",
            "application_outcome_verified": False,
        }

    after = _foreground_snapshot()
    before_fg = None
    if isinstance(baseline, dict):
        before_fg = baseline.get("foreground")

    foreground_stable = False
    foreground_changed = False
    if (
        isinstance(before_fg, dict)
        and isinstance(after, dict)
        and before_fg.get("hwnd")
        and after.get("hwnd")
    ):
        if int(before_fg["hwnd"]) == int(after["hwnd"]):
            foreground_stable = True
        else:
            foreground_changed = True

    if isinstance(screen_change_result, dict) and screen_change_result.get("verified") is True:
        return {
            "verified": True,
            "method": "screen_change_after_input",
            "detail": "Independent screen-change evidence was observed after the input was delivered.",
            "application_outcome_verified": True,
            "foreground_stable": foreground_stable,
            "foreground_changed": foreground_changed,
            "delivery_confirmed": True,
        }

    if isinstance(screen_change_result, dict) and screen_change_result.get("verified") is False:
        return {
            "verified": False,
            "method": "screen_unchanged_after_input",
            "detail": (
                "Input was delivered, but no independent screen change was detected. "
                "Inspect a fresh observation before the next input; do not retry blindly."
            ),
            "application_outcome_verified": False,
            "foreground_stable": foreground_stable,
            "foreground_changed": foreground_changed,
            "delivery_confirmed": True,
            "recommend_observe": True,
        }

    detail_parts = [
        "Input was delivered to the OS.",
        "Application outcome was not independently verified.",
        "Capture screen.observe or screen.verify_change before further input.",
    ]
    if foreground_changed:
        detail_parts.append("Foreground window changed after the action; re-identify the target.")
    elif foreground_stable:
        detail_parts.append("Foreground window remained the same.")

    return {
        "verified": False,
        "method": "input_delivery_only",
        "detail": " ".join(detail_parts),
        "application_outcome_verified": False,
        "foreground_stable": foreground_stable,
        "foreground_changed": foreground_changed,
        "delivery_confirmed": True,
        "recommend_observe": True,
    }


def should_block_blind_retry(
    previous_result: dict[str, Any] | None,
    next_specification: dict[str, Any] | None,
) -> bool:
    """True when a follow-up input looks like a blind retry of an unverified action."""
    if not isinstance(previous_result, dict) or not isinstance(next_specification, dict):
        return False
    prev_spec = previous_result.get("specification") or previous_result.get("command")
    if not isinstance(prev_spec, dict):
        return False
    if prev_spec.get("kind") not in INPUT_KINDS_REQUIRING_OBSERVE:
        return False
    if next_specification.get("kind") not in INPUT_KINDS_REQUIRING_OBSERVE:
        return False
    if previous_result.get("verified") is True:
        return False
    keys = ("x", "y", "button", "delta", "shortcut", "text", "element_id", "name")
    for key in keys:
        if key in next_specification or key in prev_spec:
            if next_specification.get(key) != prev_spec.get(key):
                return False
    return next_specification.get("kind") == prev_spec.get("kind")
