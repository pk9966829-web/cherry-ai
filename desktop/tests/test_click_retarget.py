import types
from desktop.click_retarget import decide_click, install_click_retarget


def test_unmoved_window_keeps_coordinates():
    bounds = {"left": 0, "top": 0, "right": 100, "bottom": 80}
    decision = decide_click({"bounds": bounds, "controls": []}, 10, 10, bounds, [])
    assert decision == {"ok": True, "x": 10, "y": 10, "reason": "unmoved_or_unknown"}


def test_moved_window_without_a_label_cancels():
    decision = decide_click(
        {"bounds": {"left": 0, "top": 0, "right": 100, "bottom": 80}, "controls": []},
        10, 10,
        {"left": 40, "top": 0, "right": 140, "bottom": 80},
        [],
    )
    assert decision["ok"] is False


def test_moved_window_retargets_the_same_unique_control():
    anchor = {
        "bounds": {"left": 0, "top": 0, "right": 200, "bottom": 100},
        "controls": [{"text": "Save", "bounds": {"left": 10, "top": 10, "right": 40, "bottom": 30}}],
    }
    current = [{"text": "Save", "bounds": {"left": 110, "top": 10, "right": 150, "bottom": 30}}]
    decision = decide_click(anchor, 12, 12, {"left": 100, "top": 0, "right": 300, "bottom": 100}, current)
    assert decision["ok"] is True
    assert decision["x"] == 130
    assert decision["y"] == 20
    assert decision["reason"] == "retargeted"


def test_install_cancels_stale_click_before_dispatch():
    calls = []

    class UnsupportedCapability(RuntimeError):
        pass

    class DesktopExecutor:
        @staticmethod
        def _dispatch_approved_screen_observation():
            return {"observation": {"window_bounds": {"left": 0, "top": 0, "right": 50, "bottom": 40}, "controls": [
                {"text": "Save", "bounds": {"left": 0, "top": 0, "right": 20, "bottom": 20}}
            ]}}

        @staticmethod
        def _dispatch_approved_mouse(kind, x, y, value):
            calls.append((kind, x, y, value))
            return {"success": True}

    module = types.ModuleType("desktop.executor")
    module.DesktopExecutor = DesktopExecutor
    module.UnsupportedCapability = UnsupportedCapability
    assert install_click_retarget(module, read_window=lambda: {
        "bounds": {"left": 80, "top": 0, "right": 180, "bottom": 40},
        "controls": [],
    })
    executor = DesktopExecutor()
    executor._dispatch_approved_screen_observation()
    try:
        executor._dispatch_approved_mouse("click", 5, 5, "left")
    except UnsupportedCapability:
        pass
    else:
        raise AssertionError("stale click was dispatched")
    assert calls == []
