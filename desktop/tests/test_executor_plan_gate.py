import types
from desktop.executor_plan_gate import install_executor_plan_gate, task_is_claimable


def test_duplicate_clicks_are_not_claimable():
    click = {"capability": "device.mouse.click", "arguments": {"x": 1, "y": 2, "button": "left"}}
    assert task_is_claimable({"desktop_plan": [click, dict(click)]}, ["device.mouse.click"]) is False


def test_single_launch_is_claimable():
    assert task_is_claimable({
        "desktop_plan": [{"capability": "device.app.launch", "arguments": {"app": "notepad"}}]
    }, ["device.app.launch"]) is True


def test_missing_plan_stays_claimable():
    assert task_is_claimable({"task_id": "t"}) is True


def test_install_filters_the_advertised_list():
    class DesktopExecutor:
        def list_available_tasks(self):
            return [
                {"task_id": "ok", "desktop_plan": [{"capability": "screen.observe", "arguments": {}}]},
                {"task_id": "bad", "desktop_plan": [
                    {"capability": "device.mouse.click", "arguments": {"x": 3, "y": 4, "button": "left"}},
                    {"capability": "device.mouse.click", "arguments": {"x": 3, "y": 4, "button": "left"}},
                ]},
            ]

    module = types.ModuleType("desktop.executor")
    module.DesktopExecutor = DesktopExecutor
    module.SUPPORTED_CAPABILITIES = ("screen.observe", "device.mouse.click")
    assert install_executor_plan_gate(module) is True
    assert [item["task_id"] for item in DesktopExecutor().list_available_tasks()] == ["ok"]
