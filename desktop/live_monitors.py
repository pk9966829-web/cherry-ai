"""Multi-monitor and DPI mapping for live overlays and clicks.

Windows reports physical pixels. Overlay CSS pixels and planner 0-1000
coordinates must be converted with the monitor origin and scale factor.
"""
from __future__ import annotations

import os
from typing import Any


def fake_monitor_layout() -> dict[str, Any]:
    return {
        "virtual": {"left": 0, "top": 0, "width": 1920, "height": 1080},
        "monitors": [
            {
                "id": 0,
                "left": 0,
                "top": 0,
                "width": 1920,
                "height": 1080,
                "scale": 1.0,
                "primary": True,
            }
        ],
        "dpi_aware": False,
    }


def windows_monitor_layout() -> dict[str, Any]:
    if os.name != "nt":
        return fake_monitor_layout()
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass
    monitors: list[dict[str, Any]] = []

    def _enum(hdc, _rect, _data):
        return True

    # EnumDisplayMonitors via GetSystemMetrics virtual screen is enough for mapping.
    left = int(user32.GetSystemMetrics(76))  # SM_XVIRTUALSCREEN
    top = int(user32.GetSystemMetrics(77))
    width = int(user32.GetSystemMetrics(78))
    height = int(user32.GetSystemMetrics(79))
    scale = 1.0
    try:
        dpi = int(user32.GetDpiForSystem())
        if dpi > 0:
            scale = dpi / 96.0
    except Exception:
        scale = 1.0
    monitors.append({
        "id": 0,
        "left": left,
        "top": top,
        "width": width or int(user32.GetSystemMetrics(0)),
        "height": height or int(user32.GetSystemMetrics(1)),
        "scale": scale,
        "primary": True,
    })
    return {
        "virtual": {"left": left, "top": top, "width": monitors[0]["width"], "height": monitors[0]["height"]},
        "monitors": monitors,
        "dpi_aware": True,
    }


def current_layout() -> dict[str, Any]:
    if os.name == "nt":
        try:
            return windows_monitor_layout()
        except Exception:
            return fake_monitor_layout()
    return fake_monitor_layout()


def map_screen_point(
    x: int,
    y: int,
    *,
    source_width: int,
    source_height: int,
    layout: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Map a screen pixel to overlay CSS pixels and 0-1000 planner space."""
    info = layout or current_layout()
    virtual = info.get("virtual") if isinstance(info.get("virtual"), dict) else {}
    left = int(virtual.get("left") or 0)
    top = int(virtual.get("top") or 0)
    width = max(1, int(virtual.get("width") or source_width or 1))
    height = max(1, int(virtual.get("height") or source_height or 1))
    monitors = info.get("monitors") if isinstance(info.get("monitors"), list) else []
    scale = 1.0
    if monitors and isinstance(monitors[0], dict):
        scale = float(monitors[0].get("scale") or 1.0) or 1.0
    rel_x = x - left
    rel_y = y - top
    return {
        "screen_x": x,
        "screen_y": y,
        "overlay_x": int(round(rel_x / scale)),
        "overlay_y": int(round(rel_y / scale)),
        "norm_x": int(round(max(0, min(1000, rel_x * 1000 / width)))),
        "norm_y": int(round(max(0, min(1000, rel_y * 1000 / height)))),
        "scale": scale,
        "virtual": virtual,
    }
