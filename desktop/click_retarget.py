"""Refuse stale coordinate clicks after a window moves.

If a fresh observation named the control under the old point, and that same
label is still unique, the click moves to the control's current center.
Otherwise the old coordinates are not used.
"""
from __future__ import annotations

from typing import Any


def _bounds(value: Any) -> dict[str, int] | None:
    if not isinstance(value, dict):
        return None
    parsed: dict[str, int] = {}
    for key in ("left", "top", "right", "bottom"):
        raw = value.get(key)
        if isinstance(raw, bool) or not isinstance(raw, int):
            return None
        parsed[key] = raw
    if parsed["left"] >= parsed["right"] or parsed["top"] >= parsed["bottom"]:
        return None
    return parsed


def _contains(bounds: dict[str, int], x: int, y: int) -> bool:
    return bounds["left"] <= x < bounds["right"] and bounds["top"] <= y < bounds["bottom"]


def _label_at(controls: list[Any], x: int, y: int) -> str | None:
    found: list[str] = []
    for control in controls:
        if not isinstance(control, dict):
            continue
        bounds = _bounds(control.get("bounds"))
        text = control.get("text") or control.get("name")
        if bounds is None or not isinstance(text, str) or not text.strip():
            continue
        if _contains(bounds, x, y):
            found.append(" ".join(text.split()).casefold())
    unique = list(dict.fromkeys(found))
    if len(unique) != 1:
        return None
    return unique[0]


def _center(bounds: dict[str, int]) -> tuple[int, int]:
    return (bounds["left"] + bounds["right"]) // 2, (bounds["top"] + bounds["bottom"]) // 2


def decide_click(
    anchor: dict[str, Any] | None,
    x: int,
    y: int,
    current_bounds: dict[str, Any] | None,
    current_controls: list[Any] | None,
) -> dict[str, Any]:
    """Return the coordinates to use, or a refusal. Never invents an unlabeled point."""
    if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, int) or not isinstance(y, int):
        return {"ok": False, "message": "Click coordinates are invalid. Nothing was clicked."}
    remembered = _bounds((anchor or {}).get("bounds") if isinstance(anchor, dict) else None)
    current = _bounds(current_bounds)
    if remembered is None or current is None or remembered == current:
        return {"ok": True, "x": x, "y": y, "reason": "unmoved_or_unknown"}
    label = _label_at(list((anchor or {}).get("controls") or []), x, y)
    if label is None:
        return {
            "ok": False,
            "message": "The window moved and the old point is not on a named control. The click was cancelled.",
        }
    matches = []
    for control in current_controls or []:
        if not isinstance(control, dict):
            continue
        text = control.get("text") or control.get("name")
        bounds = _bounds(control.get("bounds"))
        if bounds is None or not isinstance(text, str):
            continue
        if " ".join(text.split()).casefold() == label:
            matches.append(bounds)
    if len(matches) != 1:
        return {
            "ok": False,
            "message": "The window moved and that control could not be found again. The click was cancelled.",
        }
    nx, ny = _center(matches[0])
    return {"ok": True, "x": nx, "y": ny, "reason": "retargeted", "label": label}


def install_click_retarget(executor_module: Any, *, read_window=None) -> bool:
    """Wrap observation and mouse dispatch. Safe to call more than once."""
    cls = getattr(executor_module, "DesktopExecutor", None)
    if cls is None or getattr(cls, "_cherry_click_anchor_installed", False):
        return False
    observe = cls.__dict__.get("_dispatch_approved_screen_observation")
    mouse = cls.__dict__.get("_dispatch_approved_mouse")
    if observe is None or mouse is None:
        return False
    observe_fn = getattr(observe, "__func__", observe)
    mouse_fn = getattr(mouse, "__func__", mouse)
    error_type = getattr(executor_module, "UnsupportedCapability", RuntimeError)

    def wrapped_observe(self, *args, **kwargs):
        result = observe_fn(*args, **kwargs)
        observation = result.get("observation") if isinstance(result, dict) else None
        if isinstance(observation, dict):
            self._click_window_anchor = {
                "bounds": observation.get("window_bounds"),
                "controls": observation.get("controls") if isinstance(observation.get("controls"), list) else [],
            }
        return result

    def wrapped_mouse(self, kind, x, y, value):
        if kind == "click" and callable(read_window):
            current = read_window()
            if isinstance(current, dict):
                decision = decide_click(
                    getattr(self, "_click_window_anchor", None),
                    x,
                    y,
                    current.get("bounds"),
                    current.get("controls"),
                )
                if not decision.get("ok"):
                    raise error_type(str(decision.get("message") or "The click was cancelled."))
                x, y = decision["x"], decision["y"]
        return mouse_fn(kind, x, y, value)

    cls._dispatch_approved_screen_observation = wrapped_observe
    cls._dispatch_approved_mouse = wrapped_mouse
    cls._cherry_click_anchor_installed = True
    return True
