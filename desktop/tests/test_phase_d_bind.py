"""Phase D bind replaces executor allow-lists from the shared module."""
import sys
import types

from desktop.apply_phase_d_wiring import apply
from desktop.local_allowlist import ALLOWED_SHORTCUTS, SAFE_APP_ALIASES


def _fake():
    fake = types.ModuleType("desktop.executor")
    fake.ALLOWED_SHORTCUTS = {"ESC": (0x1B,)}
    fake.SAFE_APP_ALIASES = {"notepad"}
    return fake


def test_apply_replaces_module_lists():
    fake = _fake()
    sys.modules["desktop.executor"] = fake
    try:
        assert apply() is True
        assert "CTRL+T" in fake.ALLOWED_SHORTCUTS
        assert fake.ALLOWED_SHORTCUTS["ctrl+c"] == ALLOWED_SHORTCUTS["CTRL+C"]
        assert fake.ALLOWED_SHORTCUTS["enter"] == ALLOWED_SHORTCUTS["ENTER"]
        assert "alt+f4" not in fake.ALLOWED_SHORTCUTS
        assert "paint" in fake.SAFE_APP_ALIASES
        assert fake.SAFE_APP_ALIASES == SAFE_APP_ALIASES
        assert "powershell" not in fake.SAFE_APP_ALIASES
    finally:
        sys.modules.pop("desktop.executor", None)


def test_apply_binds_main_module_entrypoint():
    fake = types.ModuleType("__main__")
    fake.ALLOWED_SHORTCUTS = {"ESC": (0x1B,)}
    fake.SAFE_APP_ALIASES = {"notepad"}
    sys.modules.pop("desktop.executor", None)
    previous = sys.modules.get("__main__")
    sys.modules["__main__"] = fake
    try:
        assert apply() is True
        assert "PAGEUP" in fake.ALLOWED_SHORTCUTS
        assert fake.ALLOWED_SHORTCUTS["pgup"] == ALLOWED_SHORTCUTS["PAGEUP"]
    finally:
        if previous is not None:
            sys.modules["__main__"] = previous
