"""Windows UI Automation element discovery and precise, consent-gated clicking."""
from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any

SAFE_CLICK_TYPES = {"Button", "Hyperlink", "MenuItem", "TabItem", "CheckBox", "RadioButton"}
BLOCKED_TYPES = {"Edit", "Document", "Password", "Text", "Pane", "Window", "Custom"}
MAX_ELEMENTS = 60
MAX_UNIQUE_SCAN_ELEMENTS = 5000
MAX_UIA_SCAN_NODES = 10000
BLOCKED_LABEL_PATTERN = re.compile(
    r"\b(delete|remove|purchase|buy|pay|payment|checkout|place\s+order|submit|send|transfer|publish|post|confirm|"
    r"share|invite|grant|revoke|sign\s*out|log\s*out|shutdown|restart|format|"
    r"reset|install|uninstall|close\s+account|cancel\s+subscription)\b",
    re.IGNORECASE,
)

def is_safe_click_label(name: str) -> bool:
    """Conservatively exclude labels that commonly trigger consequential actions."""
    return bool(name and not BLOCKED_LABEL_PATTERN.search(name))


class UIAutomationError(RuntimeError):
    pass


def element_identity(window_handle: int, control_type: str, name: str, automation_id: str,
                     runtime_id: Any, bounds: dict[str, int]) -> str:
    """Create a short, opaque ID tied to this exact live window/control snapshot."""
    material = {
        "hwnd": int(window_handle),
        "type": str(control_type)[:40],
        "name": str(name)[:160],
        "automation_id": str(automation_id)[:120],
        "runtime_id": list(runtime_id) if isinstance(runtime_id, (tuple, list)) else str(runtime_id or ""),
        "bounds": {key: int(bounds[key]) for key in ("left", "top", "right", "bottom")},
    }
    encoded = json.dumps(material, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()[:20]


def _control_snapshot(wrapper: Any, hwnd: int) -> dict[str, Any] | None:
    info = wrapper.element_info
    try:
        if not info.is_visible() or not info.is_enabled():
            return None
        control_type = str(info.control_type or "")
        name = str(info.name or "").strip()
        try:
            password_flag = bool(getattr(info, "is_password", False))
        except Exception:
            password_flag = False
        from desktop.secret_policy import is_password_control
        if is_password_control(control_type, name, password_flag):
            return None
        if control_type in BLOCKED_TYPES or control_type not in SAFE_CLICK_TYPES:
            return None
        if (not name or len(name) > 160
                or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in name)
                or not is_safe_click_label(name)):
            return None
        rectangle = wrapper.rectangle()
        bounds = {
            "left": int(rectangle.left), "top": int(rectangle.top),
            "right": int(rectangle.right), "bottom": int(rectangle.bottom),
        }
        if bounds["right"] <= bounds["left"] or bounds["bottom"] <= bounds["top"]:
            return None
        automation_id = str(info.automation_id or "")[:120]
        runtime_id = getattr(info, "runtime_id", None)
        identity = element_identity(hwnd, control_type, name, automation_id, runtime_id, bounds)
        return {
            "element_id": identity,
            "name": name,
            "control_type": control_type,
            "automation_id": automation_id,
            "bounds": bounds,
            "coordinate_space": "absolute_screen_pixels",
            "enabled": True,
            "visible": True,
        }
    except Exception:
        # A control that cannot be read consistently is not a safe target.
        return None


def _foreground_window() -> tuple[int, str]:
    if os.name != "nt":
        raise UIAutomationError("Windows UI Automation is available only on Windows.")
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    hwnd = int(user32.GetForegroundWindow() or 0)
    if not hwnd:
        raise UIAutomationError("No foreground window is available.")
    if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
        raise UIAutomationError("The foreground window is hidden or minimized; restore it before inspection.")
    buffer = ctypes.create_unicode_buffer(512)
    length = user32.GetWindowTextW(hwnd, buffer, len(buffer))
    title = buffer.value[:max(0, length)].strip()
    if not title or "cherry ai" in title.casefold() or "vosi" in title.casefold():
        raise UIAutomationError("Refusing to inspect CHERRY AI or an unidentified window.")
    return hwnd, title


