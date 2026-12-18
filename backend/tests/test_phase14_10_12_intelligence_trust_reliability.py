"""Phase 14.10–14.12 deterministic intelligence, trust and reliability tests."""
from contextlib import contextmanager
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor

import pytest

from autonomous_task_intelligence import assess_plan, recovery_guidance
from execution_limits import claim_slot, MAX_ACTIVE_CLAIMS
from task_decomposition import decompose_goal_plan


def _plan(capability="device.volume.set", platform="android"):
    return decompose_goal_plan({
        "goal": "Set phone volume",
        "intent": "actionable",
        "steps": [{
            "step_id": "volume", "title": "Set volume", "capability": capability,
            "target_platform": platform, "arguments": {"volume": 30},
            "depends_on": [], "expected_outcome": "Volume is set to 30 percent",
        }],
    })


def test_policy_assessment_never_authorizes_execution_and_blocks_unknown_capabilities():
    policy = {"device.volume.set": {
        "platforms": ["android"], "requires_permission": True, "risk": "low",
        "requires_approval": False, "reversible": True,
    }}
    eligible = assess_plan(_plan(), policy)
    assert eligible["decision"] == "eligible_for_permission_checks"
    assert eligible["execution_authorized"] is False
    assert eligible["low_risk_steps"] == ["volume"]

    blocked = assess_plan(_plan("unknown.capability"), policy)
    assert blocked["decision"] == "blocked"
    assert blocked["blocked_steps"] == [{"step_id": "volume", "reason": "unknown_capability"}]
    assert blocked["execution_authorized"] is False


def test_policy_assessment_requires_approval_for_consequential_capability():
    policy = {"email.send": {
        "platforms": ["desktop"], "requires_permission": True, "risk": "high",
        "requires_approval": True, "reversible": False,
    }}
    plan = _plan("email.send", "desktop")
    result = assess_plan(plan, policy)
    assert result["decision"] == "approval_required"
    assert result["approval_required_steps"] == ["volume"]
    assert result["execution_authorized"] is False


@pytest.mark.parametrize("state,error,started,expected", [
    ("running", "network_timeout", False, "bounded_backoff"),
    ("running", "outcome_unknown", True, "stop_and_verify"),
    ("awaiting_approval", None, False, "wait_for_user_or_evidence"),
    ("completed", "rate_limited", False, "bounded_backoff"),
    ("failed", "bad_arguments", False, "surface_failure"),
])
def test_recovery_guidance_is_deterministic_and_does_not_replay_ambiguous_actions(state,error,started,expected):
    result = recovery_guidance(state, error, action_started=started)
    assert result["strategy"] == expected
    if expected == "stop_and_verify":
        assert result["retry"] is False
        assert result["user_confirmation_required"] is True


def test_execution_claim_slots_are_bounded_and_released():
    held = []
    for _ in range(MAX_ACTIVE_CLAIMS):
        context = claim_slot()
        assert context.__enter__() is True
        held.append(context)
    try:
        with claim_slot() as available:
            assert available is False
    finally:
        for context in reversed(held):
            context.__exit__(None, None, None)
    with claim_slot() as available:
        assert available is True


def test_execution_claim_slot_releases_on_exception():
    with pytest.raises(RuntimeError):
        with claim_slot() as available:
            assert available is True
            raise RuntimeError("simulated worker exception")
    with claim_slot() as available:
        assert available is True


def test_task_trust_summary_is_account_scoped_and_contains_integrity(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import agent_api
    from agent_runtime import AgentRuntime

    runtime = AgentRuntime(tmp_path / "trust-summary.db")
    task = runtime.create_task(
        "Task trust summary", [{
            "step_id": "volume", "capability": "device.volume.set",
            "target_platform": "android", "title": "Set volume",
            "arguments": {"volume": 30}, "depends_on": [],
            "expected_outcome": "Volume set",
        }],
        origin_device_id="phone-a", owner_user_id="account-a",
    )
    actor = {"device_id": "phone-a", "user_id": "account-a", "platform": "android"}
    monkeypatch.setattr(agent_api, "runtime", runtime)
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: dict(actor))
    app = FastAPI()
    app.include_router(agent_api.router)
    client = TestClient(app)
    headers = {"Authorization": "Bearer paired-device"}

    response = client.get(f"/agent/tasks/{task['task_id']}/trust-summary", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body["ledger_integrity"]["valid"] is True
    assert body["task_id"] == task["task_id"]
    assert body["evidence_summary"][0]["execution_success"] is False

    actor["user_id"] = "account-b"
    denied = client.get(f"/agent/tasks/{task['task_id']}/trust-summary", headers=headers)
    assert denied.status_code == 403
