"""Verify desktop.run_executor patches mouse and keyboard dispatchers."""
from __future__ import annotations


def test_run_executor_replaces_mouse_and_keyboard_dispatchers() -> None:
    from desktop import executor as ex

    import desktop.run_executor  # noqa: F401  # applies patches at import

    mouse = ex.DesktopExecutor._dispatch_approved_mouse
    keyboard = ex.DesktopExecutor._dispatch_approved_keyboard
    assert callable(mouse)
    assert callable(keyboard)

    # Invalid coordinates must fail closed via UnsupportedCapability
    try:
        mouse("click", -1, 0, "left")
        mouse_raised = False
    except ex.UnsupportedCapability as err:
        mouse_raised = True
        assert "coordinate" in str(err).lower() or "outside" in str(err).lower()
    assert mouse_raised

    # Unknown shortcut must fail closed
    try:
        keyboard("shortcut", "CTRL+ALT+DEL")
        keyboard_raised = False
    except ex.UnsupportedCapability as err:
        keyboard_raised = True
        assert "allow-list" in str(err).lower() or "shortcut" in str(err).lower()
    assert keyboard_raised
