"""Deterministic end-to-end acceptance tests for CHERRY AI's real agent runtime.

All executor behavior in this module is synthetic and local. No browser, email,
phone, desktop, Android device, model provider, or external connector is invoked.
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from agent_runtime import AgentRuntime, AgentRuntimeError


def _runtime(tmp_path: Path) -> AgentRuntime:
    return AgentRuntime(tmp_path / "acceptance-agent.sqlite3")


def _synthetic_executor(capability: str, arguments: dict) -> dict:
    """A deliberately inert adapter standing in for the external action boundary."""
    if capability == "browser.search_products":
        assert arguments == {"query": "test item"}
        return {"status": "fixture_results", "result_count": 2}
    if capability == "email.send":
        # The test only validates the runtime receipt contract; it never sends email.
        assert arguments["to"] == "synthetic@example.invalid"
        return {"status": "synthetic_message_prepared", "sent": False}
    raise AssertionError(f"Acceptance test must not execute {capability!r}")


def test_end_to_end_plan_approval_execution_verification_and_audit(tmp_path):
    runtime = _runtime(tmp_path)
    task = runtime.create_task(
        "Find a test item, then prepare an email summary",
        [
            {
                "step_id": "search",
                "capability": "browser.search_products",
                "target_platform": "browser",
                "title": "Search the synthetic catalogue",
                "arguments": {"query": "test item"},
                "depends_on": [],
                "verification_required": True,
                "expected_outcome": "Two synthetic catalogue results are visible",
            },
            {
                "step_id": "prepare-email",
                "capability": "email.send",
                "target_platform": "desktop",
                "title": "Prepare the reviewed summary",
                "arguments": {
                    "to": "synthetic@example.invalid",
                    "subject": "Synthetic acceptance result",
                    "body": "Two fixture results were found.",
                },
                "depends_on": ["search"],
            },
        ],
        origin_device_id="acceptance-owner",
        idempotency_key="acceptance-e2e-001",
        owner_user_id="synthetic-user",
    )
    assert task["state"] == "awaiting_approval"
    assert task["steps"][0]["state"] == "pending"
    assert task["steps"][1]["state"] == "awaiting_approval"

    # High-risk email cannot be claimed before explicit owner approval, even
    # when a worker advertises the capability.
    assert runtime.claim_next_step(
        task["task_id"], "desktop-worker", "desktop", {"email.send"}
    ) is None

    # The first step can be claimed only by a browser worker with the grant.
    assert runtime.claim_next_step(
        task["task_id"], "browser-worker", "browser", set()
    ) is None
    claimed = runtime.claim_next_step(
        task["task_id"], "browser-worker", "browser", {"browser.search_products"}
    )
    assert claimed["step_id"] == "search"
    assert claimed["state"] == "running"

    # Execute only against the inert fixture adapter.
    search_receipt = _synthetic_executor(
        claimed["capability"], claimed["arguments"]
    )
    waiting = runtime.record_step_result(
        task["task_id"], "search", "browser-worker",
        success=True, verified=False, receipt=search_receipt,
        claim_attempt=claimed["attempt_count"],
    )
    assert waiting["steps"][0]["state"] == "awaiting_verification"
    assert waiting["state"] == "awaiting_verification"

    verified = runtime.record_step_verification(
        task["task_id"], "search", "browser-worker",
        {
            "method": "screen.verify_text",
            "evidence": "Synthetic fixture displayed exactly two results.",
            "observed_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    assert verified["steps"][0]["state"] == "completed"
    assert verified["steps"][0]["receipt"]["outcome_verified"] is True
    assert verified["steps"][1]["state"] == "awaiting_approval"

    # Dependency completion now permits approval of the irreversible action.
    approved = runtime.approve_step(task["task_id"], "prepare-email")
    assert approved["steps"][1]["state"] == "ready"
    email_claim = runtime.claim_next_step(
        task["task_id"], "desktop-worker", "desktop", {"email.send"}
    )
    assert email_claim["step_id"] == "prepare-email"
    email_receipt = _synthetic_executor(
        email_claim["capability"], email_claim["arguments"]
    )
    completed = runtime.record_step_result(
        task["task_id"], "prepare-email", "desktop-worker",
        success=True, verified=True, receipt=email_receipt,
        claim_attempt=email_claim["attempt_count"],
    )

    assert completed["state"] == "completed"
    assert [item["state"] for item in completed["steps"]] == ["completed", "completed"]
    assert completed["steps"][1]["receipt"]["execution_success"] is True
    assert completed["steps"][1]["receipt"]["outcome_verified"] is True
    assert email_receipt["sent"] is False  # No real email was sent.

    audit = runtime.verify_audit_chain(task["task_id"])
    assert audit["valid"] is True
    assert audit["event_count"] >= 8
    event_types = {
        event["event_type"]
        for event in runtime.list_audit_events(task["task_id"], limit=100)["events"]
    }
    assert {
        "task_created", "step_approved", "step_outcome_verified", "task_completed"
    } <= event_types

    # Persistence is part of the acceptance path, not just an in-memory mock.
    restarted = AgentRuntime(runtime.database_path)
    restored = restarted.get_task(task["task_id"])
    assert restored["state"] == "completed"
    assert restarted.verify_audit_chain(task["task_id"])["valid"] is True


def test_acceptance_path_fails_closed_for_unapproved_or_wrong_worker(tmp_path):
    runtime = _runtime(tmp_path)
    task = runtime.create_task(
        "Prepare a synthetic email",
        [{
            "step_id": "email",
            "capability": "email.send",
            "target_platform": "desktop",
            "title": "Prepare synthetic email",
            "arguments": {"to": "synthetic@example.invalid"},
        }],
    )
    assert task["state"] == "awaiting_approval"
    assert runtime.claim_next_step(
        task["task_id"], "desktop-worker", "desktop", {"email.send"}
    ) is None

    with __import__("pytest").raises(AgentRuntimeError):
        runtime.record_step_result(
            task["task_id"], "email", "unclaimed-worker",
            success=True, verified=True, receipt={"sent": False},
        )
    assert runtime.get_task(task["task_id"])["steps"][0]["state"] == "awaiting_approval"


def test_acceptance_runtime_rejects_unregistered_shell_capability(tmp_path):
    runtime = _runtime(tmp_path)
    with __import__("pytest").raises(AgentRuntimeError, match="Unsupported capability"):
        runtime.create_task(
            "Attempt an arbitrary command",
            [{
                "step_id": "unsafe",
                "capability": "system.run_shell",
                "target_platform": "desktop",
                "title": "Run arbitrary shell",
                "arguments": {"command": "echo unsafe"},
            }],
        )



def test_agent_http_api_to_paired_browser_worker_and_account_scoped_trust_summary(
    monkeypatch, tmp_path
):
    """Exercise the authenticated FastAPI boundary and durable runtime together."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import agent_api

    monkeypatch.setenv("VOSI_MULTI_TENANT", "true")
    agent_api.runtime = AgentRuntime(tmp_path / "api-acceptance.sqlite3")
    app = FastAPI()
    app.include_router(agent_api.router)
    client = TestClient(app)

    devices = {
        "phone-token": {
            "device_id": "acceptance-origin-phone",
            "user_id": "synthetic-account-a",
            "platform": "android",
            "capabilities": ["agent.task.request"],
        },
        "browser-token": {
            "device_id": "acceptance-browser-worker",
            "user_id": "synthetic-account-a",
            "platform": "browser",
            "capabilities": ["browser.search_products", "screen.verify_text"],
        },
        "other-account-token": {
            "device_id": "other-account-browser",
            "user_id": "synthetic-account-b",
            "platform": "browser",
            "capabilities": ["browser.search_products", "screen.verify_text"],
        },
    }

    def authenticate(authorization):
        token = (authorization or "").removeprefix("Bearer ").strip()
        device = devices.get(token)
        if device is None:
            from fastapi import HTTPException
            raise HTTPException(status_code=401, detail="Invalid synthetic device token.")
        return dict(device)

    monkeypatch.setattr(agent_api, "_authorize_device", authenticate)
    phone = {"Authorization": "Bearer phone-token"}
    browser = {"Authorization": "Bearer browser-token"}
    other = {"Authorization": "Bearer other-account-token"}

    requested = client.post(
        "/agent/tasks/request",
        headers=phone,
        json={
            "goal": "Search a synthetic catalogue and verify the result",
            "idempotency_key": "http-e2e-browser-001",
            "steps": [{
                "step_id": "catalogue-search",
                "capability": "browser.search_products",
                "target_platform": "browser",
                "title": "Search the inert catalogue fixture",
                "arguments": {"query": "acceptance fixture"},
                "verification_required": True,
                "expected_outcome": "Two synthetic catalogue entries are returned.",
            }],
        },
    )
    assert requested.status_code == 200, requested.text
    task_id = requested.json()["task"]["task_id"]
    assert requested.json()["task"]["owner_user_id"] == "synthetic-account-a"

    # Account B cannot see or claim account A's queued browser task.
    assert client.get("/agent/tasks/available", headers=other).json()["tasks"] == []
    denied_claim = client.post(f"/agent/tasks/{task_id}/claim", headers=other)
    assert denied_claim.status_code == 403

    available = client.get("/agent/tasks/available", headers=browser)
    assert available.status_code == 200
    assert [item["task_id"] for item in available.json()["tasks"]] == [task_id]

    claim = client.post(f"/agent/tasks/{task_id}/claim", headers=browser)
    assert claim.status_code == 200
    step = claim.json()["step"]
    assert step["step_id"] == "catalogue-search"
    assert step["capability"] == "browser.search_products"

    # Inert browser fixture: no browser process or network request is started.
    result = client.post(
        f"/agent/tasks/{task_id}/steps/catalogue-search/result",
        headers=browser,
        json={
            "claim_attempt": step["attempt_count"],
            "success": True,
            "verified": False,
            "receipt": {
                "fixture": "synthetic-catalogue-v1",
                "result_count": 2,
                "external_action_performed": False,
            },
        },
    )
    assert result.status_code == 200, result.text
    assert result.json()["task"]["state"] == "awaiting_verification"

    verified = client.post(
        f"/agent/tasks/{task_id}/steps/catalogue-search/verify",
        headers=browser,
        json={
            "method": "screen.verify_text",
            "evidence": "Synthetic fixture returned exactly two catalogue entries.",
            "observed_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    assert verified.status_code == 200, verified.text
    assert verified.json()["task"]["state"] == "completed"

    origin_updates = client.get("/agent/tasks/updates", headers=phone)
    assert origin_updates.status_code == 200
    update = next(item for item in origin_updates.json()["updates"] if item["task_id"] == task_id)
    assert update["state"] == "completed"

    trust = client.get(f"/agent/tasks/{task_id}/trust-summary", headers=phone)
    assert trust.status_code == 200
    summary = trust.json()
    assert summary["ledger_integrity"]["valid"] is True
    assert summary["evidence_summary"] == [{
        "step_id": "catalogue-search",
        "execution_success": True,
        "outcome_verified": True,
        "verification_method": "screen.verify_text",
        "verified_at": summary["evidence_summary"][0]["verified_at"],
        "receipt_present": True,
    }]
    assert summary["approval_history"] == []

    # Private trust metadata remains account-scoped.
    cross_account = client.get(f"/agent/tasks/{task_id}/trust-summary", headers=other)
    assert cross_account.status_code == 403


def test_specialist_delegation_is_authenticated_bounded_and_never_executes_proposals(
    monkeypatch, tmp_path
):
    """Exercise specialist HTTP delegation without granting the specialist device authority."""
    from datetime import timedelta

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import agent_api
    from specialist_work_orders import SpecialistWorkOrderStore

    monkeypatch.setenv("VOSI_AGENT_TOKEN", "synthetic-parent-token")
    monkeypatch.setenv("VOSI_SPECIALIST_TOKEN_SOFTWARE_ENGINEER", "synthetic-specialist-token")
    database = tmp_path / "specialist-e2e.sqlite3"
    agent_api.runtime = AgentRuntime(database)
    agent_api.specialist_work_orders = SpecialistWorkOrderStore(str(database))
    app = FastAPI()
    app.include_router(agent_api.router)
    client = TestClient(app)
    parent_headers = {"Authorization": "Bearer synthetic-parent-token"}
    specialist_headers = {"Authorization": "Bearer synthetic-specialist-token"}

    task = agent_api.runtime.create_task(
        "Review a safe volume adjustment",
        [{
            "step_id": "set-volume",
            "capability": "device.volume.set",
            "target_platform": "desktop",
            "title": "Set desktop volume",
            "arguments": {"volume": 25},
        }],
        owner_user_id="synthetic-owner",
        origin_device_id="synthetic-origin",
    )
    expires_at = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    create_payload = {
        "specialist": "software_engineer",
        "requested_capabilities": ["device.volume.set"],
        "deliverables": ["test report"],
        "expires_at": expires_at,
        "max_steps": 1,
        "max_attempts": 1,
    }

    rejected_parent_auth = client.post(
        f"/agent/tasks/{task['task_id']}/specialist-work-orders",
        headers={"Authorization": "Bearer wrong-token"},
        json=create_payload,
    )
    assert rejected_parent_auth.status_code == 401

    assigned = client.post(
        f"/agent/tasks/{task['task_id']}/specialist-work-orders",
        headers=parent_headers,
        json=create_payload,
    )
    assert assigned.status_code == 200, assigned.text
    order = assigned.json()["work_order"]
    assert order["status"] == "assigned"
    assert order["execution_policy"] == "propose-through-agent-runtime-only"

    # A parent API token cannot impersonate a role-specific specialist worker.
    denied_claim = client.post(
        f"/agent/specialist-work-orders/{order['work_order_id']}/claim",
        headers=parent_headers,
        json={"specialist": "software_engineer", "worker_id": "forged-worker", "lease_seconds": 30},
    )
    assert denied_claim.status_code == 401

    # The role-specific worker claims a bounded lease and submits a proposal.
    claim = client.post(
        f"/agent/specialist-work-orders/{order['work_order_id']}/claim",
        headers=specialist_headers,
        json={"specialist": "software_engineer", "worker_id": "synthetic-worker", "lease_seconds": 30},
    )
    assert claim.status_code == 200, claim.text
    assert claim.json()["work_order"]["attempts"] == 1

    submitted = client.post(
        f"/agent/specialist-work-orders/{order['work_order_id']}/result",
        headers=specialist_headers,
        json={
            "worker_id": "synthetic-worker",
            "result": {
                "work_order_id": order["work_order_id"],
                "task_id": task["task_id"],
                "account_id": "synthetic-owner",
                "attempt": 1,
                "status": "completed",
                "summary": "Reviewed the requested volume adjustment.",
                "deliverables": {"test report": "Proposal only; no device action executed."},
                "proposed_actions": [{
                    "capability": "device.volume.set",
                    "target_platform": "desktop",
                    "arguments": {"volume": 25},
                }],
            },
        },
    )
    assert submitted.status_code == 200, submitted.text
    stored_result = submitted.json()["work_order"]["result"]
    duplicate_result = client.post(
        f"/agent/specialist-work-orders/{order['work_order_id']}/result",
        headers=specialist_headers,
        json={
            "worker_id": "synthetic-worker",
            "result": {
                "work_order_id": order["work_order_id"],
                "task_id": task["task_id"],
                "account_id": "synthetic-owner",
                "attempt": 1,
                "status": "failed",
                "summary": "Conflicting late result must not replace the accepted result.",
                "deliverables": {},
                "proposed_actions": [],
            },
        },
    )
    assert duplicate_result.status_code == 409
    assert stored_result["proposed_actions_untrusted"] is True
    assert stored_result["execution_authority"] == "none"
    assert stored_result["requires_parent_runtime_revalidation"] is True

    review_response = client.get(
        f"/agent/tasks/{task['task_id']}/specialist-review",
        headers=parent_headers,
    )
    assert review_response.status_code == 200, review_response.text
    review = review_response.json()["review"]
    assert review["review_status"] == "ready_for_parent_review"
    assert review["parent_decision_required"] is True
    assert review["execution_authority"] == "none"
    assert review["proposed_actions"][0]["execution_authority"] == "none"

    # Delegated proposals do not mutate, approve, claim, or execute parent steps.
    unchanged = agent_api.runtime.get_task(task["task_id"])
    assert unchanged["state"] == task["state"]
    assert unchanged["steps"][0]["state"] == "pending"
    assert unchanged["steps"][0].get("receipt") is None
    assert agent_api.runtime.verify_audit_chain(task["task_id"])["valid"] is True

    # Parent cancellation invalidates an active specialist lease and any late result.
    cancelled_parent = agent_api.runtime.create_task(
        "A second synthetic task that will be cancelled",
        [{
            "step_id": "cancelled-volume",
            "capability": "device.volume.set",
            "target_platform": "desktop",
            "title": "Synthetic volume task",
            "arguments": {"volume": 30},
        }],
        owner_user_id="synthetic-owner",
        origin_device_id="synthetic-origin",
    )
    cancelled_payload = {**create_payload, "max_attempts": 2}
    cancelled_order_response = client.post(
        f"/agent/tasks/{cancelled_parent['task_id']}/specialist-work-orders",
        headers=parent_headers,
        json=cancelled_payload,
    )
    assert cancelled_order_response.status_code == 200, cancelled_order_response.text
    cancelled_order = cancelled_order_response.json()["work_order"]
    active_claim = client.post(
        f"/agent/specialist-work-orders/{cancelled_order['work_order_id']}/claim",
        headers=specialist_headers,
        json={"specialist": "software_engineer", "worker_id": "late-worker", "lease_seconds": 30},
    )
    assert active_claim.status_code == 200, active_claim.text
    cancel_response = client.post(
        f"/agent/tasks/{cancelled_parent['task_id']}/cancel",
        headers=parent_headers,
    )
    assert cancel_response.status_code == 200, cancel_response.text
    late_result = client.post(
        f"/agent/specialist-work-orders/{cancelled_order['work_order_id']}/result",
        headers=specialist_headers,
        json={
            "worker_id": "late-worker",
            "result": {
                "work_order_id": cancelled_order["work_order_id"],
                "task_id": cancelled_parent["task_id"],
                "account_id": "synthetic-owner",
                "attempt": 1,
                "status": "completed",
                "summary": "This late result must be rejected.",
                "deliverables": {"test report": "Must not be accepted."},
                "proposed_actions": [],
            },
        },
    )
    assert late_result.status_code == 409
    cancelled_review = client.get(
        f"/agent/tasks/{cancelled_parent['task_id']}/specialist-review",
        headers=parent_headers,
    )
    assert cancelled_review.status_code == 200
    assert cancelled_review.json()["review"]["review_status"] == "cancelled"
    assert cancelled_review.json()["review"]["counts"]["cancelled"] == 1
    assert agent_api.runtime.get_task(cancelled_parent["task_id"])["steps"][0]["state"] != "completed"
    assert agent_api.runtime.verify_audit_chain(cancelled_parent["task_id"])["valid"] is True

def test_specialist_expired_lease_recovery_rejects_stale_worker_generation(tmp_path):
    """Reclaim a timed-out proposal once, reject its old worker, then accept the new generation."""
    import pytest
    from datetime import timedelta

    from specialist_work_orders import (
        SpecialistWorkOrderStore, WorkOrderValidationError, create_work_order,
    )

    runtime = _runtime(tmp_path)
    task = runtime.create_task(
        "Recover a synthetic specialist proposal after worker timeout",
        [{
            "step_id": "volume",
            "capability": "device.volume.set",
            "target_platform": "desktop",
            "title": "Synthetic volume task",
            "arguments": {"volume": 20},
        }],
        origin_device_id="lease-recovery-owner",
        owner_user_id="lease-recovery-account",
    )
    store = SpecialistWorkOrderStore(str(tmp_path / "acceptance-agent.sqlite3"))
    now = datetime.now(timezone.utc)
    order = create_work_order(
        task,
        specialist="software_engineer",
        requested_capabilities=["device.volume.set"],
        deliverables=["recovery report"],
        expires_at=(now + timedelta(minutes=10)).isoformat(),
        max_attempts=2,
        now=now,
    )
    store.assign(order, task=task, now=now)
    first_claim = store.claim(
        order["work_order_id"], specialist="software_engineer",
        worker_id="lease-worker-one", task=task, lease_seconds=30, now=now,
    )
    assert first_claim["attempts"] == 1

    recovered = store.recover_expired_claims(
        task["task_id"], account_id="lease-recovery-account",
        now=now + timedelta(seconds=31),
    )
    assert recovered == {"requeued": 1, "exhausted": 0}

    second_claim = store.claim(
        order["work_order_id"], specialist="software_engineer",
        worker_id="lease-worker-two", task=task, lease_seconds=30,
        now=now + timedelta(seconds=32),
    )
    assert second_claim["attempts"] == 2
    stale_result = {
        "work_order_id": order["work_order_id"],
        "task_id": task["task_id"],
        "account_id": "lease-recovery-account",
        "attempt": 1,
        "status": "completed",
        "summary": "Stale first-generation proposal.",
        "deliverables": {"recovery report": "Stale output."},
        "proposed_actions": [],
    }
    with pytest.raises(WorkOrderValidationError, match="active worker"):
        store.submit_result(
            order["work_order_id"], worker_id="lease-worker-one",
            result=stale_result, task=task, now=now + timedelta(seconds=33),
        )

    accepted_result = {
        **stale_result,
        "attempt": 2,
        "summary": "Second-generation proposal accepted for parent review.",
        "deliverables": {"recovery report": "Recovered after one expired lease."},
    }
    submitted = store.submit_result(
        order["work_order_id"], worker_id="lease-worker-two",
        result=accepted_result, task=task, now=now + timedelta(seconds=34),
    )
    assert submitted["status"] == "completed"
    assert submitted["result"]["execution_authority"] == "none"
    assert store.list_for_task(task["task_id"], account_id="lease-recovery-account")[0]["attempts"] == 2
