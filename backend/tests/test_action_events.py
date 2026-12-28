from __future__ import annotations

from action_event_bridge import publish_browser_task, publish_task_transition
from action_event_engine import get_engine
from agent_runtime import CAPABILITIES, AgentRuntime


def setup_function():
    get_engine().reset()


def test_events_stay_inside_one_account_and_drop_secrets():
    engine = get_engine()
    secret = "password=hunter2 token=abc"
    first = engine.publish(
        account_id="account-a",
        action_name="device.app.launch",
        status="COMPLETED",
        description=f"Opened notepad {secret}",
        source="desktop",
        result="done",
    )
    engine.publish(
        account_id="account-b",
        action_name="device.app.launch",
        status="COMPLETED",
        description="Other account",
        source="desktop",
    )
    assert first is not None
    assert "hunter2" not in first.description
    assert [event.description for event in engine.history("account-a")] == [first.description]
    assert engine.history("account-b")[0].description == "Other account"
    assert engine.history("account-a")[0].progress is None


def test_duplicate_lifecycle_events_are_delivered_once():
    engine = get_engine()
    first = engine.publish(
        account_id="account-a", action_name="task", status="STARTED",
        description="Running", source="ledger", task_id="task-1",
    )
    second = engine.publish(
        account_id="account-a", action_name="task", status="STARTED",
        description="Running", source="ledger", task_id="task-1",
    )
    assert first is not None
    assert second is None
    assert len(engine.history("account-a")) == 1


def test_runtime_publishes_real_task_transitions_without_arguments(tmp_path):
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    secret = "expected private phrase"
    task = runtime.create_task(
        goal="Verify a private phrase",
        owner_user_id="account-1",
        origin_device_id="phone-1",
        steps=[{
            "step_id": "verify",
            "title": "Verify exact visible phrase",
            "capability": "screen.verify_text",
            "target_platform": "desktop",
            "arguments": {"expected_text": secret, "minimum_confidence": 70},
        }],
    )
    events = get_engine().history("account-1")
    assert events[-1].status == "APPROVAL_REQUIRED"
    assert events[-1].approval_required is True
    assert events[-1].cancellable is True
    assert secret not in repr(events[-1].public_dict())
    runtime.approve_step(task["task_id"], "verify")
    claimed = runtime.claim_next_step(task["task_id"], "desktop-1", "desktop", {"screen.verify_text"})
    assert claimed is not None
    runtime.record_step_result(
        task["task_id"], "verify", "desktop-1",
        success=False, verified=False, receipt={"error_code": "not_retryable"},
        error="The phrase was not visible.", claim_attempt=claimed["attempt_count"],
    )
    statuses = [event.status for event in get_engine().history("account-1")]
    assert "STARTED" in statuses
    assert statuses[-1] == "FAILED"
    assert "phrase was not visible" in (get_engine().history("account-1")[-1].error or "")


def test_cancel_publishes_cancelled_without_claiming_the_action_was_undone(tmp_path):
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    task = runtime.create_task(
        goal="Launch notepad",
        owner_user_id="account-1",
        origin_device_id="phone-1",
        steps=[{
            "step_id": "launch",
            "title": "Launch application",
            "capability": "device.app.launch",
            "target_platform": "desktop",
            "arguments": {"app": "notepad"},
        }],
    )
    cancelled = runtime.cancel_task(task["task_id"])
    assert cancelled["state"] == "cancelled"
    event = get_engine().history("account-1")[-1]
    assert event.status == "CANCELLED"
    assert event.cancellable is False


def test_browser_tasks_publish_without_page_results():
    publish_browser_task({
        "owner_id": "account-9",
        "task_id": "browser-1",
        "status": "running",
        "goal": "Search the public docs",
        "updated_at": "2026-12-28T00:00:00+00:00",
        "steps": [{"step_id": "search", "action": "browser.search", "status": "running"}],
        "result": {"page_text": "private page contents"},
    })
    event = get_engine().history("account-9")[-1]
    assert event.source == "browser"
    assert event.status == "IN_PROGRESS"
    assert "private page" not in event.public_dict()["description"]
    assert event.result is None


