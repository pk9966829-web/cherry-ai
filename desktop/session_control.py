"""Desktop execution modes and the local stop control.

Dry-run posts nothing. Background may act inside a window but must not move
the pointer. Drive moves the pointer and only runs when it has been enabled.
Esc twice, or the user taking the pointer or keyboard during Drive, stops the
agent. This module never sends input itself.
"""
from __future__ import annotations

from typing import Any

MODES = frozenset({"dry_run", "background", "drive"})
POINTER_KINDS = frozenset({"mouse_click", "mouse_scroll"})
INPUT_CAPABILITIES = frozenset({
    "device.app.launch",
    "device.browser.open_url",
    "device.volume.set",
    "device.volume.action",
    "device.keyboard.shortcut",
    "device.keyboard.type_text",
    "device.mouse.click",
    "device.mouse.scroll",
    "device.files.create_text",
    "device.ui.click_element",
    "device.ui.click_named_element",
})
_KIND = {
    "device.keyboard.shortcut": "keyboard_shortcut",
    "device.keyboard.type_text": "keyboard_text",
    "device.mouse.click": "mouse_click",
    "device.mouse.scroll": "mouse_scroll",
    "device.ui.click_element": "ui_click_element",
    "device.ui.click_named_element": "ui_click_named_element",
    "device.app.launch": "launch",
    "device.browser.open_url": "browser",
    "device.volume.set": "volume",
    "device.volume.action": "volume",
    "device.files.create_text": "file_create",
}


class StopController:
    """Remember why the agent must stop, and which held keys to release."""

    def __init__(self, window_seconds: float = 1.0) -> None:
        if not isinstance(window_seconds, (int, float)) or isinstance(window_seconds, bool) or window_seconds <= 0:
            raise ValueError("window_seconds must be a positive number.")
        self.window_seconds = float(window_seconds)
        self._esc: list[float] = []
        self.stopped = False
        self.reason: str | None = None
        self._held: list[str] = []
        self.last_pointer: tuple[int, int] | None = None

    def hold(self, key: str) -> None:
        if isinstance(key, str) and key and key not in self._held:
            self._held.append(key)

    def note_escape(self, now: float) -> bool:
        if self.stopped:
            return True
        self._esc = [stamp for stamp in self._esc if now - stamp <= self.window_seconds]
        self._esc.append(now)
        if len(self._esc) >= 2:
            self.stopped = True
            self.reason = "escape_twice"
            self._esc.clear()
            return True
        return False

    def note_user_input(self, *, mode: str, kind: str) -> bool:
        if self.stopped:
            return True
        if mode == "background":
            return False
        if mode in {"drive", "dry_run"} and kind in {"pointer", "key"}:
            self.stopped = True
            self.reason = "user_takeover"
            return True
        return False

    def note_pointer_position(self, x: int, y: int, *, mode: str) -> bool:
        previous = self.last_pointer
        self.last_pointer = (x, y)
        if previous is None:
            return self.stopped
        if abs(x - previous[0]) + abs(y - previous[1]) < 8:
            return self.stopped
        return self.note_user_input(mode=mode, kind="pointer")

    def release_plan(self) -> list[str]:
        keys = list(self._held)
        self._held.clear()
        return keys


class SessionControl:
    def __init__(self, mode: str = "drive", drive_enabled: bool = True) -> None:
        self.drive_enabled = bool(drive_enabled)
        self.stop = StopController()
        self.set_mode(mode)

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError("Mode must be dry_run, background, or drive.")
        self.mode = mode

    def decide(self, kind: str) -> dict[str, Any]:
        if self.stop.stopped:
            return {"post": False, "reason": self.stop.reason or "stopped", "pointer": "stay"}
        if self.mode == "dry_run":
            return {"post": False, "reason": "dry_run", "pointer": "stay"}
        if self.mode == "drive":
            if not self.drive_enabled:
                return {"post": False, "reason": "drive_not_enabled", "pointer": "stay"}
            return {"post": True, "reason": "drive", "pointer": "move"}
        if kind in POINTER_KINDS:
            return {"post": False, "reason": "background_keeps_the_pointer", "pointer": "stay"}
        return {"post": True, "reason": "background", "pointer": "stay"}


def poll_stop_signals(
    control: SessionControl,
    *,
    escape_pressed: bool,
    pointer: tuple[int, int] | None,
    mouse_down: bool,
    key_down: bool,
    now: float,
) -> bool:
    """Feed one sample from the OS into the stop control. Does not read hardware."""
    if escape_pressed:
        control.stop.note_escape(now)
    if key_down:
        control.stop.note_user_input(mode=control.mode, kind="key")
    if mouse_down:
        control.stop.note_user_input(mode=control.mode, kind="pointer")
    if pointer is not None:
        control.stop.note_pointer_position(pointer[0], pointer[1], mode=control.mode)
    return control.stop.stopped