def _window_controls(hwnd: int, max_elements: int = MAX_ELEMENTS) -> list[tuple[Any, dict[str, Any]]]:
    try:
        import ctypes
        from ctypes import wintypes
        from pywinauto import Desktop
        rect = wintypes.RECT()
        user32 = ctypes.windll.user32
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetWindowRect.restype = wintypes.BOOL
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            raise UIAutomationError("Foreground window bounds could not be read.")
        window_bounds = (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
        window = Desktop(backend="uia").window(handle=hwnd)
        descendants = window.descendants()
    except UIAutomationError:
        raise
    except Exception as exc:
        raise UIAutomationError(f"Windows UI Automation could not inspect this app: {type(exc).__name__}.") from exc
    found: list[tuple[Any, dict[str, Any]]] = []
    scanned = 0
    for wrapper in descendants:
        scanned += 1
        if scanned > MAX_UIA_SCAN_NODES:
            raise UIAutomationError("The UI tree exceeds the safe scan-node limit; refusing to infer a target.")
        snapshot = _control_snapshot(wrapper, hwnd)
        if not snapshot:
            continue
        bounds = snapshot["bounds"]
        # Reject controls outside the active window; stale popups/overlays must be re-inspected.
        if not (
            window_bounds[0] <= bounds["left"] < bounds["right"] <= window_bounds[2]
            and window_bounds[1] <= bounds["top"] < bounds["bottom"] <= window_bounds[3]
        ):
            continue
        found.append((wrapper, snapshot))
        if len(found) >= max_elements:
            if max_elements > MAX_ELEMENTS:
                raise UIAutomationError("The UI tree exceeds the safe uniqueness-scan limit; refusing to guess a target.")
            break
    return found


def inspect_foreground_elements(app_metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    """List actionable, enabled UIA controls in the approved foreground window."""
    import ctypes
    from ctypes import wintypes

    hwnd, title = _foreground_window()
    user32 = ctypes.windll.user32
    user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    user32.MessageBoxW.restype = ctypes.c_int
    metadata_disclosure = ""
    if isinstance(app_metadata, dict) and app_metadata.get("application_name"):
        if str(app_metadata.get("window_title") or "") != title:
            raise UIAutomationError("Foreground application changed before UI inspection consent; inspection cancelled.")
        metadata_disclosure = (
            f' The app executable name "{str(app_metadata["application_name"])[:128]}" and window bounds '
            "are also included in the returned task context."
        )
    prompt = (
        f'CHERRY AI requests to inspect accessible button/menu/tab controls in "{title}". '
        "Text-entry fields, document contents, and screenshots are excluded. Up to 60 "
        "control labels and positions will be sent to your task service and retained "
        "in task evidence for up to one hour."
        + metadata_disclosure
        + " Continue?"
    )
    flags = 0x00000004 | 0x00000030 | 0x00040000
    if user32.MessageBoxW(hwnd, prompt, "Approve CHERRY AI UI element inspection", flags) != 6:
        raise UIAutomationError("Local Windows user declined UI element inspection.")
    if int(user32.GetForegroundWindow() or 0) != hwnd:
        raise UIAutomationError("Foreground window changed after approval; inspection cancelled.")
    controls = _window_controls(hwnd)
    if int(user32.GetForegroundWindow() or 0) != hwnd:
        raise UIAutomationError("Foreground window changed during inspection; results discarded.")
    return {
        "success": True,
        "observation": {
            "window_title": title[:200],
            "element_count": len(controls),
            "truncated": len(controls) >= MAX_ELEMENTS,
            "elements": [item[1] for item in controls],
            "method": "windows_uia_enabled_actionable_controls",
            "limitations": "Only accessible, enabled buttons, hyperlinks, menu items, tabs, checkboxes and radio buttons are listed. Canvas and inaccessible controls may be absent. Element IDs expire when the UI or window changes.",
        },
    }


def select_unique_named_control(
    controls: list[tuple[Any, dict[str, Any]]],
    target_name: str,
    control_type: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Resolve one exact, safe accessible label; never use fuzzy or positional matching."""
    if not isinstance(target_name, str) or not 1 <= len(target_name.strip()) <= 160:
        raise UIAutomationError("A visible control label between 1 and 160 characters is required.")
    if any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in target_name):
        raise UIAutomationError("Control labels cannot contain control characters.")
    if not is_safe_click_label(target_name):
        raise UIAutomationError("That control label is blocked as a consequential action.")
    if control_type is not None and control_type not in SAFE_CLICK_TYPES:
        raise UIAutomationError("The requested control type is not supported for clicking.")
    normalized = re.sub(r"\s+", " ", target_name.strip()).casefold()
    matches = [
        (wrapper, item) for wrapper, item in controls
        if is_safe_click_label(str(item.get("name") or ""))
        and re.sub(r"\s+", " ", str(item.get("name") or "").strip()).casefold() == normalized
        and (control_type is None or item.get("control_type") == control_type)
    ]
    if len(matches) != 1:
        raise UIAutomationError(
            "The requested label did not resolve to exactly one safe visible control. "
            "Inspect the screen or provide a more specific control type."
        )
    return matches[0]


def click_foreground_element_by_name(
    target_name: str,
    control_type: str | None = None,
) -> dict[str, Any]:
    """Resolve an exact accessible label, request local consent, re-resolve, then click."""
    import ctypes
    from ctypes import wintypes

    hwnd, title = _foreground_window()
    _, target = select_unique_named_control(_window_controls(hwnd, MAX_UNIQUE_SCAN_ELEMENTS), target_name, control_type)
    user32 = ctypes.windll.user32
    user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    user32.MessageBoxW.restype = ctypes.c_int
    bounds = target["bounds"]
    display_name = json.dumps(target["name"], ensure_ascii=True)
    prompt = (
        f'CHERRY AI requests to click the exact {target["control_type"]} named {display_name} '
        f'in "{title}" at [{bounds["left"]}, {bounds["top"]}, {bounds["right"]}, {bounds["bottom"]}]. '
        "Only an exact, unique accessible-label match is allowed. The target will be re-identified before clicking. Continue?"
    )
    flags = 0x00000004 | 0x00000030 | 0x00040000
    if user32.MessageBoxW(hwnd, prompt, "Approve CHERRY AI named UI control click", flags) != 6:
        raise UIAutomationError("Local Windows user declined the named UI control click.")
    if int(user32.GetForegroundWindow() or 0) != hwnd:
        raise UIAutomationError("Foreground window changed after approval; click cancelled.")
    wrapper, fresh = select_unique_named_control(_window_controls(hwnd, MAX_UNIQUE_SCAN_ELEMENTS), target_name, control_type)
    if fresh != target or int(user32.GetForegroundWindow() or 0) != hwnd:
        raise UIAutomationError("The selected UI control changed after approval; click cancelled.")
    try:
        wrapper.click_input()
    except Exception as exc:
        raise UIAutomationError(f"Windows could not deliver the named UI click: {type(exc).__name__}.") from exc
    from desktop.cursor_events import bounds_center, cursor_event
    center = bounds_center(fresh["bounds"]) if isinstance(fresh.get("bounds"), dict) else None
    result = {
        "success": True,
        "clicked_element": target,
        "method": "windows_uia_exact_unique_label_click",
        "application_outcome_verified": False,
        "detail": "Windows delivered a click to the exact, unique, freshly re-identified accessible control. The application's resulting state is not verified.",
    }
    if center is not None:
        result["cursor"] = cursor_event("click", center[0], center[1], status="completed", detail=result["detail"], bounds=fresh["bounds"])
    return result


def click_foreground_element(element_id: str) -> dict[str, Any]:
    """Resolve an element ID against the live UI tree, prompt, re-resolve, then click."""
    import ctypes
    from ctypes import wintypes

    if not isinstance(element_id, str) or len(element_id) != 20 or any(c not in "0123456789abcdef" for c in element_id):
        raise UIAutomationError("A valid 20-character element ID from a fresh screen inspection is required.")
    hwnd, title = _foreground_window()
    matches = [(wrapper, item) for wrapper, item in _window_controls(hwnd) if item["element_id"] == element_id]
    if len(matches) != 1:
        raise UIAutomationError("That UI element is no longer present or is ambiguous. Inspect the screen again.")
    _, target = matches[0]

    user32 = ctypes.windll.user32
    user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    user32.MessageBoxW.restype = ctypes.c_int
    bounds = target["bounds"]
    prompt = (
        f'CHERRY AI requests to click the {target["control_type"]} named "{target["name"]}" '
        f'in "{title}" at [{bounds["left"]}, {bounds["top"]}, {bounds["right"]}, {bounds["bottom"]}]. '
        "The target will be re-identified immediately before clicking. Continue?"
    )
    flags = 0x00000004 | 0x00000030 | 0x00040000
    if user32.MessageBoxW(hwnd, prompt, "Approve CHERRY AI precise UI click", flags) != 6:
        raise UIAutomationError("Local Windows user declined the UI click.")
    if int(user32.GetForegroundWindow() or 0) != hwnd:
        raise UIAutomationError("Foreground window changed after approval; click cancelled.")

    current = [(wrapper, item) for wrapper, item in _window_controls(hwnd) if item["element_id"] == element_id]
    if len(current) != 1:
        raise UIAutomationError("The selected UI element changed after approval. Inspect the screen again.")
    wrapper, fresh = current[0]
    if fresh != target or int(user32.GetForegroundWindow() or 0) != hwnd:
        raise UIAutomationError("The selected UI element or foreground window changed; click cancelled.")
    try:
        wrapper.click_input()
    except Exception as exc:
        raise UIAutomationError(f"Windows could not deliver the click to the selected UI element: {type(exc).__name__}.") from exc
    from desktop.cursor_events import bounds_center, cursor_event
    center = bounds_center(fresh["bounds"]) if isinstance(fresh.get("bounds"), dict) else None
    result = {
        "success": True,
        "clicked_element": target,
        "method": "windows_uia_reidentified_element_click",
        "application_outcome_verified": False,
        "detail": "Windows UI Automation delivered a click to the freshly re-identified control. The application's resulting state is not yet verified.",
    }
    if center is not None:
        result["cursor"] = cursor_event("click", center[0], center[1], status="completed", detail=result["detail"], bounds=fresh["bounds"])
    return result
