"""Preferred CHERRY AI desktop executor entry (Part 2 hardened mouse path).

Applies the mouse_safety dual-recheck + delivery-only receipt path onto
DesktopExecutor, then starts the normal paired executor loop.

Usage (from repository root):

    $Env:PYTHONPATH = (Resolve-Path .).Path
    py -3.12 -m desktop.run_executor --pair
    py -3.12 -m desktop.run_executor

The classic `python -m desktop.executor` entry still works but uses the
inline mouse implementation until that method is wired the same way.
"""
from __future__ import annotations

from desktop.mouse_safety import MouseSafetyError, dispatch_approved_mouse
from desktop import executor as ex


def _patched_dispatch_approved_mouse(
    kind: str, x: int, y: int, value: int | str
) -> dict:
    try:
        return dispatch_approved_mouse(kind, x, y, value)
    except MouseSafetyError as err:
        raise ex.UnsupportedCapability(str(err)) from err


# Apply once at import time so every DesktopExecutor instance uses the hardened path.
ex.DesktopExecutor._dispatch_approved_mouse = staticmethod(_patched_dispatch_approved_mouse)


def main() -> int:
    return ex.main()


if __name__ == "__main__":
    raise SystemExit(main())
