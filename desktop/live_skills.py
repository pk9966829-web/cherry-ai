"""Allow-listed live-loop desktop skills.

These helpers validate arguments and, on Windows, perform the OS action.
They never accept shell text. Off Windows they fail closed so CI uses the
fake executor instead.
"""
from __future__ import annotations

import os
import re
from typing import Any


WINDOW_TITLE = re.compile(r"^[\w .,'()\[\]-]{1,120}$")
FIND_QUERY = re.compile(r"^[\w .,'?+-]{1,80}$")
DIALOG_CHOICES = {
    "cancel": ("Cancel", "Button"),
    "ok": ("OK", "Button"),
    "yes": ("Yes", "Button"),
    "no": ("No", "Button"),
    "save": ("Save", "Button"),
    "dont_save": ("Don't Save", "Button"),
}
FILE_ROOTS = {"desktop", "documents", "downloads"}


class SkillError(ValueError):
    """Raised when a live skill argument is not allowed."""


def _text(value: Any, *, limit: int, pattern: re.Pattern[str] | None = None) -> str:
    if not isinstance(value, str):
        raise SkillError("A text argument is required.")
    cleaned = " ".join(value.split())
    if not cleaned or len(cleaned) > limit:
        raise SkillError("The text argument is empty or too long.")
    if any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in cleaned):
        raise SkillError("The text argument contains control characters.")
    if pattern and pattern.fullmatch(cleaned) is None:
        raise SkillError("The text argument contains unsupported characters.")
    return cleaned


def validate_skill(capability: str, arguments: dict[str, Any]) -> dict[str, Any]:
    args = dict(arguments or {})
    if capability == "device.window.list":
        if args:
            raise SkillError("Window list takes no arguments.")
        return {}
    if capability == "device.window.focus":
        if set(args) != {"title"}:
            raise SkillError("Window focus requires only a title.")
        return {"title": _text(args.get("title"), limit=120, pattern=WINDOW_TITLE)}
    if capability == "device.clipboard.read":
        if args:
            raise SkillError("Clipboard read takes no arguments.")
        return {}
    if capability == "device.clipboard.write":
        if set(args) != {"text"}:
            raise SkillError("Clipboard write requires only text.")
        return {"text": _text(args.get("text"), limit=500)}
    if capability == "device.dialog.respond":
        if set(args) != {"choice"}:
            raise SkillError("Dialog response requires only a choice.")
        choice = str(args.get("choice") or "").strip().lower()
        if choice not in DIALOG_CHOICES:
            raise SkillError("Dialog choice must be cancel, ok, yes, no, save, or dont_save.")
        return {"choice": choice}
    if capability == "device.dialog.file":
        if set(args) != {"action", "root", "relative_path"}:
            raise SkillError("File dialog requires action, root, and relative_path.")
        action = str(args.get("action") or "").strip().lower()
        root = str(args.get("root") or "").strip().lower()
        relative = str(args.get("relative_path") or "").strip()
        if action not in {"open", "save"} or root not in FILE_ROOTS:
            raise SkillError("File dialog action or folder is not allowed.")
        if not relative or ".." in relative or relative.startswith(("\\", "/")) or ":" in relative:
            raise SkillError("File dialog path must stay inside the chosen folder.")
        if len(relative) > 180:
            raise SkillError("File dialog path is too long.")
        return {"action": action, "root": root, "relative_path": relative}
    if capability == "device.browser.find":
        if set(args) != {"query"}:
            raise SkillError("Find on page requires only a query.")
        return {"query": _text(args.get("query"), limit=80, pattern=FIND_QUERY)}
    raise SkillError(f"Unsupported live skill: {capability}")


