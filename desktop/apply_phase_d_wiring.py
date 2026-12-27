"""Bind the Windows executor to the shared Phase D allow-lists.

`python -m desktop.executor` loads the executor as `__main__`, not as
`desktop.executor`. The bind must update whichever module actually holds
ALLOWED_SHORTCUTS. Shortcut lookup also accepts aliases such as "enter"
and "Ctrl+C" without treating unknown chords as allowed.
"""
from __future__ import annotations

import sys
from typing import Any


class _ShortcutMap(dict):
    """Dict whose membership and lookup use canonical shortcut names."""

    def _canonical(self, key: Any) -> Any:
        if not isinstance(key, str):
            return key
        from desktop.local_allowlist import normalize_shortcut

        return normalize_shortcut(key) or key

    def __contains__(self, key: object) -> bool:
        return dict.__contains__(self, self._canonical(key))

    def __getitem__(self, key: Any) -> Any:
        return dict.__getitem__(self, self._canonical(key))


def _candidate_modules(explicit: Any | None) -> list[Any]:
    if explicit is not None:
        return [explicit]
    found: list[Any] = []
    for name in ("desktop.executor", "__main__"):
        mod = sys.modules.get(name)
        if mod is None:
            continue
        if hasattr(mod, "ALLOWED_SHORTCUTS") and hasattr(mod, "SAFE_APP_ALIASES"):
            found.append(mod)
    return found


def apply(executor_module: Any | None = None) -> bool:
    """Replace ALLOWED_SHORTCUTS and SAFE_APP_ALIASES on every loaded executor module."""
    modules = _candidate_modules(executor_module)
    if not modules:
        return False
    try:
        from desktop.local_allowlist import ALLOWED_SHORTCUTS, SAFE_APP_ALIASES
    except ImportError:
        return False
    shortcuts = _ShortcutMap(ALLOWED_SHORTCUTS)
    apps = frozenset(SAFE_APP_ALIASES)
    for module in modules:
        module.ALLOWED_SHORTCUTS = shortcuts
        module.SAFE_APP_ALIASES = apps
    return True
