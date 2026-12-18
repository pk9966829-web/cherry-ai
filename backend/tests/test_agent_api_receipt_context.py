from __future__ import annotations

import agent_api


def test_claim_returns_server_derived_account_receipt_context(monkeypatch):
    device = {
        "device_id": "device-1",
        "platform": "desktop",
        "capabilities": ["device.app.launch"],
        "user_id": "account-1",
    }
    task = {"owner_user_id": "account-1"}
    claimed_step = {
        "step_id": "step-1",
        "capability": "device.app.launch",
        "arguments": {"app": "notepad"},
        "claim_id": "a" * 32,
    }

    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: device)

    def fake_runtime_call(callback, *_args, **_kwargs):
        if callback.__name__ == "get_task":
            return task
        if callback.__name__ == "claim_next_step":
            return claimed_step
        raise AssertionError(f"Unexpected runtime call: {callback.__name__}")

    monkeypatch.setattr(agent_api, "_runtime_call", fake_runtime_call)

    result = agent_api.claim_agent_task_step(
        "task-1",
        authorization="Bearer device-token",
    )

    assert result["step"]["receipt_context"] == {"account_id": "account-1", "claim_id": "a" * 32}
    assert "receipt_context" not in claimed_step
