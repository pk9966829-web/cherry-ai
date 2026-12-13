"""Phase 14.9 bounded scheduling and cancellation regressions."""
from datetime import datetime, timedelta, timezone

import pytest

from agent_runtime import AgentRuntime, AgentRuntimeError


def _step():
    return {
        "step_id": "volume", "capability": "device.volume.set",
        "target_platform": "android", "title": "Set volume",
        "arguments": {"volume": 30}, "depends_on": [],
        "expected_outcome": "Phone volume is set to 30 percent",
    }


def _future(minutes=5):
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def test_scheduled_task_waits_until_due_and_can_be_rescheduled(tmp_path):
    runtime = AgentRuntime(tmp_path / "schedule.db")
    task = runtime.create_task(
        "Run a scheduled phone action", [_step()], origin_device_id="phone-a",
        owner_user_id="account-a", scheduled_at=_future(5),
    )
    assert task["state"] == "scheduled"
    assert runtime.claim_next_step(task["task_id"], "phone-a", "android", {"device.volume.set"}) is None
    updated = runtime.reschedule_task(task["task_id"], _future(15), "phone-a")
    assert updated["state"] == "scheduled"
    assert updated["scheduled_at"] is not None
    assert any(e["event_type"] == "task_schedule_updated" for e in updated["audit_events"])
    assert [x["task_id"] for x in runtime.list_scheduled_tasks("account-a")] == [task["task_id"]]
    assert runtime.list_scheduled_tasks("account-b") == []


def test_schedule_window_rejects_too_soon_and_too_far(tmp_path):
    runtime = AgentRuntime(tmp_path / "schedule_bounds.db")
    with pytest.raises(AgentRuntimeError, match="at least one minute"):
        runtime.create_task("Too soon", [_step()], scheduled_at=_future(0))
    with pytest.raises(AgentRuntimeError, match="30 days"):
        runtime.create_task(
            "Too far", [_step()],
            scheduled_at=(datetime.now(timezone.utc) + timedelta(days=31)).isoformat(),
        )
    task = runtime.create_task("Valid schedule", [_step()], scheduled_at=_future(5))
    with pytest.raises(AgentRuntimeError, match="30 days"):
        runtime.reschedule_task(
            task["task_id"],
            (datetime.now(timezone.utc) + timedelta(days=31)).isoformat(),
        )


def test_started_task_cannot_be_rescheduled(tmp_path):
    runtime = AgentRuntime(tmp_path / "schedule_started.db")
    task = runtime.create_task("Start now", [_step()])
    claimed = runtime.claim_next_step(task["task_id"], "phone-a", "android", {"device.volume.set"})
    assert claimed is not None
    with pytest.raises(AgentRuntimeError, match="unstarted"):
        runtime.reschedule_task(task["task_id"], _future(5))


def test_scheduled_task_can_be_cancelled_without_becoming_executable(tmp_path):
    runtime = AgentRuntime(tmp_path / "schedule_cancel.db")
    task = runtime.create_task("Cancel future work", [_step()], scheduled_at=_future(5))
    cancelled = runtime.cancel_task(task["task_id"])
    assert cancelled["state"] == "cancelled"
    assert runtime.claim_next_step(task["task_id"], "phone-a", "android", {"device.volume.set"}) is None


def test_schedule_api_is_origin_device_and_account_bound(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import agent_api

    runtime = AgentRuntime(tmp_path / "schedule_api.db")
    task = runtime.create_task(
        "Account-bound scheduled task", [_step()], origin_device_id="phone-a",
        owner_user_id="account-a", scheduled_at=_future(5),
    )
    monkeypatch.setattr(agent_api, "runtime", runtime)
    actor = {"device_id": "phone-a", "user_id": "account-a", "platform": "android"}
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: dict(actor))
    app = FastAPI()
    app.include_router(agent_api.router)
    client = TestClient(app)
    headers = {"Authorization": "Bearer paired-device"}

    listed = client.get("/agent/scheduled-tasks", headers=headers)
    assert listed.status_code == 200
    assert [item["task_id"] for item in listed.json()["tasks"]] == [task["task_id"]]

    updated = client.post(
        f"/agent/tasks/{task['task_id']}/schedule",
        headers=headers,
        json={"scheduled_at": _future(12)},
    )
    assert updated.status_code == 200

    actor["device_id"] = "phone-b"
    denied = client.post(
        f"/agent/tasks/{task['task_id']}/schedule",
        headers=headers,
        json={"scheduled_at": _future(15)},
    )
    assert denied.status_code == 403


def test_reschedule_cannot_move_task_past_its_expiry(tmp_path):
    runtime = AgentRuntime(tmp_path / "schedule_expiry.db")
    start = datetime.now(timezone.utc) + timedelta(minutes=5)
    expiry = datetime.now(timezone.utc) + timedelta(minutes=30)
    task = runtime.create_task(
        "Respect task retention expiry", [_step()],
        scheduled_at=start.isoformat(), expires_at=expiry.isoformat(),
    )
    with pytest.raises(AgentRuntimeError, match="before the task expiry"):
        runtime.reschedule_task(task["task_id"], (datetime.now(timezone.utc) + timedelta(minutes=45)).isoformat())
