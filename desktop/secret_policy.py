"""Secret handling for desktop actions.

Original CHERRY AI policy. It does not read password fields, does not log typed
text, and does not let a caller lower approval for send, delete, pay, quit,
close, or credential entry.
"""
from __future__ import annotations

import re
from typing import Any

_PASSWORD_TYPE = re.compile(r"password|secure", re.I)
_PASSWORD_NAME = re.compile(r"\b(password|passcode|passphrase|pin|otp|cvv)\b", re.I)
_PAYMENT = re.compile(r"(?:\d[ -]?){13,19}")
_SECRET_WORD = re.compile(
    r"\b(password|passcode|passphrase|otp|one[- ]time|pin|cvv|cvc|card number|ssn)\b",
    re.I,
)
_ALWAYS_LABEL = re.compile(
    r"\b("
    r"delete|remove|erase|pay(?:ment)?|buy|purchase|checkout|send|submit|transfer|"
    r"quit|exit|close\s+(?:window|tab|document)|sign\s*in|log\s*in|password"
    r")\b",
    re.I,
)

# Closing or quitting cannot be turned into a silent shortcut.
ALWAYS_ASK_SHORTCUTS = frozenset({"CTRL+W", "CTRL+F4", "ALT+F4", "CTRL+Q"})


def is_password_control(control_type: Any, name: Any = "", is_password: Any = None) -> bool:
    """True when a control must not be read or used as a click target."""
    if is_password is True:
        return True
    if isinstance(control_type, str) and _PASSWORD_TYPE.search(control_type):
        return True
    if isinstance(name, str) and _PASSWORD_NAME.search(name):
        return True
    return False


def typed_summary(text: Any) -> dict[str, Any]:
    """Length and kind only. The characters themselves are never returned."""
    if not isinstance(text, str):
        return {"chars": 0, "kind": "text"}
    if _PAYMENT.search(text):
        kind = "payment"
    elif _SECRET_WORD.search(text):
        kind = "secret"
    else:
        kind = "text"
    return {"chars": len(text), "kind": kind}


def _shortcut(arguments: dict[str, Any]) -> str:
    raw = arguments.get("shortcut") or arguments.get("keys") or ""
    if not isinstance(raw, str):
        return ""
    return raw.strip().upper().replace(" ", "")


def approval_cannot_be_lowered(capability: Any, arguments: Any) -> bool:
    """True when this step must wait for approval even if a caller asked to skip it."""
    if not isinstance(arguments, dict):
        arguments = {}
    if _shortcut(arguments) in ALWAYS_ASK_SHORTCUTS:
        return True
    label = arguments.get("name") or arguments.get("label") or arguments.get("target_name")
    if isinstance(label, str) and _ALWAYS_LABEL.search(label):
        return True
    if capability == "device.keyboard.type_text":
        summary = typed_summary(arguments.get("text"))
        if summary["kind"] != "text":
            return True
    return False
