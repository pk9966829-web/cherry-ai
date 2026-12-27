"""Phase D runtime wiring helper for desktop.executor.

Import this module after desktop.executor is loaded to replace the inline
ALLOWED_SHORTCUTS and SAFE_APP_ALIASES with the shared allow-list from
desktop.local_allowlist. This prevents list drift without requiring a full
rebuild of the large executor.py file.

Usage (once, at the bottom of desktop/executor.py or in a test/entrypoint):

    import desktop.apply_phase_d_wiring
    desktop.apply_phase_d_wiring.apply()

Or call apply(executor_module) explicitly.
"""
from __future__ import annotations

from typing import Any


def apply(executor_module: Any | None = None) -> bool:
    """Replace executor allow-lists with the shared Phase D lists.

    Returns True if the wiring was applied or was already present.
    """
    if executor_module is None:
        import desktop.executor as executor_module

    try:
        from desktop.local_allowlist import ALLOWED_SHORTCUTS, SAFE_APP_ALIASES
    except ImportError:
        return False

    # Always assign the shared lists so they stay in sync.
    executor_module.ALLOWED_SHORTCUTS = dict(ALLOWED_SHORTCUTS)
    executor_module.SAFE_APP_ALIASES = frozenset(SAFE_APP_ALIASES)
    return True


if __name__ == "__main__":
    import desktop.executor as ex
    ok = apply(ex)
    print("Phase D wiring applied:" if ok else "Phase D wiring failed:", ok)
    print("Shortcuts:", len(ex.ALLOWED_SHORTCUTS))
    print("Apps:", len(ex.SAFE_APP_ALIASES))
