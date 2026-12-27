"""Phase E: map short spoken commands to desktop plan proposals.

This module never launches apps, sends keys, or clicks. It only returns
capability steps the existing planner and executor gates can accept later.
"""
from __future__ import annotations

import re
import time
from typing import Any

from desktop.local_allowlist import is_allowed_shortcut, is_safe_app_alias, normalize_shortcut

_OPEN = re.compile(r"^(?:please\s+)?(?:open|launch|start)\s+(.+)$", re.I)
_PRESS = re.compile(r"^(?:please\s+)?(?:press|hit)\s+(.+)$", re.I)
_SCROLL = re.compile(r"^(?:please\s+)?scroll\s+(up|down)(?:\s+a\s+bit)?$", re.I)
_NEXT_TAB = re.compile(r"^(?:please\s+)?next\s+tab$", re.I)
_PREVIOUS_TAB = re.compile(r"^(?:please\s+)?previous\s+tab$", re.I)
_ZOOM_IN = re.compile(r"^(?:please\s+)?zoom\s+in$", re.I)
_ZOOM_OUT = re.compile(r"^(?:please\s+)?zoom\s+out$", re.I)
_AGAIN = re.compile(r"^(?:please\s+)?(?:again|a\s+little\s+more)$", re.I)
_TYPE = re.compile(r"^(?:please\s+)?type\s+(.+)$", re.I)
_LOOK = re.compile(r"^(?:please\s+)?(?:look at(?: the)? screen|what(?:'s| is) on (?:the )?screen|observe(?: the)? screen)$", re.I)

_SECRET = re.compile(r"(password|passcode|otp|pin|cvv|card number)", re.I)


class RecentScroll:
    """Remember the last local scroll so 'again' can repeat it without a model."""

    def __init__(self, ttl_seconds: float = 15.0) -> None:
        self.ttl_seconds = ttl_seconds
        self._last: tuple[float, int] | None = None

    def remember(self, delta: int, now: float) -> None:
        self._last = (now, delta)

    def recall(self, now: float, *, little: bool) -> int | None:
        if self._last is None:
            return None
        remembered_at, delta = self._last
        if now - remembered_at > self.ttl_seconds:
            return None
        if not little:
            return delta
        snapped = int(round((delta / 2) / 120.0) * 120)
        if snapped == 0:
            snapped = 120 if delta > 0 else -120
        return snapped


RECENT_SCROLL = RecentScroll()


def _shortcut_step(shortcut: str) -> dict[str, Any]:
    return {
        "capability": "device.keyboard.shortcut",
        "target_platform": "desktop",
        "arguments": {"shortcut": shortcut},
        "verification_required": True,
    }


def _scroll_steps(delta: int) -> list[dict[str, Any]]:
    return [
        {
            "capability": "screen.observe",
            "target_platform": "desktop",
            "arguments": {},
            "verification_required": False,
        },
        {
            "capability": "device.mouse.scroll",
            "target_platform": "desktop",
            "arguments": {"delta": delta, "anchor": "foreground_center"},
            "verification_required": True,
        },
    ]


def propose_voice_desktop_steps(utterance: str, *, now: float | None = None) -> dict[str, Any] | None:
    """Return a proposal dict, or None if the phrase is not a desktop voice command."""
    if not isinstance(utterance, str):
        return None
    text = " ".join(utterance.strip().split())
    if not text or len(text) > 240:
        return None
    moment = time.monotonic() if now is None else now

    again = _AGAIN.match(text)
    if again:
        little = "little" in text.casefold()
        delta = RECENT_SCROLL.recall(moment, little=little)
        if delta is None:
            return {
                "recognized": True,
                "execution_authorized": False,
                "error": "There is no recent scroll to repeat. Nothing was run.",
                "steps": [],
            }
        RECENT_SCROLL.remember(delta, moment)
        return _proposal(text, _scroll_steps(delta))

    if _NEXT_TAB.match(text):
        return _proposal(text, [_shortcut_step("CTRL+TAB")])
    if _PREVIOUS_TAB.match(text):
        return _proposal(text, [_shortcut_step("CTRL+SHIFT+TAB")])
    if _ZOOM_IN.match(text):
        return _proposal(text, [_shortcut_step("CTRL+PLUS")])
    if _ZOOM_OUT.match(text):
        return _proposal(text, [_shortcut_step("CTRL+MINUS")])

    look = _LOOK.match(text)
    if look:
        return _proposal(text, [{
            "capability": "screen.observe",
            "target_platform": "desktop",
            "arguments": {},
            "verification_required": False,
        }])

    opened = _OPEN.match(text)
    if opened:
        name = opened.group(1).strip().rstrip(".").casefold()
        if not is_safe_app_alias(name):
            return {
                "recognized": True,
                "execution_authorized": False,
                "error": f"'{name}' is not on the desktop app allow-list.",
                "steps": [],
            }
        return _proposal(text, [{
            "capability": "device.app.launch",
            "target_platform": "desktop",
            "arguments": {"app": name},
            "verification_required": True,
        }])

    pressed = _PRESS.match(text)
    if pressed:
        shortcut = normalize_shortcut(pressed.group(1))
        if shortcut is None or not is_allowed_shortcut(shortcut):
            return {
                "recognized": True,
                "execution_authorized": False,
                "error": "That key is not on the shortcut allow-list.",
                "steps": [],
            }
        return _proposal(text, [{
            "capability": "device.keyboard.shortcut",
            "target_platform": "desktop",
            "arguments": {"shortcut": shortcut},
            "verification_required": True,
        }])

    scrolled = _SCROLL.match(text)
    if scrolled:
        direction = scrolled.group(1).casefold()
        amount = 120 if "bit" in text.casefold() else 240
        delta = -amount if direction == "down" else amount
        RECENT_SCROLL.remember(delta, moment)
        return _proposal(text, _scroll_steps(delta))

    typed = _TYPE.match(text)
    if typed:
        value = typed.group(1).strip()
        if _SECRET.search(value) or len(value) > 200 or "\n" in value:
            return {
                "recognized": True,
                "execution_authorized": False,
                "error": "Refusing to plan secret or oversized typed text.",
                "steps": [],
            }
        return _proposal(text, [
            {
                "capability": "screen.observe",
                "target_platform": "desktop",
                "arguments": {},
                "verification_required": False,
            },
            {
                "capability": "device.keyboard.type_text",
                "target_platform": "desktop",
                "arguments": {"text": value},
                "verification_required": True,
            },
        ])

    return None


def _proposal(utterance: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "recognized": True,
        "execution_authorized": False,
        "utterance": utterance,
        "steps": steps,
        "note": "Voice proposal only. Pairing, approval, and verification gates still apply.",
    }
