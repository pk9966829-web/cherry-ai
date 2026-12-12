"""Phase 14.4 shared task-status presentation contract tests."""

from task_presentation import task_presentation


def test_waiting_for_approval_has_priority_over_running():
    result = task_presentation({
        "state": "running",
        "waiting_for_approval": True,
        "steps": [{"state": "awaiting_approval"}],
    })
    assert result == {
        "display_status": "pending_approval",
        "status_label": "Waiting for your approval",
        "terminal": False,
        "verified": False,
    }


def test_completed_task_is_not_called_verified_without_explicit_verification():
    result = task_presentation({"state": "completed", "steps": [{"state": "completed"}]})
    assert result["display_status"] == "completed_unverified"
    assert result["verified"] is False


def test_only_explicitly_verified_completed_task_gets_verified_complete():
    result = task_presentation({"state": "completed", "verified": True})
    assert result["display_status"] == "verified_complete"
    assert result["verified"] is True
    assert result["terminal"] is True


def test_failed_task_with_completed_steps_is_reported_as_partial():
    result = task_presentation({
        "state": "failed",
        "steps": [{"state": "completed"}, {"state": "failed"}],
    })
    assert result["display_status"] == "partially_completed"
    assert result["terminal"] is False
    assert result["verified"] is False


def test_failure_without_completed_steps_is_failed():
    result = task_presentation({"state": "failed", "steps": [{"state": "failed"}]})
    assert result["display_status"] == "failed"
    assert result["terminal"] is True


def test_unknown_or_missing_state_fails_closed_to_queued():
    assert task_presentation({})["display_status"] == "queued"
    assert task_presentation({"state": "new_future_state"})["display_status"] == "queued"


def test_cancellation_is_not_reported_as_success():
    result = task_presentation({"state": "cancelled"})
    assert result["display_status"] == "cancelled"
    assert result["verified"] is False



def test_device_task_updates_include_the_same_canonical_status(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import agent_api

    class RuntimeStub:
        def list_tasks(self, limit, user_id=None):
            return [{
                "task_id": "task-123",
                "owner_user_id": "account-123",
                "origin_device_id": "phone-123",
                "goal": "Send an email",
                "state": "awaiting_approval",
                "updated_at": "2026-12-13T00:00:00+00:00",
                "error": None,
                "progress": {"completed": 0, "total": 1},
                "current_step": None,
                "next_step": None,
                "waiting_for_approval": True,
                "steps": [{
                    "step_id": "send",
                    "title": "Send email",
                    "capability": "email.send",
                    "state": "awaiting_approval",
                    "receipt": None,
                    "error": None,
                }],
            }]

    monkeypatch.setattr(agent_api, "runtime", RuntimeStub())
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: {
        "device_id": "phone-123", "user_id": "account-123"
    })
    app = FastAPI()
    app.include_router(agent_api.router)
    response = TestClient(app).get(
        "/agent/tasks/updates",
        headers={"Authorization": "Bearer paired-device-token"},
    )

    assert response.status_code == 200
    update = response.json()["updates"][0]
    assert update["task_id"] == "task-123"
    assert update["display_status"] == "pending_approval"
    assert update["status_label"] == "Waiting for your approval"
    assert update["terminal"] is False
    assert update["verified"] is False
