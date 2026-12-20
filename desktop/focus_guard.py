"""Foreground focus guard and DPI-aware screen metrics for advanced computer use.

Used by mouse/keyboard/UIA/OCR paths to keep actions bound to the approved
window and to convert logical coordinates under per-monitor DPI awareness.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any


class FocusGuardError(RuntimeError):
    pass


@dataclass(frozen=True)
class ForegroundSnapshot:
    hwnd: int
    title: str
    left: int
    top: int
    right: int
    bottom: int
    dpi: int
    scale: float  # dpi / 96.0

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)

    def contains_screen_point(self, x: int, y: int) -> bool:
        return self.left <= x < self.right and self.top <= y < self.bottom

    def to_dict(self) -> dict[str, Any]:
        return {
            "hwnd": self.hwnd,
            "title": self.title[:200],
            "bounds": {
                "left": self.left,
                "top": self.top,
                "right": self.right,
                "bottom": self.bottom,
            },
            "dpi": self.dpi,
            "scale": round(self.scale, 4),
            "coordinate_space": "absolute_screen_pixels",
        }


def _is_windows() -> bool:
    return os.name == "nt"


def capture_foreground(*, refuse_self: bool = True) -> ForegroundSnapshot:
    """Capture the current foreground window identity, bounds, and DPI."""
    if not _is_windows():
        raise FocusGuardError("Focus guard is available only on Windows.")

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL

    hwnd = int(user32.GetForegroundWindow() or 0)
    if not hwnd:
        raise FocusGuardError("No foreground window is available.")
    if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
        raise FocusGuardError("Foreground window is hidden or minimized.")

    buf = ctypes.create_unicode_buffer(512)
    length = user32.GetWindowTextW(hwnd, buf, len(buf))
    title = buf.value[: max(0, length)].strip()
    lowered = title.casefold()
    if not title:
        raise FocusGuardError("Refusing an unidentified window (empty title).")
    if refuse_self and ("cherry ai" in lowered or "vosi" in lowered):
        raise FocusGuardError("Refusing CHERRY AI / VOSI window as an action target.")

    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise FocusGuardError("Could not read foreground window bounds.")

    dpi = 96
    try:
        # Per-monitor DPI (Windows 8.1+)
        user32.GetDpiForWindow.argtypes = [wintypes.HWND]
        user32.GetDpiForWindow.restype = ctypes.c_uint
        dpi = int(user32.GetDpiForWindow(hwnd) or 96)
    except Exception:
        dpi = 96
    dpi = max(72, min(dpi, 480))
    scale = dpi / 96.0

    return ForegroundSnapshot(
        hwnd=hwnd,
        title=title,
        left=int(rect.left),
        top=int(rect.top),
        right=int(rect.right),
        bottom=int(rect.bottom),
        dpi=dpi,
        scale=scale,
    )


def assert_same_foreground(expected: ForegroundSnapshot) -> ForegroundSnapshot:
    """Re-capture and require the same HWND still in the foreground."""
    current = capture_foreground(refuse_self=True)
    if current.hwnd != expected.hwnd:
        raise FocusGuardError(
            f'Foreground changed from "{expected.title}" to "{current.title}"; action aborted.'
        )
    return current


def try_restore_foreground(expected: ForegroundSnapshot) -> ForegroundSnapshot:
    """Best-effort SetForegroundWindow, then re-verify identity."""
    if not _is_windows():
        raise FocusGuardError("Focus restore is available only on Windows.")
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow(expected.hwnd)
    return assert_same_foreground(expected)


def logical_to_screen(x_logical: float, y_logical: float, snap: ForegroundSnapshot) -> tuple[int, int]:
    """Map window-relative logical pixels to absolute screen pixels using DPI scale."""
    x = int(round(snap.left + x_logical * snap.scale))
    y = int(round(snap.top + y_logical * snap.scale))
    return x, y
