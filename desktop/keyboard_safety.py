"""Hardened keyboard shortcut / plain-text dispatch for CHERRY AI desktop execution.

Safety sequence:
1. Validate shortcut allow-list or plain-text bounds.
2. Capture foreground window identity.
3. Native consent prompt with exact action + limitation text.
4. Restore focus and re-check foreground before SendInput.
5. Return a delivery-only receipt (never claims app outcome).
"""
from __future__ import annotations

import os
from typing import Any

from desktop.receipts import delivery_receipt

# Keep in sync with desktop.executor.ALLOWED_SHORTCUTS
ALLOWED_SHORTCUTS: dict[str, tuple[int, ...]] = {
    "CTRL+A": (0x11, 0x41),
    "CTRL+C": (0x11, 0x43),
    "CTRL+V": (0x11, 0x56),
    "CTRL+X": (0x11, 0x58),
    "CTRL+Z": (0x11, 0x5A),
    "CTRL+Y": (0x11, 0x59),
    "CTRL+S": (0x11, 0x53),
    "CTRL+F": (0x11, 0x46),
    "CTRL+L": (0x11, 0x4C),
    "CTRL+W": (0x11, 0x57),
    "CTRL+SHIFT+T": (0x11, 0x10, 0x54),
    "ESC": (0x1B,),
    "TAB": (0x09,),
    "BACKSPACE": (0x08,),
}


class KeyboardSafetyError(RuntimeError):
    """Raised when keyboard input is refused or cannot be delivered safely."""


def _is_windows() -> bool:
    return os.name == "nt"


def dispatch_approved_keyboard(kind: str, value: str) -> dict[str, Any]:
    """Dispatch bounded keyboard input only after a native Windows consent prompt."""
    if not _is_windows():
        raise KeyboardSafetyError("Approved keyboard input is available only on Windows.")

    if kind == "shortcut":
        if value not in ALLOWED_SHORTCUTS:
            raise KeyboardSafetyError("Shortcut is not on the fixed CHERRY AI allow-list.")
        keys = ALLOWED_SHORTCUTS[value]
        text_value: str | None = None
    elif kind == "text":
        if (
            not isinstance(value, str)
            or not 1 <= len(value) <= 500
            or len(value.encode("utf-16-le")) // 2 > 1000
        ):
            raise KeyboardSafetyError(
                "Text input must contain 1–500 characters and at most 1,000 UTF-16 units."
            )
        if any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in value):
            raise KeyboardSafetyError(
                "Text input cannot contain control characters, tabs, or line breaks."
            )
        keys = ()
        text_value = value
    else:
        raise KeyboardSafetyError("Unknown keyboard operation.")

    import ctypes
    from ctypes import wintypes

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_void_p),
        ]

    class INPUTUNION(ctypes.Union):
        pad_count = 4 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
        _fields_ = [("ki", KEYBDINPUT), ("padding", ctypes.c_void_p * pad_count)]

    class INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", INPUTUNION)]

    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    user32.MessageBoxW.restype = ctypes.c_int
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT

    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        raise KeyboardSafetyError("No foreground application is available.")

    title_buffer = ctypes.create_unicode_buffer(512)
    title_len = user32.GetWindowTextW(hwnd, title_buffer, len(title_buffer))
    title = title_buffer.value[: max(0, title_len)].strip()
    lowered = title.casefold()
    if not lowered or "cherry ai" in lowered or "vosi" in lowered:
        raise KeyboardSafetyError("Refusing keyboard input to CHERRY AI or an unidentified window.")

    if kind == "shortcut":
        prompt = (
            f'CHERRY AI requests shortcut {value} in "{title}". '
            "This may change or close content. "
            "This delivers keyboard events only; the application outcome is not verified. Continue?"
        )
        caption = "Approve CHERRY AI keyboard shortcut"
    else:
        assert text_value is not None
        preview = text_value if len(text_value) <= 300 else text_value[:297] + "..."
        prompt = (
            f'CHERRY AI requests typing this plain text into "{title}":\n\n{preview}\n\n'
            "This delivers keystrokes only; the application outcome is not verified. Continue?"
        )
        caption = "Approve CHERRY AI text input"

    flags = 0x00000004 | 0x00000030 | 0x00040000
    if user32.MessageBoxW(hwnd, prompt, caption, flags) != 6:
        raise KeyboardSafetyError("Local Windows user declined keyboard input.")

    if not user32.SetForegroundWindow(hwnd) or user32.GetForegroundWindow() != hwnd:
        raise KeyboardSafetyError("Could not safely restore the approved target window.")

    events: list[Any] = []

    def add(vk: int = 0, scan: int = 0, flags: int = 0) -> None:
        events.append(INPUT(type=1, u=INPUTUNION(ki=KEYBDINPUT(vk, scan, flags, 0, None))))

    if kind == "shortcut":
        modifiers, key = keys[:-1], keys[-1]
        for vk in modifiers:
            add(vk=vk)
        add(vk=key)
        add(vk=key, flags=0x0002)
        for vk in reversed(modifiers):
            add(vk=vk, flags=0x0002)
        encoded = b""
    else:
        assert text_value is not None
        encoded = text_value.encode("utf-16-le")
        for index in range(0, len(encoded), 2):
            unit = int.from_bytes(encoded[index : index + 2], "little")
            add(scan=unit, flags=0x0004)
            add(scan=unit, flags=0x0004 | 0x0002)

    if user32.GetForegroundWindow() != hwnd:
        raise KeyboardSafetyError("Foreground app changed after approval; no keyboard input was sent.")

    array_type = INPUT * len(events)
    sent = int(user32.SendInput(len(events), array_type(*events), ctypes.sizeof(INPUT)))
    if sent != len(events):
        cleanup: list[Any] = []
        if kind == "shortcut":
            for vk in reversed(list(keys[:-1]) + [keys[-1]]):
                cleanup.append(INPUT(type=1, u=INPUTUNION(ki=KEYBDINPUT(vk, 0, 0x0002, 0, None))))
        else:
            for index in range(0, len(encoded), 2):
                unit = int.from_bytes(encoded[index : index + 2], "little")
                cleanup.append(
                    INPUT(type=1, u=INPUTUNION(ki=KEYBDINPUT(0, unit, 0x0004 | 0x0002, 0, None)))
                )
        if cleanup:
            cleanup_type = INPUT * len(cleanup)
            user32.SendInput(len(cleanup), cleanup_type(*cleanup), ctypes.sizeof(INPUT))
        raise KeyboardSafetyError(
            f"Windows accepted only {sent} of {len(events)} keyboard events; "
            "input may be incomplete and key-release cleanup was attempted."
        )

    return delivery_receipt(
        method="SendInput_after_native_local_approval_and_recheck",
        detail=(
            "Windows accepted the keyboard input events after local approval and "
            "foreground re-check. The resulting application state is not verified."
        ),
        target_window=title[:200],
        target={"kind": kind, "value": value if kind == "shortcut" else f"<{len(value)} chars>"},
        accepted_events=sent,
    )
