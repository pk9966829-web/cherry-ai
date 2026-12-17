from datetime import datetime, timezone

import pytest

from specialist_assignment import auto_assign_specialists, select_specialist_roles


NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)


class FakeStore:
    def __init__(self):
        self.orders = []

    def list_for_task(self, task_id, *, account_id):
        return [
            order for order in self.orders
            if order["task_id"] == task_id and order["account_id"] == account_id
        ]

    def assign(self, order, *, task, now=None):
        assert order["task_id"] == task["task_id"]
        assert order["account_id"] == task["owner_user_id"]
        self.orders.append({**order, "status": "assigned"})
        return {**order, "status": "assigned"}


def task(**overrides):
    value = {
        "task_id": "task-123",
        "owner_user_id": "account-123",
        "state": "running",
        "steps": [
            {"capability": "device.app.launch", "target_platform": "desktop"},
            {"capability": "browser.search_products", "target_platform": "browser"},
            {"capability": "device.timer.create", "target_platform": "desktop"},
        ],
    }
    value.update(overrides)
    return value


def test_role_selection_is_deterministic_allowlisted_and_bounded():
    assert select_specialist_roles(
        "Research and compare products, then write a report and build the code"
    ) == ["software_engineer", "researcher", "writer"]
    assert select_specialist_roles("open Chrome and set a timer") == ["device_operator"]
    assert select_specialist_roles("do something vague") == []
    assert select_specialist_roles("research and write", limit=1) == ["researcher"]


@pytest.mark.parametrize("limit", [-1, 4, True])
def test_role_selection_rejects_invalid_limits(limit):
    with pytest.raises(ValueError):
        select_specialist_roles("research", limit=limit)


def test_role_selection_uses_word_boundaries_not_substrings():
    assert select_specialist_roles("Write a report") == ["writer"]
    assert select_specialist_roles("Open Chrome") == ["device_operator"]


def test_auto_assignment_creates_at_most_three_scoped_proposal_orders():
    store = FakeStore()
    assigned = auto_assign_specialists(
        task(), "Research this, write a report, and open Chrome",
        store, now=NOW,
    )
    assert [item["specialist"] for item in assigned] == [
        "researcher", "writer", "device_operator",
    ]
    assert len(store.orders) == 3
    assert all(item["execution_policy"] == "propose-through-agent-runtime-only" for item in assigned)
    researcher = next(item for item in assigned if item["specialist"] == "researcher")
    assert researcher["allowed_capabilities"] == ["browser.search_products"]
    assert all(item["account_id"] == "account-123" for item in assigned)
    assert all(item["max_steps"] == 2 and item["max_attempts"] == 1 for item in assigned)


def test_auto_assignment_is_idempotent_for_existing_roles():
    store = FakeStore()
    first = auto_assign_specialists(task(), "research this", store, now=NOW)
    second = auto_assign_specialists(task(), "research this", store, now=NOW)
    assert len(first) == 1
    assert second == []
    assert len(store.orders) == 1


@pytest.mark.parametrize("overrides", [
    {"owner_user_id": None},
    {"state": "completed"},
    {"state": "failed"},
    {"state": "cancelled"},
])
def test_auto_assignment_skips_unowned_or_terminal_tasks(overrides):
    store = FakeStore()
    assert auto_assign_specialists(task(**overrides), "research this", store, now=NOW) == []
    assert store.orders == []


def test_auto_assignment_rejects_naive_clock_and_does_not_grant_unrelated_capabilities():
    store = FakeStore()
    with pytest.raises(ValueError):
        auto_assign_specialists(task(), "research this", store, now=datetime(2026, 12, 17))
    assigned = auto_assign_specialists(
        task(steps=[{"capability": "device.app.launch", "target_platform": "desktop"}]),
        "research this", store, now=NOW,
    )
    assert assigned[0]["allowed_capabilities"] == []
