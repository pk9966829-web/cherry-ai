"""Phase E: map short spoken commands to desktop plan proposals.

This module never launches apps, sends keys, or clicks. It only returns
capability steps the existing planner and executor gates can accept later.
"""
from __future__ import annotations

import re
from typing import Any

from desktop.local_allowlist import is_allowed_shortcut, is_safe_app_alias, normalize_shortcut

_OPEN = re.compile(r"^(?:please\s+)?(?:open|launch|start)\s+(.+)$", re.I)
_PRESS = re.compile(r"^(?:please\s+)?(?:press|hit)\s+(.+)$", re.I)
_SCROLL = re.compile(r"^(?:please\s+)?scroll\s+(up|down)$", re.I)
_TYPE = re.compile(r"^(?:please\s+)?type\s+(.+)$", re.I)
_LOOK = re.compile(r"^(?:please\s+)?(?:look at(?: the)? screen|what(?:'s| is) on (?:the )?screen|observe(?: the)? screen)$", re.I)

_SECRET = re.compile(r"(password|passcode|otp|pin|cvv|card number)", re.I)


def propose_voice_desktop_steps(utterance: str) -> dict[str, Any] | None:
    """Return a proposal dict, or None if the phrase is not a desktop voice command."""
    if not isinstance(utterance, str):
        return None
    text = " ".join(utterance.strip().split())
    if not text or len(text) > 240:
        return None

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
        delta = -240 if direction == "down" else 240
        return _proposal(text, [
            {
                "capability": "screen.observe",
                "target_platform": "desktop",
                "arguments": {},
                "verification_required": False,
            },
            {
                "capability": "device.mouse.scroll",
                "target_platform": "desktop",
                "arguments": {"delta": delta},
                "verification_required": True,
            },
        ])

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
