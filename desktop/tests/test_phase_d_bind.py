"""Phase D bind replaces executor allow-lists from the shared module."""
import sys
import types

from desktop.apply_phase_d_wiring import apply
from desktop.local_allowlist import ALLOWED_SHORTCUTS, SAFE_APP_ALIASES


def test_apply_replaces_module_lists():
    fake = types.ModuleType("desktop.executor")
    fake.ALLOWED_SHORTCUTS = {"ESC": (0x1B,)}
    fake.SAFE_APP_ALIASES = {"notepad"}
    sys.modules["desktop.executor"] = fake
    try:
        assert apply() is True
        assert "CTRL+T" in fake.ALLOWED_SHORTCUTS
        assert fake.ALLOWED_SHORTCUTS["CTRL+C"] == ALLOWED_SHORTCUTS["CTRL+C"]
        assert "paint" in fake.SAFE_APP_ALIASES
        assert fake.SAFE_APP_ALIASES == SAFE_APP_ALIASES
        assert "powershell" not in fake.SAFE_APP_ALIASES
    finally:
        sys.modules.pop("desktop.executor", None)
