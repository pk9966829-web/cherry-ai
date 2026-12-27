from desktop_plan_snapshot import desktop_plan_snapshot


def test_snapshot_keeps_unfinished_desktop_steps_only():
    task = {"steps": [
        {"step_id": "a", "target_platform": "desktop", "state": "ready", "capability": "device.app.launch", "arguments": {"app": "notepad"}},
        {"step_id": "b", "target_platform": "android", "state": "ready", "capability": "device.volume.set", "arguments": {}},
        {"step_id": "c", "target_platform": "desktop", "state": "completed", "capability": "screen.observe", "arguments": {}},
    ]}
    assert desktop_plan_snapshot(task) == [
        {"step_id": "a", "capability": "device.app.launch", "arguments": {"app": "notepad"}},
    ]
