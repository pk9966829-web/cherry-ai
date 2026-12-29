"""Risk classification for CHERRY AI desktop capabilities and UI labels.

Inspired by open-source desktop-agent safety patterns (including Opensky's
cost classification ideas under the MIT license). This module is original
CHERRY AI code: it maps CHERRY capability names and conservative label
heuristics onto risk tiers that the plan guard and executor can enforce.

A model cannot lower risk. Declared high-risk labels and capabilities always
require approval; only the runtime/policy layer can authorize them.
"""
from __future__ import annotations

import re
from enum import IntEnum
from typing import Any


class RiskLevel(IntEnum):
    """Ordered risk tiers. Higher numbers are stricter."""

    NONE = 0
    LOW = 1
    MEDIUM = 2
    HIGH = 3
    CRITICAL = 4


# Capability → baseline risk when arguments are otherwise safe.
CAPABILITY_RISK: dict[str, RiskLevel] = {
    "device.app.launch": RiskLevel.LOW,
    "device.app.wait_foreground": RiskLevel.NONE,
    "device.browser.open_url": RiskLevel.MEDIUM,
    "device.volume.set": RiskLevel.LOW,
    "device.volume.action": RiskLevel.LOW,
    "device.keyboard.shortcut": RiskLevel.MEDIUM,
    "device.keyboard.type_text": RiskLevel.MEDIUM,
    "device.mouse.click": RiskLevel.MEDIUM,
    "device.mouse.scroll": RiskLevel.LOW,
    "device.files.list": RiskLevel.LOW,
    "device.files.preview": RiskLevel.LOW,
    "device.files.create_text": RiskLevel.MEDIUM,
    "screen.observe": RiskLevel.LOW,
    "screen.capture_ocr": RiskLevel.LOW,
    "screen.inspect_elements": RiskLevel.LOW,
    "screen.inspect_context": RiskLevel.LOW,
    "screen.verify_text": RiskLevel.NONE,
    "screen.verify_control": RiskLevel.NONE,
    "screen.verify_change": RiskLevel.NONE,
    "device.ui.click_element": RiskLevel.HIGH,
    "device.ui.click_named_element": RiskLevel.HIGH,
    "device.window.list": RiskLevel.LOW,
    "device.window.focus": RiskLevel.MEDIUM,
    "device.clipboard.read": RiskLevel.HIGH,
    "device.clipboard.write": RiskLevel.HIGH,
    "device.dialog.respond": RiskLevel.HIGH,
    "device.dialog.file": RiskLevel.HIGH,
    "device.browser.find": RiskLevel.MEDIUM,
}

# Labels that commonly trigger consequential actions. Latin word boundaries
# reduce false positives (e.g. "Bookmarks" is not "Book").
_HIGH_RISK_LABEL = re.compile(
    r"\b("
    r"delete|remove|erase|trash|discard|uninstall|wipe|destroy|"
    r"pay(?:ment)?|buy|purchase|check\s?out|subscribe|donate|transfer|withdraw|"
    r"order(?:\s+now)?|place\s+order|submit|send|publish|post|confirm|"
    r"share|invite|grant|revoke|sign\s*out|log\s*out|"
    r"shutdown|restart|format|reset|install|"
    r"close\s+account|cancel\s+subscription"
    r")\b",
    re.IGNORECASE,
)

_CRITICAL_LABEL = re.compile(
    r"\b("
    r"format\s+(?:disk|drive|card)|wipe\s+(?:disk|drive)|"
    r"delete\s+(?:account|all)|close\s+account|"
    r"transfer\s+(?:funds|money)|wire\s+transfer|"
    r"place\s+order|complete\s+purchase|confirm\s+payment"
    r")\b",
    re.IGNORECASE,
)

# Shortcuts that leave the local machine or are hard to reverse.
_HIGH_RISK_SHORTCUTS = {
    "CTRL+W",
    "CTRL+SHIFT+T",  # reopen can be surprising in bulk
}


def risk_for_capability(capability: str) -> RiskLevel:
    """Return the baseline risk for a registered desktop capability."""
    if not isinstance(capability, str) or not capability.strip():
        return RiskLevel.HIGH
    return CAPABILITY_RISK.get(capability.strip(), RiskLevel.HIGH)


def risk_for_label(label: str | None) -> RiskLevel:
    """Classify a visible control label. Unknown or empty → HIGH (fail closed)."""
    if not isinstance(label, str) or not label.strip():
        return RiskLevel.HIGH
    text = label.strip()
    if _CRITICAL_LABEL.search(text):
        return RiskLevel.CRITICAL
    if _HIGH_RISK_LABEL.search(text):
        return RiskLevel.HIGH
    return RiskLevel.MEDIUM


def risk_for_shortcut(shortcut: str | None) -> RiskLevel:
    if not isinstance(shortcut, str) or not shortcut.strip():
        return RiskLevel.HIGH
    key = shortcut.strip().upper().replace(" ", "")
    if key in _HIGH_RISK_SHORTCUTS:
        return RiskLevel.HIGH
    return RiskLevel.MEDIUM


def risk_for_step(step: dict[str, Any]) -> RiskLevel:
    """Compute the effective risk of one planned step (capability + arguments)."""
    if not isinstance(step, dict):
        return RiskLevel.HIGH
    capability = str(step.get("capability") or step.get("action") or "").strip()
    base = risk_for_capability(capability)
    args = step.get("arguments") if isinstance(step.get("arguments"), dict) else {}
    # Promote risk when arguments name a consequential control or payload.
    label = args.get("name") or args.get("target_name") or args.get("label")
    if isinstance(label, str) and label.strip():
        base = max(base, risk_for_label(label))
    shortcut = args.get("shortcut") or args.get("keys")
    if isinstance(shortcut, str) and shortcut.strip():
        base = max(base, risk_for_shortcut(shortcut))
    text = args.get("text") or args.get("value")
    if isinstance(text, str) and len(text) > 2000:
        # Large type payloads are treated as higher risk (harder to review).
        base = max(base, RiskLevel.HIGH)
    url = args.get("url")
    if isinstance(url, str) and url.strip():
        # Opening URLs is at least MEDIUM; non-HTTPS already rejected elsewhere.
        base = max(base, RiskLevel.MEDIUM)
    return base


def requires_explicit_approval(level: RiskLevel) -> bool:
    """HIGH and CRITICAL always need an explicit approval gate."""
    return level >= RiskLevel.HIGH


def requires_fresh_observation_after(level: RiskLevel) -> bool:
    """After MEDIUM+ input actions, force a new screen observation before more input."""
    return level >= RiskLevel.MEDIUM
