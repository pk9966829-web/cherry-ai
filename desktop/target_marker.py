"""Describe where a desktop step would act. This does not execute it."""
from __future__ import annotations

from typing import Any


def target_marker(step: Any) -> dict[str, Any]:
    if not isinstance(step, dict):
        return {
            "label": "Desktop action",
            "capability": "",
            "point": None,
            "anchor": None,
            "typed": None,
            "uses_existing_approval": True,
        }
    capability = str(step.get("capability") or "")
    arguments = step.get("arguments") if isinstance(step.get("arguments"), dict) else {}
    title = step.get("title") if isinstance(step.get("title"), str) else ""
    point = None
    x, y = arguments.get("x"), arguments.get("y")
    if type(x) is int and type(y) is int:
        point = {"x": x, "y": y}
    anchor = arguments.get("anchor") if arguments.get("anchor") == "foreground_center" else None
    label = title.strip()[:180] or capability or "Desktop action"
    typed = None
    if capability == "device.keyboard.type_text":
        from desktop.secret_policy import typed_summary
        typed = typed_summary(arguments.get("text"))
        label = "Type text"
    return {
        "label": label,
        "capability": capability,
        "point": point,
        "anchor": anchor,
        "typed": typed,
        "uses_existing_approval": True,
    }