def _blocked(step: dict[str, Any], decision: dict[str, Any], marker: dict[str, Any]) -> dict[str, Any]:
    reason = str(decision.get("reason") or "blocked")
    message = {
        "dry_run": "Dry-run only shows the target. No input was posted.",
        "drive_not_enabled": "Drive mode is off, so the pointer was not moved.",
        "background_keeps_the_pointer": "Background mode does not move the pointer. No click or scroll was posted.",
        "escape_twice": "Stopped because Esc was pressed twice. No further input was posted.",
        "user_takeover": "Stopped because you used the mouse or keyboard. No further input was posted.",
        "stopped": "Stopped. No further input was posted.",
    }.get(reason, "This action was not posted.")
    return {
        "success": False,
        "verified": False,
        "posted": False,
        "mode": decision.get("reason"),
        "target": marker,
        "release_plan": [],
        "receipt": {
            "capability": step.get("capability"),
            "command": None,
            "verification": {"verified": False, "detail": message},
            "target": marker,
        },
        "error": message,
        "retryable": False,
    }


def install_session_control(executor_module: Any) -> bool:
    """Wrap DesktopExecutor.execute_step. The default mode remains Drive, enabled."""
    cls = getattr(executor_module, "DesktopExecutor", None)
    if cls is None or getattr(cls, "_cherry_session_control_installed", False):
        return False
    original = cls.__dict__.get("execute_step")
    if original is None:
        return False
    original_fn = getattr(original, "__func__", original)

    def _control(self: Any) -> SessionControl:
        control = getattr(self, "session_control", None)
        if not isinstance(control, SessionControl):
            control = SessionControl()
            self.session_control = control
        return control

    def execute_step(self: Any, step: dict[str, Any]) -> dict[str, Any]:
        control = _control(self)
        _poll_windows_stop(self, control)
        capability = str(step.get("capability") or "") if isinstance(step, dict) else ""
        if capability in INPUT_CAPABILITIES:
            decision = control.decide(_KIND.get(capability, capability))
            if not decision["post"]:
                from desktop.target_marker import target_marker
                blocked = _blocked(step if isinstance(step, dict) else {}, decision, target_marker(step))
                blocked["release_plan"] = control.stop.release_plan()
                return blocked
        result = original_fn(self, step)
        return _redact_typed_result(step if isinstance(step, dict) else {}, result)

    def set_execution_mode(self: Any, mode: str, *, drive_enabled: bool | None = None) -> None:
        control = _control(self)
        control.set_mode(mode)
        if drive_enabled is not None:
            control.drive_enabled = bool(drive_enabled)

    def note_escape(self: Any, now: float) -> bool:
        return _control(self).stop.note_escape(now)

    def note_user_input(self: Any, *, kind: str) -> bool:
        control = _control(self)
        return control.stop.note_user_input(mode=control.mode, kind=kind)

    cls.execute_step = execute_step
    cls.set_execution_mode = set_execution_mode
    cls.note_escape = note_escape
    cls.note_user_input = note_user_input
    cls._cherry_session_control_installed = True
    return True


def _poll_windows_stop(executor: Any, control: SessionControl) -> None:
    """On Windows, sample Esc, mouse buttons, and pointer movement. No-op elsewhere."""
    import os
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        escape = bool(user32.GetAsyncKeyState(0x1B) & 1)
        mouse_down = bool(user32.GetAsyncKeyState(0x01) & 0x8000 or user32.GetAsyncKeyState(0x02) & 0x8000)
        point = wintypes.POINT()
        pointer = None
        if user32.GetCursorPos(ctypes.byref(point)):
            pointer = (int(point.x), int(point.y))
        import time
        poll_stop_signals(
            control,
            escape_pressed=escape,
            pointer=pointer,
            mouse_down=mouse_down,
            key_down=False,
            now=time.monotonic(),
        )
        if control.stop.stopped and hasattr(executor, "stop_event"):
            executor.stop_event.set()
    except Exception:
        return


def _redact_typed_result(step: dict[str, Any], result: Any) -> Any:
    if str(step.get("capability") or "") != "device.keyboard.type_text" or not isinstance(result, dict):
        return result
    from desktop.secret_policy import typed_summary
    arguments = step.get("arguments") if isinstance(step.get("arguments"), dict) else {}
    text = arguments.get("text") if isinstance(arguments.get("text"), str) else ""
    summary = typed_summary(text)
    cloned = dict(result)
    receipt = dict(cloned.get("receipt") or {})
    local = receipt.get("local_result")
    if isinstance(local, dict):
        local = {key: value for key, value in local.items() if key not in {"text", "typed_text", "value", "preview"}}
        local["typed"] = summary
        receipt["local_result"] = local
    receipt["typed"] = summary
    cloned["receipt"] = receipt
    error = cloned.get("error")
    if isinstance(error, str) and text and text in error:
        cloned["error"] = "Text entry did not complete. The typed text was not logged."
    return cloned
