import sqlite3
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND_DIR))

import agent_runtime
from agent_runtime import AgentRuntime, AgentRuntimeError


def runtime(tmp_path):
    return AgentRuntime(tmp_path / "agent.sqlite3")


def step(capability="browser.search_products", platform="browser", **extra):
    return {
        "step_id": "search",
        "capability": capability,
        "target_platform": platform,
        "title": "Search for relevant products",
        "arguments": {"query": "body spray under 1000"},
        **extra,
    }


def test_low_risk_task_can_be_claimed_only_with_granted_capability(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Find a body spray", [step()])
    assert task["state"] == "planned"

    assert agent.claim_next_step(task["task_id"], "chrome-1", "browser", set()) is None
    claimed = agent.claim_next_step(task["task_id"], "chrome-1", "browser", {"browser.search_products"})
    assert claimed["state"] == "running"
    assert claimed["claimed_by"] == "chrome-1"


def test_external_action_waits_for_explicit_approval(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task(
        "Call my contact",
        [step("phone.call", "android", arguments={"number": "+910000000000"})],
    )
    assert task["state"] == "awaiting_approval"
    assert task["steps"][0]["state"] == "awaiting_approval"
    assert agent.claim_next_step(task["task_id"], "phone-1", "android", {"phone.call"}) is None

    approved = agent.approve_step(task["task_id"], "search")
    assert approved["state"] == "ready"
    assert approved["steps"][0]["approved_at"]


def test_device_cannot_claim_a_capability_for_another_platform(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Search", [step()])
    assert agent.claim_next_step(task["task_id"], "android-1", "android", {"browser.search_products"}) is None


def test_unknown_capability_and_wrong_platform_are_rejected(tmp_path):
    agent = runtime(tmp_path)
    with pytest.raises(AgentRuntimeError, match="Unsupported capability"):
        agent.create_task("Do anything", [step("system.run_shell", "desktop")])
    with pytest.raises(AgentRuntimeError, match="not available"):
        agent.create_task("Search", [step("browser.search_products", "android")])


def test_successful_executor_action_completes_even_when_outcome_unverified(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Native action", [step("device.volume.action", "desktop")])
    agent.claim_next_step(task["task_id"], "desktop-1", "desktop", {"device.volume.action"})

    result = agent.record_step_result(
        task["task_id"], "search", "desktop-1",
        success=True, verified=False,
        receipt={"confirmation": "Windows accepted the volume command", "verification_scope": "Adapter acceptance only"},
        claim_attempt=1,
    )
    assert result["state"] == "completed"
    assert result["steps"][0]["state"] == "completed"
    assert result["steps"][0]["receipt"]["execution_success"] is True
    assert result["steps"][0]["receipt"]["outcome_verified"] is False
    assert result["steps"][0]["receipt"]["verification_scope"] == "Adapter acceptance only"


def test_only_claiming_device_can_submit_execution_receipt(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Search", [step()])
    agent.claim_next_step(task["task_id"], "chrome-1", "browser", {"browser.search_products"})

    with pytest.raises(AgentRuntimeError, match="active execution claim"):
        agent.record_step_result(
            task["task_id"], "search", "android-1",
            success=True, verified=True, receipt={"status": "done"}, claim_attempt=1,
        )


def test_idempotency_key_prevents_duplicate_task_creation(tmp_path):
    agent = runtime(tmp_path)
    first = agent.create_task("Search", [step()], idempotency_key="request-123")
    second = agent.create_task("Search again", [step()], idempotency_key="request-123")
    assert first["task_id"] == second["task_id"]
    assert second["goal"] == "Search"


def test_task_survives_runtime_restart(tmp_path):
    first_runtime = runtime(tmp_path)
    task = first_runtime.create_task("Search", [step()])
    restarted_runtime = runtime(tmp_path)
    restored = restarted_runtime.get_task(task["task_id"])
    assert restored["goal"] == "Search"
    assert restored["steps"][0]["capability"] == "browser.search_products"


def test_verified_receipt_completes_task(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Search", [step()])
    agent.claim_next_step(task["task_id"], "chrome-1", "browser", {"browser.search_products"})
    result = agent.record_step_result(
        task["task_id"], "search", "chrome-1",
        success=True, verified=True,
        receipt={"status": "completed", "observed_result_count": 8},
        claim_attempt=1,
    )
    assert result["state"] == "completed"
    assert result["steps"][0]["receipt"]["status"] == "completed"
    assert result["steps"][0]["receipt"]["execution_success"] is True
    assert result["steps"][0]["receipt"]["outcome_verified"] is True


def test_stale_execution_claim_can_be_recovered_after_worker_crash(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Set phone volume", [step("device.volume.set", "android")])
    claimed = agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"})
    assert claimed["state"] == "running"

    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_steps SET claimed_at = ? WHERE task_id = ? AND step_id = ?",
            ("2000-01-01T00:00:00+00:00", task["task_id"], "search"),
        )

    available = agent.get_task(task["task_id"])["steps"][0]
    assert agent.is_claim_stale(available)
    recovered = agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"})
    assert recovered["state"] == "running"
    assert recovered["claimed_by"] == "phone-1"
    assert recovered["claimed_at"] != "2000-01-01T00:00:00+00:00"


def test_explicit_retry_is_bounded_for_allowlisted_idempotent_actions(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_runtime, "RETRY_BACKOFF_SECONDS", (0, 0))
    agent = runtime(tmp_path)
    task = agent.create_task("Set phone volume", [step("device.volume.set", "android")])

    first = agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"})
    assert first["attempt_count"] == 1
    assert first["max_attempts"] == 2
    retry = agent.record_step_result(
        task["task_id"], "search", "phone-1",
        success=False, verified=False, error="Temporary device service error.",
        receipt={"error_code": "device_busy"}, retryable=True, claim_attempt=1,
    )
    assert retry["state"] == "ready"
    assert retry["steps"][0]["state"] == "pending"
    assert retry["steps"][0]["attempt_count"] == 1

    second = agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"})
    assert second["attempt_count"] == 2
    final_failure = agent.record_step_result(
        task["task_id"], "search", "phone-1",
        success=False, verified=False, error="All bounded attempts failed.",
        receipt={"error_code": "device_busy"}, retryable=True, claim_attempt=2,
    )
    assert final_failure["state"] == "failed"
    assert final_failure["steps"][0]["state"] == "failed"
    assert final_failure["steps"][0]["attempt_count"] == 2

def test_retry_signal_cannot_repeat_non_idempotent_alarm_creation(tmp_path):
    agent = runtime(tmp_path)
    alarm = {
        "step_id": "alarm",
        "capability": "device.alarm.create",
        "target_platform": "android",
        "title": "Create alarm",
        "arguments": {"hour": 7, "minute": 30},
    }
    task = agent.create_task("Create alarm", [alarm])
    claimed = agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.alarm.create"})
    assert claimed["max_attempts"] == 1
    result = agent.record_step_result(
        task["task_id"], "alarm", "phone-1",
        success=False, verified=False, error="Uncertain whether alarm was created.",
        retryable=True, claim_attempt=1,
    )
    assert result["state"] == "failed"
    assert result["steps"][0]["attempt_count"] == 1


def test_retryable_failure_can_finish_on_verified_second_attempt(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_runtime, "RETRY_BACKOFF_SECONDS", (0, 0))
    agent = runtime(tmp_path)
    task = agent.create_task("Search products", [step()])
    agent.claim_next_step(task["task_id"], "chrome-1", "browser", {"browser.search_products"})
    pending = agent.record_step_result(
        task["task_id"], "search", "chrome-1",
        success=False, verified=False, error="Temporary network error.",
        receipt={"error_code": "network_timeout"}, retryable=True, claim_attempt=1,
    )
    assert pending["state"] == "ready"
    agent.claim_next_step(task["task_id"], "chrome-1", "browser", {"browser.search_products"})
    done = agent.record_step_result(
        task["task_id"], "search", "chrome-1",
        success=True, verified=True, receipt={"status": "completed", "result_count": 5}, claim_attempt=2,
    )
    assert done["state"] == "completed"
    assert done["steps"][0]["attempt_count"] == 2
    assert done["steps"][0]["error"] is None


@pytest.mark.parametrize("terminal_state", ["completed", "failed", "cancelled", "skipped"])
@pytest.mark.parametrize("operation", ["approve", "reject"])
def test_terminal_task_cannot_be_reopened_by_approval_operations(tmp_path, terminal_state, operation):
    agent = runtime(tmp_path)
    task = agent.create_task(
        "Call my contact",
        [step("phone.call", "android", arguments={"number": "+910000000000"})],
    )
    assert task["steps"][0]["state"] == "awaiting_approval"

    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_tasks SET state = ? WHERE task_id = ?",
            (terminal_state, task["task_id"]),
        )

    with pytest.raises(AgentRuntimeError, match="Terminal tasks"):
        if operation == "approve":
            agent.approve_step(task["task_id"], "search")
        else:
            agent.reject_step(task["task_id"], "search")

    unchanged = agent.get_task(task["task_id"])
    assert unchanged["state"] == terminal_state
    assert unchanged["steps"][0]["state"] == "awaiting_approval"


def test_task_expiry_invalidates_running_device_claim(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task(
        "Set phone volume",
        [step("device.volume.set", "android")],
    )
    claimed = agent.claim_next_step(
        task["task_id"], "phone-1", "android", {"device.volume.set"},
    )
    assert claimed["state"] == "running"
    assert claimed["claimed_by"] == "phone-1"

    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_tasks SET expires_at = ? WHERE task_id = ?",
            ("2000-01-01T00:00:00+00:00", task["task_id"]),
        )

    assert agent._expire_task_if_needed(task["task_id"]) is True
    expired = agent.get_task(task["task_id"])
    assert expired["state"] == "failed"
    assert expired["steps"][0]["state"] == "failed"
    assert expired["steps"][0]["claimed_by"] is None
    assert expired["steps"][0]["claimed_at"] is None


def test_recovered_claim_rejects_late_result_from_same_device_attempt(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Set phone volume", [step("device.volume.set", "android")])
    first = agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"})
    assert first["attempt_count"] == 1

    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_steps SET claimed_at = ? WHERE task_id = ? AND step_id = ?",
            ("2000-01-01T00:00:00+00:00", task["task_id"], "search"),
        )

    recovered = agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"})
    assert recovered["attempt_count"] == 2
    with pytest.raises(AgentRuntimeError, match="claim was replaced"):
        agent.record_step_result(
            task["task_id"], "search", "phone-1",
            success=True, verified=True,
            receipt={"confirmation": "old worker result"},
            claim_attempt=first["attempt_count"],
        )

    completed = agent.record_step_result(
        task["task_id"], "search", "phone-1",
        success=True, verified=True,
        receipt={"confirmation": "current worker result"},
        claim_attempt=recovered["attempt_count"],
    )
    assert completed["state"] == "completed"
    assert completed["steps"][0]["receipt"]["confirmation"] == "current worker result"


def test_skipped_parent_task_cannot_be_claimed_or_accept_late_results(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Set phone volume", [step("device.volume.set", "android")])
    claimed = agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"})
    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_tasks SET state = 'skipped' WHERE task_id = ?",
            (task["task_id"],),
        )

    assert agent.claim_next_step(task["task_id"], "phone-2", "android", {"device.volume.set"}) is None
    with pytest.raises(AgentRuntimeError, match="Terminal tasks"):
        agent.record_step_result(
            task["task_id"], "search", "phone-1",
            success=True, verified=True,
            receipt={"confirmation": "late result"},
            claim_attempt=claimed["attempt_count"],
        )

 
def test_cancelled_step_is_not_reported_as_remaining_work(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Cancel this work", [step()])
    with sqlite3.connect(agent.database_path) as db:
        db.execute("UPDATE agent_steps SET state = 'cancelled' WHERE task_id = ?", (task["task_id"],))
    snapshot = agent.get_task(task["task_id"])
    assert snapshot["steps"][0]["state"] == "cancelled"
    assert snapshot["progress"]["remaining"] == 0
    assert snapshot["summary"]["remaining"] == 0

 
def test_cancelled_step_is_never_selected_when_later_step_is_runnable(tmp_path):
    agent = runtime(tmp_path)
    first = step()
    second = step()
    second["step_id"] = "second"
    second["title"] = "Run the next search"
    second["depends_on"] = []  # Explicitly independent of the cancelled first step.
    task = agent.create_task("Run two independent steps", [first, second])
    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_steps SET state = 'cancelled' WHERE task_id = ? AND step_id = ?",
            (task["task_id"], "search"),
        )
        db.execute(
            "UPDATE agent_steps SET state = 'ready' WHERE task_id = ? AND step_id = ?",
            (task["task_id"], "second"),
        )
    claimed = agent.claim_next_step(
        task["task_id"], "chrome-1", "browser", {"browser.search_products"},
    )
    assert claimed["step_id"] == "second"
    assert claimed["attempt_count"] == 1


@pytest.mark.parametrize("operation", ["cancel", "expire"])
def test_skipped_task_remains_terminal_after_cancel_and_expiry(tmp_path, operation):
    agent = runtime(tmp_path)
    task = agent.create_task("Preserve a skipped task", [step()])
    with sqlite3.connect(agent.database_path) as db:
        if operation == "expire":
            db.execute(
                "UPDATE agent_tasks SET state = 'skipped', expires_at = ? WHERE task_id = ?",
                ("2000-01-01T00:00:00+00:00", task["task_id"]),
            )
        else:
            db.execute(
                "UPDATE agent_tasks SET state = 'skipped' WHERE task_id = ?",
                (task["task_id"],),
            )

    if operation == "expire":
        assert agent._expire_task_if_needed(task["task_id"]) is False
    else:
        cancelled = agent.cancel_task(task["task_id"])
        assert cancelled["state"] == "skipped"
        assert cancelled["error"] is None

    with sqlite3.connect(agent.database_path) as db:
        state = db.execute(
            "SELECT state FROM agent_tasks WHERE task_id = ?", (task["task_id"],)
        ).fetchone()[0]
    assert state == "skipped"


def test_skipped_task_summary_reports_skipped_outcome(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Skip this task", [step()])
    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_tasks SET state = 'skipped' WHERE task_id = ?",
            (task["task_id"],),
        )
        db.execute(
            "UPDATE agent_steps SET state = 'skipped' WHERE task_id = ?",
            (task["task_id"],),
        )

    snapshot = agent.get_task(task["task_id"])
    assert snapshot["state"] == "skipped"
    assert snapshot["summary"]["outcome"] == "skipped"
    assert snapshot["progress"]["remaining"] == 0


def test_skipped_is_a_supported_terminal_task_state():
    assert "skipped" in agent_runtime.TASK_STATES


def test_live_device_claim_can_be_renewed_without_changing_attempt(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Set phone volume", [step("device.volume.set", "android")])
    claimed = agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"})
    renewed = agent.renew_step_claim(task["task_id"], "search", "phone-1", claimed["attempt_count"])
    assert renewed["claim_attempt"] == claimed["attempt_count"] == 1
    assert renewed["claimed_by"] == "phone-1"
    assert renewed["lease_seconds"] == agent_runtime.CLAIM_LEASE_SECONDS


@pytest.mark.parametrize("device_id,attempt", [("other-phone", 1), ("phone-1", 2)])
def test_claim_renewal_rejects_wrong_device_or_replaced_attempt(tmp_path, device_id, attempt):
    agent = runtime(tmp_path)
    task = agent.create_task("Set phone volume", [step("device.volume.set", "android")])
    agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"})
    with pytest.raises(AgentRuntimeError, match="claim was replaced"):
        agent.renew_step_claim(task["task_id"], "search", device_id, attempt)


def test_expired_claim_cannot_be_revived_by_renewal(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Set phone volume", [step("device.volume.set", "android")])
    claimed = agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"})
    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_steps SET claimed_at = ? WHERE task_id = ? AND step_id = ?",
            ("2000-01-01T00:00:00+00:00", task["task_id"], "search"),
        )
    with pytest.raises(AgentRuntimeError, match="expired"):
        agent.renew_step_claim(task["task_id"], "search", "phone-1", claimed["attempt_count"])


def test_paused_task_cannot_renew_an_existing_device_claim(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Set phone volume", [step("device.volume.set", "android")])
    claimed = agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"})
    with sqlite3.connect(agent.database_path) as db:
        db.execute("UPDATE agent_tasks SET state = 'paused' WHERE task_id = ?", (task["task_id"],))
    with pytest.raises(AgentRuntimeError, match="Only running tasks"):
        agent.renew_step_claim(task["task_id"], "search", "phone-1", claimed["attempt_count"])


def test_revoked_device_cannot_renew_claim_even_after_prior_authentication(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Set phone volume", [step("device.volume.set", "android")])
    claimed = agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"})
    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "CREATE TABLE paired_devices (device_id TEXT PRIMARY KEY, revoked_at TEXT)"
        )
        db.execute(
            "INSERT INTO paired_devices (device_id, revoked_at) VALUES (?, ?)",
            ("phone-1", "2026-12-19T00:00:00+00:00"),
        )
    with pytest.raises(AgentRuntimeError, match="Revoked devices"):
        agent.renew_step_claim(
            task["task_id"], "search", "phone-1", claimed["attempt_count"]
        )


def test_completed_task_cannot_renew_a_device_claim(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Set phone volume", [step("device.volume.set", "android")])
    claimed = agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"})
    agent.record_step_result(
        task["task_id"], "search", "phone-1", success=True, verified=True,
        receipt={"confirmation": "done"}, claim_attempt=claimed["attempt_count"],
    )
    with pytest.raises(AgentRuntimeError, match="Only running tasks"):
        agent.renew_step_claim(task["task_id"], "search", "phone-1", claimed["attempt_count"])


@pytest.mark.parametrize("operation", ["cancel", "expire"])
def test_unverified_step_is_terminalized_and_audited_on_cancel_or_expiry(tmp_path, operation):
    from datetime import datetime, timezone

    agent = runtime(tmp_path)
    task = agent.create_task(
        "Open a page and verify its final state",
        [step(verification_required=True, expected_outcome="The requested page is visible.")],
    )
    claim = agent.claim_next_step(
        task["task_id"], "chrome-1", "browser", {"browser.search_products"},
    )
    assert claim["attempt_count"] == 1
    waiting = agent.record_step_result(
        task["task_id"], "search", "chrome-1",
        success=True, verified=False,
        receipt={"confirmation": "The browser accepted the action."},
        claim_attempt=claim["attempt_count"],
    )
    assert waiting["steps"][0]["state"] == "awaiting_verification"

    if operation == "cancel":
        snapshot = agent.cancel_task(task["task_id"])
        expected_task_state = "cancelled"
        expected_audit_outcome = "cancelled_unverified"
    else:
        with sqlite3.connect(agent.database_path) as db:
            db.execute(
                "UPDATE agent_tasks SET expires_at = ? WHERE task_id = ?",
                ("2000-01-01T00:00:00+00:00", task["task_id"]),
            )
        assert agent._expire_task_if_needed(task["task_id"]) is True
        snapshot = agent.get_task(task["task_id"])
        expected_task_state = "failed"
        expected_audit_outcome = "expired_unverified"

    assert snapshot["state"] == expected_task_state
    assert snapshot["steps"][0]["state"] == "failed"
    assert "external result may be unknown" in snapshot["steps"][0]["error"]
    assert snapshot["progress"]["remaining"] == 0
    assert snapshot["summary"]["remaining"] == 0

    events = agent.list_audit_events(task["task_id"], limit=100)["events"]
    abandoned = [event for event in events if event["event_type"] == "step_verification_abandoned"]
    assert len(abandoned) == 1
    assert abandoned[0]["metadata"]["outcome"] == expected_audit_outcome
    assert agent.verify_audit_chain(task["task_id"])["valid"] is True

    with pytest.raises(AgentRuntimeError, match="Terminal tasks cannot accept verification evidence"):
        agent.record_step_verification(
            task["task_id"], "search", "chrome-1",
            {
                "method": "screen.verify_text",
                "evidence": "The page appears visible.",
                "observed_at": datetime.now(timezone.utc).isoformat(),
            },
        )


def test_failed_execution_cannot_claim_a_verified_outcome(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Search", [step()])
    claim = agent.claim_next_step(
        task["task_id"], "chrome-1", "browser", {"browser.search_products"},
    )

    result = agent.record_step_result(
        task["task_id"], "search", "chrome-1",
        success=False, verified=True,
        receipt={"error": "The browser action failed."},
        error="The browser action failed.",
        claim_attempt=claim["attempt_count"],
    )

    assert result["state"] == "failed"
    assert result["steps"][0]["receipt"]["execution_success"] is False
    assert result["steps"][0]["receipt"]["outcome_verified"] is False


def _revoke_runtime_test_device(agent, device_id):
    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS paired_devices (device_id TEXT PRIMARY KEY, revoked_at TEXT)"
        )
        db.execute(
            "INSERT OR REPLACE INTO paired_devices (device_id, revoked_at) VALUES (?, ?)",
            (device_id, "2026-12-19T00:00:00+00:00"),
        )


def test_expired_execution_claim_cannot_submit_a_late_result(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Set phone volume", [step("device.volume.set", "android")])
    claim = agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"})
    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_steps SET claimed_at = ? WHERE task_id = ? AND step_id = ?",
            ("2000-01-01T00:00:00+00:00", task["task_id"], "search"),
        )

    with pytest.raises(AgentRuntimeError, match="claim has expired"):
        agent.record_step_result(
            task["task_id"], "search", "phone-1",
            success=True, verified=True, receipt={"confirmation": "late"},
            claim_attempt=claim["attempt_count"],
        )
    assert agent.get_step(task["task_id"], "search")["state"] == "running"


def test_expired_execution_claim_cannot_submit_late_verification(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task(
        "Open a page and verify it",
        [step(verification_required=True, expected_outcome="The page is visible.")],
    )
    claim = agent.claim_next_step(task["task_id"], "chrome-1", "browser", {"browser.search_products"})
    agent.record_step_result(
        task["task_id"], "search", "chrome-1",
        success=True, verified=False, receipt={"confirmation": "action accepted"},
        claim_attempt=claim["attempt_count"],
    )
    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_steps SET claimed_at = ? WHERE task_id = ? AND step_id = ?",
            ("2000-01-01T00:00:00+00:00", task["task_id"], "search"),
        )

    from datetime import datetime, timezone
    with pytest.raises(AgentRuntimeError, match="claim has expired"):
        agent.record_step_verification(
            task["task_id"], "search", "chrome-1",
            {
                "method": "screen.verify_text",
                "evidence": "The page is visible.",
                "observed_at": datetime.now(timezone.utc).isoformat(),
            },
        )
    assert agent.get_step(task["task_id"], "search")["state"] == "awaiting_verification"


@pytest.mark.parametrize("operation", ["result", "verification"])
def test_revoked_device_cannot_submit_result_or_verification(tmp_path, operation):
    agent = runtime(tmp_path)
    task = agent.create_task(
        "Open a page and verify it",
        [step(verification_required=True, expected_outcome="The page is visible.")],
    )
    claim = agent.claim_next_step(task["task_id"], "chrome-1", "browser", {"browser.search_products"})
    if operation == "verification":
        agent.record_step_result(
            task["task_id"], "search", "chrome-1",
            success=True, verified=False, receipt={"confirmation": "action accepted"},
            claim_attempt=claim["attempt_count"],
        )
    _revoke_runtime_test_device(agent, "chrome-1")

    from datetime import datetime, timezone
    with pytest.raises(AgentRuntimeError, match="[Rr]evoked"):
        if operation == "result":
            agent.record_step_result(
                task["task_id"], "search", "chrome-1",
                success=True, verified=False, receipt={"confirmation": "action accepted"},
                claim_attempt=claim["attempt_count"],
            )
        else:
            agent.record_step_verification(
                task["task_id"], "search", "chrome-1",
                {
                    "method": "screen.verify_text",
                    "evidence": "The page is visible.",
                    "observed_at": datetime.now(timezone.utc).isoformat(),
                },
            )
