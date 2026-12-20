"""Hardened mouse click/scroll dispatch for CHERRY AI desktop execution.

Safety sequence:
1. Validate coordinates and action type.
2. Capture foreground window identity and bounds.
3. Require the target point inside that window.
4. Native consent prompt with exact action + limitation text.
5. Re-check foreground and bounds after approval.
6. Move cursor, re-check again, then SendInput.
7. Return a delivery-only receipt (never claims app outcome).
"""
from __future__ import annotations

import os
from typing import Any

from desktop.receipts import delivery_receipt


class MouseSafetyError(RuntimeError):
    """Raised when mouse input is refused or cannot be delivered safely."""


def _is_windows() -> bool:
    return os.name == "nt"


def dispatch_approved_mouse(kind: str, x: int, y: int, value: int | str) -> dict[str, Any]:
    """Dispatch one bounded mouse action after target-bound Windows consent."""
    if not _is_windows():
        raise MouseSafetyError("Approved mouse input is available only on Windows.")
    if not (0 <= x <= 32767 and 0 <= y <= 32767):
        raise MouseSafetyError("Mouse coordinates are outside supported bounds.")
    if kind == "click" and value not in {"left", "right"}:
        raise MouseSafetyError("Only left and right clicks are supported.")
    if kind == "scroll" and (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value == 0
        or abs(value) > 1200
        or value % 120
    ):
        raise MouseSafetyError("Scroll must be a bounded multiple of 120.")

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    user32.SetCursorPos.restype = wintypes.BOOL
    user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    user32.MessageBoxW.restype = ctypes.c_int

    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        raise MouseSafetyError("No foreground application is available.")

    title_buffer = ctypes.create_unicode_buffer(512)
    length = user32.GetWindowTextW(hwnd, title_buffer, len(title_buffer))
    title = title_buffer.value[: max(0, length)].strip()
    lowered = title.casefold()
    if not title or "cherry ai" in lowered or "vosi" in lowered:
        raise MouseSafetyError("Refusing mouse input to CHERRY AI or an unidentified window.")

    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise MouseSafetyError("Foreground window bounds could not be read.")
    if not (rect.left <= x < rect.right and rect.top <= y < rect.bottom):
        raise MouseSafetyError("Mouse target must be inside the current foreground window.")

    if kind == "click":
        action = f"{value} click at screen coordinates ({x}, {y})"
        caption = "Approve CHERRY AI mouse click"
        limitation = (
            "This delivers a mouse click only. CHERRY AI does not verify what the "
            "application does after the click."
        )
    else:
        action = f"scroll {value} at screen coordinates ({x}, {y})"
        caption = "Approve CHERRY AI mouse scroll"
        limitation = (
            "This delivers a scroll event only. CHERRY AI does not verify the "
            "resulting scroll position or content."
        )

    prompt = (
        f'CHERRY AI requests {action} inside the window:\n"{title}"\n\n'
        f"{limitation}\n\nReview the target carefully and continue only if it is correct."
    )
    flags = 0x00000004 | 0x00000030 | 0x00040000  # Yes/No + Warning + Topmost
    if user32.MessageBoxW(hwnd, prompt, caption, flags) != 6:
        raise MouseSafetyError("Local Windows user declined mouse input.")

    if user32.GetForegroundWindow() != hwnd:
        raise MouseSafetyError("Foreground app changed after approval; no mouse input was sent.")
    approved_rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(approved_rect)) or not (
        approved_rect.left <= x < approved_rect.right
        and approved_rect.top <= y < approved_rect.bottom
    ):
        raise MouseSafetyError("Target bounds changed after approval; mouse input cancelled.")

    if not user32.SetCursorPos(int(x), int(y)):
        raise MouseSafetyError("Windows refused to move the cursor to the approved coordinates.")

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_void_p),
        ]

    class INPUTUNION(ctypes.Union):
        pad_count = 4 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
        _fields_ = [("mi", MOUSEINPUT), ("padding", ctypes.c_void_p * pad_count)]

    class INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", INPUTUNION)]

    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT

    if kind == "click":
        down, up = (0x0002, 0x0004) if value == "left" else (0x0008, 0x0010)
        events = [
            INPUT(type=0, u=INPUTUNION(mi=MOUSEINPUT(0, 0, 0, down, 0, None))),
            INPUT(type=0, u=INPUTUNION(mi=MOUSEINPUT(0, 0, 0, up, 0, None))),
        ]
    else:
        events = [
            INPUT(
                type=0,
                u=INPUTUNION(
                    mi=MOUSEINPUT(0, 0, int(value) & 0xFFFFFFFF, 0x0800, 0, None)
                ),
            )
        ]

    final_rect = wintypes.RECT()
    if (
        user32.GetForegroundWindow() != hwnd
        or not user32.GetWindowRect(hwnd, ctypes.byref(final_rect))
        or not (
            final_rect.left <= x < final_rect.right
            and final_rect.top <= y < final_rect.bottom
        )
    ):
        raise MouseSafetyError("Foreground focus or target bounds changed before mouse dispatch.")

    input_array = INPUT * len(events)
    sent = int(user32.SendInput(len(events), input_array(*events), ctypes.sizeof(INPUT)))
    if sent != len(events):
        if kind == "click" and sent >= 1:
            release = INPUT(type=0, u=INPUTUNION(mi=MOUSEINPUT(0, 0, 0, up, 0, None)))
            release_array = INPUT * 1
            user32.SendInput(1, release_array(release), ctypes.sizeof(INPUT))
        raise MouseSafetyError(
            f"Windows accepted only {sent} of {len(events)} mouse input events; "
            "button-release cleanup was attempted where applicable."
        )

    return delivery_receipt(
        method="SendInput_after_native_local_approval_and_recheck",
        detail=(
            "Windows accepted the mouse input events after local approval and "
            "foreground/bounds re-checks. The resulting application state is not verified."
        ),
        target_window=title[:200],
        target={
            "x": x,
            "y": y,
            "kind": kind,
            "value": value,
            "coordinate_space": "absolute_screen_pixels",
        },
        accepted_events=sent,
    )
