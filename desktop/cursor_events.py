"""Facts about a mouse action that Windows already accepted.

This module does not move the pointer or send clicks.
"""
from __future__ import annotations

from typing import Any, Callable


def virtual_absolute(x: int, y: int, left: int, top: int, width: int, height: int) -> tuple[int, int]:
    """Map a pixel on the virtual desktop to Windows absolute mouse units."""
    if width <= 1 or height <= 1:
        raise ValueError("The virtual desktop size is not usable.")
    if not (left <= x < left + width and top <= y < top + height):
        raise ValueError("The point is outside the virtual desktop.")
    dx = int((x - left) * 65535 / (width - 1))
    dy = int((y - top) * 65535 / (height - 1))
    return dx, dy


def bounds_center(bounds: dict[str, Any]) -> tuple[int, int] | None:
    checked = verified_bounds(bounds, None, None)
    if checked is None:
        return None
    return (
        (checked["left"] + checked["right"]) // 2,
        (checked["top"] + checked["bottom"]) // 2,
    )


def verified_bounds(bounds: Any, x: int | None, y: int | None) -> dict[str, int] | None:
    """Accept bounds only when they are a real rectangle containing the point."""
    if not isinstance(bounds, dict):
        return None
    try:
        left, top, right, bottom = (int(bounds[key]) for key in ("left", "top", "right", "bottom"))
    except (KeyError, TypeError, ValueError):
        return None
    if left >= right or top >= bottom:
        return None
    if x is not None and y is not None and not (left <= x < right and top <= y < bottom):
        return None
    return {"left": left, "top": top, "right": right, "bottom": bottom}


def cursor_event(
    kind: str,
    x: int,
    y: int,
    *,
    status: str,
    detail: str,
    bounds: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if kind not in {"move", "click", "double_click", "right_click", "scroll"}:
        raise ValueError("Unknown cursor event.")
    if status not in {"completed", "failed", "cancelled"}:
        raise ValueError("Unknown cursor status.")
    point_x, point_y = int(x), int(y)
    reliable = verified_bounds(bounds, point_x, point_y) if status == "completed" else None
    return {
        "type": f"cursor.{kind}",
        "x": point_x,
        "y": point_y,
        "status": status,
        "detail": detail[:240],
        "verified_bounds": reliable,
    }


def automation_stopped(cancel_check: Callable[[], bool] | None) -> bool:
    return bool(cancel_check and cancel_check())
