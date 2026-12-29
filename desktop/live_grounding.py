"""Ground click targets with UI Automation when a unique named control exists."""
from __future__ import annotations

from typing import Any, Callable


class FakeAccessibilityTree:
    def __init__(self, elements: list[dict[str, Any]] | None = None) -> None:
        self.elements = list(elements or [])

    def find(self, name: str) -> dict[str, Any] | None:
        wanted = name.strip().casefold()
        matches = [
            item for item in self.elements
            if str(item.get("name") or "").strip().casefold() == wanted
        ]
        if len(matches) == 1:
            return dict(matches[0])
        return None


def ground_click(
    step: dict[str, Any],
    *,
    tree: Any | None = None,
    inspect: Callable[[], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Prefer a unique accessibility match; otherwise keep model coordinates."""
    grounded = dict(step)
    arguments = dict(step.get("arguments") or {})
    name = str(arguments.get("name") or arguments.get("label") or step.get("title") or "").strip()
    match = None
    if tree is not None and name:
        match = tree.find(name)
    elif inspect is not None and name:
        fake = FakeAccessibilityTree(inspect())
        match = fake.find(name)
    if match and isinstance(match.get("bounds"), dict):
        bounds = match["bounds"]
        left, top = int(bounds.get("left") or 0), int(bounds.get("top") or 0)
        right, bottom = int(bounds.get("right") or left), int(bounds.get("bottom") or top)
        arguments["x"] = (left + right) // 2
        arguments["y"] = (top + bottom) // 2
        arguments.setdefault("button", "left")
        grounded["capability"] = "device.mouse.click"
        grounded["arguments"] = {"x": arguments["x"], "y": arguments["y"], "button": arguments["button"]}
        grounded["grounding"] = {"method": "uia", "name": match.get("name"), "bounds": bounds}
        return grounded
    grounded["grounding"] = {"method": "coordinates", "name": name or None}
    return grounded
