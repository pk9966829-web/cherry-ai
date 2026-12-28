import pytest

from desktop.cursor_events import automation_stopped, bounds_center, cursor_event, virtual_absolute


def test_virtual_desktop_mapping_uses_the_whole_desktop_origin():
    assert virtual_absolute(0, 0, 0, 0, 1920, 1080) == (0, 0)
    assert virtual_absolute(1919, 1079, 0, 0, 1920, 1080) == (65535, 65535)
    # A point on a monitor to the left of the primary display stays addressable.
    dx, dy = virtual_absolute(-100, 40, -1920, 0, 3840, 1080)
    assert dx == int(1820 * 65535 / 3839)
    assert dy == int(40 * 65535 / 1079)


def test_points_outside_the_virtual_desktop_are_rejected():
    with pytest.raises(ValueError):
        virtual_absolute(2000, 10, 0, 0, 1920, 1080)


def test_unreliable_bounds_are_not_presented_as_a_target():
    event = cursor_event("click", 10, 10, status="completed", detail="Accepted.", bounds={"left": 0, "top": 0, "right": 5, "bottom": 5})
    assert event["verified_bounds"] is None
    assert event["status"] == "completed"


def test_verified_control_bounds_keep_their_center():
    bounds = {"left": 10, "top": 20, "right": 30, "bottom": 40}
    assert bounds_center(bounds) == (20, 30)
    event = cursor_event("click", 20, 30, status="completed", detail="Accepted.", bounds=bounds)
    assert event["verified_bounds"] == bounds
    assert event["type"] == "cursor.click"


def test_a_failed_action_cannot_carry_a_verified_target():
    event = cursor_event(
        "click", 4, 4, status="failed", detail="Windows did not accept the click.",
        bounds={"left": 0, "top": 0, "right": 8, "bottom": 8},
    )
    assert event["verified_bounds"] is None
    assert event["status"] == "failed"


def test_stop_blocks_the_next_mouse_action():
    assert automation_stopped(lambda: True) is True
    assert automation_stopped(lambda: False) is False
    assert automation_stopped(None) is False
