"""Phase D: expanded allow-lists for safe local desktop actions.

Single source of truth for keyboard shortcuts and app aliases the Windows
executor may advertise. Keep this list conservative:

- No window-close / quit chords that discard work without review (except CTRL+W
  which remains high-risk via action_risk).
- No OS lock, shutdown, or credential UI chords.
- No arbitrary process names; only fixed aliases.

Inspired by Opensky’s fixed open/press lists (MIT); this module is original
CHERRY AI code.
"""
from __future__ import annotations

VK = {
    "CTRL": 0x11,
    "SHIFT": 0x10,
    "ALT": 0x12,
    "A": 0x41,
    "C": 0x43,
    "V": 0x56,
    "X": 0x58,
    "Z": 0x5A,
    "Y": 0x59,
    "S": 0x53,
    "F": 0x46,
    "L": 0x4C,
    "W": 0x57,
    "T": 0x54,
    "N": 0x4E,
    "P": 0x50,
    "R": 0x52,
    "O": 0x4F,
    "ENTER": 0x0D,
    "ESC": 0x1B,
    "TAB": 0x09,
    "BACKSPACE": 0x08,
    "DELETE": 0x2E,
    "LEFT": 0x25,
    "UP": 0x26,
    "RIGHT": 0x27,
    "DOWN": 0x28,
    "HOME": 0x24,
    "END": 0x23,
    "PRIOR": 0x21,
    "NEXT": 0x22,
    "F5": 0x74,
    "OEM_PLUS": 0xBB,
    "OEM_MINUS": 0xBD,
}

ALLOWED_SHORTCUTS: dict[str, tuple[int, ...]] = {
    "CTRL+A": (VK["CTRL"], VK["A"]),
    "CTRL+C": (VK["CTRL"], VK["C"]),
    "CTRL+V": (VK["CTRL"], VK["V"]),
    "CTRL+X": (VK["CTRL"], VK["X"]),
    "CTRL+Z": (VK["CTRL"], VK["Z"]),
    "CTRL+Y": (VK["CTRL"], VK["Y"]),
    "CTRL+S": (VK["CTRL"], VK["S"]),
    "CTRL+F": (VK["CTRL"], VK["F"]),
    "CTRL+O": (VK["CTRL"], VK["O"]),
    "CTRL+P": (VK["CTRL"], VK["P"]),
    "CTRL+R": (VK["CTRL"], VK["R"]),
    "CTRL+L": (VK["CTRL"], VK["L"]),
    "CTRL+T": (VK["CTRL"], VK["T"]),
    "CTRL+N": (VK["CTRL"], VK["N"]),
    "CTRL+W": (VK["CTRL"], VK["W"]),
    "CTRL+SHIFT+T": (VK["CTRL"], VK["SHIFT"], VK["T"]),
    "CTRL+TAB": (VK["CTRL"], VK["TAB"]),
    "CTRL+SHIFT+TAB": (VK["CTRL"], VK["SHIFT"], VK["TAB"]),
    "CTRL+PLUS": (VK["CTRL"], VK["OEM_PLUS"]),
    "CTRL+MINUS": (VK["CTRL"], VK["OEM_MINUS"]),
    "CTRL+ENTER": (VK["CTRL"], VK["ENTER"]),
    "ENTER": (VK["ENTER"],),
    "ESC": (VK["ESC"],),
    "TAB": (VK["TAB"],),
    "SHIFT+TAB": (VK["SHIFT"], VK["TAB"]),
    "BACKSPACE": (VK["BACKSPACE"],),
    "DELETE": (VK["DELETE"],),
    "LEFT": (VK["LEFT"],),
    "RIGHT": (VK["RIGHT"],),
    "UP": (VK["UP"],),
    "DOWN": (VK["DOWN"],),
    "HOME": (VK["HOME"],),
    "END": (VK["END"],),
    "PAGEUP": (VK["PRIOR"],),
    "PAGEDOWN": (VK["NEXT"],),
    "F5": (VK["F5"],),
}

SAFE_APP_ALIASES: frozenset[str] = frozenset(
    {
        "chrome",
        "google chrome",
        "edge",
        "microsoft edge",
        "vscode",
        "visual studio code",
        "notepad",
        "calculator",
        "file explorer",
        "explorer",
        "task manager",
        "paint",
        "mspaint",
        "wordpad",
        "sticky notes",
        "snipping tool",
        "photos",
        "settings",
    }
)

EXTRA_APP_ALIASES: dict[str, tuple[str, str | None]] = {
    "paint": ("mspaint", "mspaint.exe"),
    "mspaint": ("mspaint", "mspaint.exe"),
    "wordpad": ("write", "wordpad.exe"),
    "sticky notes": ("shell:AppsFolder\\Microsoft.MicrosoftStickyNotes_8wekyb3d8bbwe!App", None),
    "snipping tool": ("snippingtool", "SnippingTool.exe"),
    "photos": ("ms-photos:", None),
}


def normalize_shortcut(name: str) -> str | None:
    if not isinstance(name, str) or not name.strip():
        return None
    key = name.strip().upper().replace(" ", "")
    aliases = {
        "RETURN": "ENTER",
        "ESCAPE": "ESC",
        "PGUP": "PAGEUP",
        "PGDN": "PAGEDOWN",
        "PAGE_UP": "PAGEUP",
        "PAGE_DOWN": "PAGEDOWN",
        "ARROWLEFT": "LEFT",
        "ARROWRIGHT": "RIGHT",
        "ARROWUP": "UP",
        "ARROWDOWN": "DOWN",
        "CTRL+=": "CTRL+PLUS",
        "CTRL++": "CTRL+PLUS",
        "CTRL+-": "CTRL+MINUS",
    }
    if key in aliases:
        mapped = aliases[key]
        return mapped if mapped in ALLOWED_SHORTCUTS else None
    if key in ALLOWED_SHORTCUTS:
        return key
    return None


def is_allowed_shortcut(name: str) -> bool:
    return normalize_shortcut(name) is not None


def is_safe_app_alias(name: str) -> bool:
    if not isinstance(name, str) or not name.strip():
        return False
    return name.strip().casefold() in SAFE_APP_ALIASES
