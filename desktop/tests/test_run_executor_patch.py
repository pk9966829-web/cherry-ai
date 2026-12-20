"""Verify desktop.run_executor patches the mouse dispatcher."""
from __future__ import annotations


def test_run_executor_replaces_mouse_dispatcher() -> None:
    from desktop import executor as ex
    from desktop.mouse_safety import dispatch_approved_mouse

    # Importing run_executor applies the patch at module load.
    import desktop.run_executor  # noqa: F401

    patched = ex.DesktopExecutor._dispatch_approved_mouse
    assert patched is not None
    # The patched staticmethod should call into mouse_safety (same failure on bad coords).
    try:
        patched("click", -1, 0, "left")
        raised = False
    except ex.UnsupportedCapability as err:
        raised = True
        assert "coordinates" in str(err).lower() or "outside" in str(err).lower()
    assert raised, "patched mouse dispatcher must reject invalid coordinates"

    # Sanity: underlying helper still exists
    assert callable(dispatch_approved_mouse)