def dispatch_skill(capability: str, arguments: dict[str, Any], executor: Any | None = None) -> dict[str, Any]:
    spec = validate_skill(capability, arguments)
    if os.name != "nt":
        raise SkillError("This live skill runs only on Windows.")
    if capability == "device.window.list":
        return {"success": True, "windows": _list_windows(), "verified": True}
    if capability == "device.window.focus":
        return _focus_window(spec["title"])
    if capability == "device.clipboard.read":
        text = _clipboard_read()
        return {"success": True, "chars": len(text), "verified": True, "clipboard_redacted": True}
    if capability == "device.clipboard.write":
        _clipboard_write(spec["text"])
        return {"success": True, "verified": True}
    if capability == "device.dialog.respond":
        from desktop.ui_automation import click_foreground_element_by_name

        label, control = DIALOG_CHOICES[spec["choice"]]
        result = click_foreground_element_by_name(label, control)
        result = dict(result) if isinstance(result, dict) else {"success": False}
        result.setdefault("success", bool(result.get("verified")))
        return result
    if capability == "device.dialog.file":
        return _file_dialog(spec, executor)
    if capability == "device.browser.find":
        return _browser_find(spec["query"], executor)
    raise SkillError(f"Unsupported live skill: {capability}")


def _list_windows() -> list[dict[str, str]]:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found: list[dict[str, str]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _callback(hwnd, _lparam):  # type: ignore[no-untyped-def]
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        title = buffer.value.strip()
        if title:
            found.append({"title": title[:160]})
        return len(found) < 40

    user32.EnumWindows(_callback, 0)
    return found


def _focus_window(title: str) -> dict[str, Any]:
    matches = [item for item in _list_windows() if title.casefold() in item["title"].casefold()]
    if len(matches) != 1:
        return {"success": False, "verified": False, "error": "Window title did not match exactly one visible window."}
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    target = {"hwnd": None}

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _callback(hwnd, _lparam):  # type: ignore[no-untyped-def]
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        if buffer.value.strip() == matches[0]["title"]:
            target["hwnd"] = hwnd
            return False
        return True

    user32.EnumWindows(_callback, 0)
    hwnd = target["hwnd"]
    if not hwnd:
        return {"success": False, "verified": False, "error": "Matched window disappeared before focus."}
    user32.ShowWindow(hwnd, 9)
    focused = bool(user32.SetForegroundWindow(hwnd))
    return {"success": focused, "verified": focused, "title": matches[0]["title"]}


def _clipboard_read() -> str:
    import ctypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    if not user32.OpenClipboard(None):
        raise SkillError("Clipboard could not be opened.")
    try:
        handle = user32.GetClipboardData(13)
        if not handle:
            return ""
        pointer = kernel32.GlobalLock(handle)
        try:
            text = ctypes.wstring_at(pointer) if pointer else ""
        finally:
            if pointer:
                kernel32.GlobalUnlock(handle)
        return text[:500]
    finally:
        user32.CloseClipboard()


def _clipboard_write(text: str) -> None:
    import ctypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    if not user32.OpenClipboard(None):
        raise SkillError("Clipboard could not be opened.")
    try:
        user32.EmptyClipboard()
        data = text.encode("utf-16-le") + b"\x00\x00"
        handle = kernel32.GlobalAlloc(0x0002, len(data))
        pointer = kernel32.GlobalLock(handle)
        ctypes.memmove(pointer, data, len(data))
        kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(13, handle):
            raise SkillError("Clipboard write failed.")
    finally:
        user32.CloseClipboard()


def _keyboard(executor: Any, kind: str, value: str) -> dict[str, Any]:
    if executor is None or not hasattr(executor, "_dispatch_approved_keyboard"):
        raise SkillError("Keyboard dispatch needs the paired desktop executor.")
    result = executor._dispatch_approved_keyboard(kind, value)
    return dict(result) if isinstance(result, dict) else {"success": False}


def _file_dialog(spec: dict[str, Any], executor: Any) -> dict[str, Any]:
    # The owner still confirms the native dialog. This only types a bounded
    # path into the focused filename field after that dialog is open.
    path = f"{spec['root']}\\{spec['relative_path']}"
    typed = _keyboard(executor, "text", path)
    return {
        "success": bool(typed.get("success")),
        "verified": False,
        "action": spec["action"],
        "detail": "Typed the bounded path into the focused file dialog. Confirm the dialog on the PC.",
    }


def _browser_find(query: str, executor: Any) -> dict[str, Any]:
    shortcut = _keyboard(executor, "shortcut", "CTRL+F")
    typed = _keyboard(executor, "text", query)
    ok = bool(shortcut.get("success") and typed.get("success"))
    return {"success": ok, "verified": False, "query": query}
