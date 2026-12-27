"""Bind the Windows executor to the shared Phase D allow-lists.

Called when the executor constructs its screen-observation store, so the
inline shortcut and app lists in desktop.executor are replaced without a
full rewrite of that module.
"""
from __future__ import annotations

import sys
from typing import Any


def apply(executor_module: Any | None = None) -> bool:
    """Replace ALLOWED_SHORTCUTS and SAFE_APP_ALIASES on the executor module."""
    if executor_module is None:
        executor_module = sys.modules.get("desktop.executor")
    if executor_module is None:
        return False
    try:
        from desktop.local_allowlist import ALLOWED_SHORTCUTS, SAFE_APP_ALIASES
    except ImportError:
        return False
    executor_module.ALLOWED_SHORTCUTS = dict(ALLOWED_SHORTCUTS)
    executor_module.SAFE_APP_ALIASES = frozenset(SAFE_APP_ALIASES)
    return True