def test_task_without_an_account_is_not_broadcast():
    publish_task_transition({"task_id": "legacy", "state": "running", "goal": "old", "steps": []})
    assert get_engine().history("legacy") == []
    assert get_engine().history("") == []


def test_local_report_cannot_approve_or_invent_progress(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from action_event_dispatcher import router

    app = FastAPI()
    app.include_router(router)
    monkeypatch.setattr(
        "action_event_dispatcher._authorize_device",
        lambda _authorization: {"user_id": "account-1", "device_id": "desktop-1", "platform": "desktop"},
    )
    client = TestClient(app)
    headers = {"Authorization": "Bearer device-token-value"}
    rejected = client.post("/agent/action-events", headers=headers, json={
        "action_name": "device.app.launch",
        "status": "APPROVED",
        "description": "Pretend this was approved",
    })
    assert rejected.status_code == 422
    invented = client.post("/agent/action-events", headers=headers, json={
        "action_name": "device.app.launch",
        "status": "IN_PROGRESS",
        "description": "Opening an application",
        "progress": 40,
    })
    assert invented.status_code == 422
    accepted = client.post("/agent/action-events", headers=headers, json={
        "action_name": "device.app.launch",
        "status": "COMPLETED",
        "description": "Opened notepad",
        "result": "Opened notepad",
    })
    assert accepted.status_code == 200
    body = accepted.json()["event"]
    assert body["status"] == "COMPLETED"
    assert body["progress"] is None
    assert body["source"] == "desktop"
    listed = client.get("/agent/action-events", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["events"][-1]["event_id"] == body["event_id"]


def test_pause_holds_only_the_selected_task_and_does_not_undo_the_running_step(tmp_path):
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    held = runtime.create_task(
        goal="Adjust volume then open settings",
        owner_user_id="account-1",
        origin_device_id="desktop-1",
        steps=[
            {"step_id": "volume", "title": "Change volume", "capability": "device.volume.action", "target_platform": "desktop", "arguments": {"action": "up"}},
            {"step_id": "timer", "title": "Start timer", "capability": "device.timer.create", "target_platform": "desktop", "arguments": {"seconds": 30}},
        ],
    )
    other = runtime.create_task(
        goal="Open a folder",
        owner_user_id="account-1",
        origin_device_id="desktop-1",
        steps=[{"step_id": "folder", "title": "Open folder", "capability": "device.explorer.open_known_folder", "target_platform": "desktop", "arguments": {"folder": "documents"}}],
    )
    claimed = runtime.claim_next_step(held["task_id"], "desktop-1", "desktop", {"device.volume.action", "device.timer.create"})
    assert claimed is not None and claimed["step_id"] == "volume"
    pause = runtime.request_pause(held["task_id"])
    assert pause["pause_state"] == "PAUSE_REQUESTED"
    assert pause["interrupts_running_action"] is False
    assert runtime.claim_next_step(held["task_id"], "desktop-1", "desktop", {"device.volume.action", "device.timer.create"}) is None
    assert runtime.claim_next_step(other["task_id"], "desktop-1", "desktop", {"device.explorer.open_known_folder"}) is not None
    runtime.record_step_result(
        held["task_id"], "volume", "desktop-1",
        success=True, verified=True, receipt={"execution_accepted": True},
        claim_attempt=claimed["attempt_count"],
    )
    assert runtime.claim_next_step(held["task_id"], "desktop-1", "desktop", {"device.timer.create"}) is None
    statuses = [event.status for event in get_engine().history("account-1") if event.task_id == held["task_id"]]
    assert "PAUSE_REQUESTED" in statuses
    assert "PAUSED" in statuses
    try:
        runtime.resume_paused_task(held["task_id"], "desktop-1")
    except Exception as exc:
        message = str(exc)
    else:
        raise AssertionError("resume without a checkpoint should fail")
    assert message.startswith("No checkpoint is saved.")
    assert "not undo" in message


def test_screen_observation_uses_the_observing_state_without_a_second_island():
    from action_event_engine import visual_state_for

    assert visual_state_for("desktop.observation.session", "STARTED") == "OBSERVING"
    assert visual_state_for("desktop.observation.session", "COMPLETED") == "SUCCESS"


def test_animation_registry_covers_every_capability_and_names_unused_motions():
    import json
    from pathlib import Path

    registry = json.loads(Path("screen ai/src/dynamic-island/capability-animations.json").read_text())
    missing = sorted(set(CAPABILITIES) - set(registry["actions"]))
    assert missing == []
    assert registry["actions"]["device.mouse.click"]["motion"] == "click"
    assert registry["actions"]["device.keyboard.type_text"]["motion"] == "typing"
    assert registry["actions"]["device.app.launch"]["motion"] == "launch"
    assert registry["actions"]["device.browser.open_url"]["motion"] == "browse"
    assert registry["actions"]["screen.capture_ocr"]["motion"] == "capture"
    assert registry["actions"]["agent.task.request"]["motion"] == "delegate"
    assert registry["fallback"]["integrated"] is False
    for name in ("download", "upload", "brightness", "terminal", "python", "double-click", "drag"):
        assert name in registry["defined_but_unused"]
        assert name not in registry["actions"]


def test_android_events_require_a_paired_android_device_and_drop_notification_text(monkeypatch):
    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient

    from action_event_dispatcher import router

    app = FastAPI()
    app.include_router(router)
    devices = {
        "android": {"user_id": "account-1", "device_id": "phone-1", "platform": "android"},
        "desktop": {"user_id": "account-1", "device_id": "desktop-1", "platform": "desktop"},
    }

    def authorize(authorization):
        token = (authorization or "").removeprefix("Bearer ").strip()
        if token not in devices:
            raise HTTPException(status_code=401, detail="Invalid or revoked device token.")
        return devices[token]

    monkeypatch.setattr("action_event_dispatcher._authorize_device", authorize)
    client = TestClient(app)
    connected = client.post("/agent/action-events", headers={"Authorization": "Bearer android"}, json={
        "action_name": "android.device.connected",
        "status": "COMPLETED",
        "description": "Android phone connected",
    })
    assert connected.status_code == 200
    assert connected.json()["event"]["source"] == "android"
    rejected = client.post("/agent/action-events", headers={"Authorization": "Bearer desktop"}, json={
        "action_name": "android.device.disconnected",
        "status": "COMPLETED",
        "description": "Android phone disconnected",
    })
    assert rejected.status_code == 403
    unauthenticated = client.post("/agent/action-events", headers={"Authorization": "Bearer nope"}, json={
        "action_name": "android.device.connected",
        "status": "COMPLETED",
        "description": "Android phone connected",
    })
    assert unauthenticated.status_code == 401
    leaked = client.post("/agent/action-events", headers={"Authorization": "Bearer android"}, json={
        "action_name": "android.notification.received",
        "status": "COMPLETED",
        "description": "A WhatsApp notification was observed on this phone",
        "result": "secret message body",
    })
    assert leaked.status_code == 422
    duplicate = client.post("/agent/action-events", headers={"Authorization": "Bearer android"}, json={
        "action_name": "android.device.connected",
        "status": "COMPLETED",
        "description": "Android phone connected",
    })
    assert duplicate.status_code == 429

    engine = get_engine()
    own = engine.subscribe("account-a")
    other = engine.subscribe("account-b")
    engine.publish(
        account_id="account-a", action_name="voice.listen", status="STARTED",
        description="Listening", source="voice",
    )
    assert own.get_nowait().visual_state == "LISTENING"
    assert other.empty()
