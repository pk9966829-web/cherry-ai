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
