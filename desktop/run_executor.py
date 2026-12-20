"""Preferred CHERRY AI desktop executor entry (Part 2 hardened input paths).

Applies mouse_safety + keyboard_safety dual-recheck / delivery-only receipt
paths onto DesktopExecutor, then starts the normal paired executor loop.

Usage (from repository root):

    $Env:PYTHONPATH = (Resolve-Path .).Path
    py -3.12 -m desktop.run_executor --pair
    py -3.12 -m desktop.run_executor
    py -3.12 -m desktop.run_executor --once
"""
from __future__ import annotations

import sys
from typing import Any

from desktop.keyboard_safety import KeyboardSafetyError, dispatch_approved_keyboard
from desktop.mouse_safety import MouseSafetyError, dispatch_approved_mouse
from desktop import executor as ex


def _patched_dispatch_approved_mouse(
    kind: str, x: int, y: int, value: int | str
) -> dict[str, Any]:
    try:
        return dispatch_approved_mouse(kind, x, y, value)
    except MouseSafetyError as err:
        raise ex.UnsupportedCapability(str(err)) from err


def _patched_dispatch_approved_keyboard(kind: str, value: str) -> dict[str, Any]:
    try:
        return dispatch_approved_keyboard(kind, value)
    except KeyboardSafetyError as err:
        raise ex.UnsupportedCapability(str(err)) from err


ex.DesktopExecutor._dispatch_approved_mouse = staticmethod(_patched_dispatch_approved_mouse)
ex.DesktopExecutor._dispatch_approved_keyboard = staticmethod(_patched_dispatch_approved_keyboard)


def main(argv: list[str] | None = None) -> int:
    return ex.main(argv if argv is not None else sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
