"""Plain-language readiness. A model key is reported only as present or not."""
from __future__ import annotations

from typing import Any

CHECKS = (
    "screen_recording",
    "ui_automation",
    "microphone",
    "model_key_present",
)
_MESSAGES = {
    "screen_recording": "Screen capture permission is missing. Turn it on for CHERRY AI, then open the app again.",
    "ui_automation": "UI Automation is not available, so CHERRY AI cannot see controls in other windows.",
    "microphone": "Microphone permission is missing, so push-to-talk cannot hear you.",
    "model_key_present": "No model key is configured. Add one in the backend environment. The key itself is never shown.",
}


def readiness_report(probes: Any) -> dict[str, Any]:
    """Return problems for the known checks. Unknown fields, including secrets, are dropped."""
    source = probes if isinstance(probes, dict) else {}
    problems = []
    for name in CHECKS:
        if source.get(name) is not True:
            problems.append({"check": name, "message": _MESSAGES[name]})
    return {
        "ready": not problems,
        "problems": problems,
        "model_key_present": source.get("model_key_present") is True,
    }
