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
            success=True, verified=True, receipt={"status": "done"},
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


def test_verification_method_must_support_the_target_platform(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task(
        "Set Android volume",
        [step("device.volume.set", "android", verification_required=True, expected_outcome="Android volume reflects the requested level")],
    )
    claimed = agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"})
    agent.record_step_result(
        task["task_id"], "search", "phone-1",
        success=True, verified=False,
        receipt={"status": "volume command accepted"},
    )

    with pytest.raises(AgentRuntimeError, match="not supported for the step target platform"):
        agent.record_step_verification(
            task["task_id"], "search", "phone-1", claimed["claim_id"],
            {
                "method": "screen.verify_text",
                "evidence": "Observed expected text",
                "observed_at": agent_runtime._now(),
            },
        )

def test_expired_claim_cannot_submit_outcome_verification(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task(
        "Verify desktop app state",
        [step("device.volume.action", "desktop", verification_required=True, expected_outcome="Desktop volume reflects the requested setting")],
    )
    claimed = agent.claim_next_step(task["task_id"], "desktop-1", "desktop", {"device.volume.action"})
    agent.record_step_result(
        task["task_id"], "search", "desktop-1",
        success=True, verified=False, receipt={"status": "command accepted"},
    )
    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_steps SET claimed_at = ? WHERE task_id = ? AND step_id = ?",
            ("2000-01-01T00:00:00+00:00", task["task_id"], "search"),
        )

    with pytest.raises(AgentRuntimeError, match="verification claim has expired"):
        agent.record_step_verification(
            task["task_id"], "search", "desktop-1", claimed["claim_id"],
            {
                "method": "screen.verify_text",
                "evidence": "Fresh OCR observed the expected desktop volume state",
                "observed_at": agent_runtime._now(),
            },
        )

    saved = agent.get_task(task["task_id"])
    assert saved["steps"][0]["state"] == "awaiting_verification"
    assert saved["steps"][0]["receipt"]["outcome_verified"] is False


def test_verification_rejects_receipt_from_another_claim_attempt(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task(
        "Verify desktop app state",
        [step("device.volume.action", "desktop", verification_required=True, expected_outcome="Desktop volume reflects the requested setting")],
    )
    claimed = agent.claim_next_step(task["task_id"], "desktop-1", "desktop", {"device.volume.action"})
    agent.record_step_result(
        task["task_id"], "search", "desktop-1",
        success=True, verified=False, receipt={"status": "command accepted"},
    )
    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_steps SET claim_id = ? WHERE task_id = ? AND step_id = ?",
            ("newer-claim-attempt-id-000000000000", task["task_id"], "search"),
        )

    with pytest.raises(AgentRuntimeError, match="does not match the active execution claim"):
        agent.record_step_verification(
            task["task_id"], "search", "desktop-1", claimed["claim_id"],
            {
                "method": "screen.verify_text",
                "evidence": "Late evidence from the previous worker attempt",
                "observed_at": agent_runtime._now(),
            },
        )

    saved = agent.get_task(task["task_id"])
    assert saved["steps"][0]["state"] == "awaiting_verification"
    assert saved["steps"][0]["receipt"]["outcome_verified"] is False


def test_supported_desktop_verification_method_completes_verification_step(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task(
        "Verify desktop app state",
        [step("device.volume.action", "desktop", verification_required=True, expected_outcome="Desktop volume reflects the requested setting")],
    )
    claimed = agent.claim_next_step(task["task_id"], "desktop-1", "desktop", {"device.volume.action"})
    agent.record_step_result(
        task["task_id"], "search", "desktop-1",
        success=True, verified=False,
        receipt={"status": "desktop volume command accepted"},
    )

    result = agent.record_step_verification(
        task["task_id"], "search", "desktop-1", claimed["claim_id"],
        {
            "method": "screen.verify_text",
            "evidence": "Fresh OCR observed the expected desktop volume state",
            "observed_at": agent_runtime._now(),
        },
    )
    assert result["state"] == "completed"
    assert result["steps"][0]["receipt"]["outcome_verified"] is True
    assert result["steps"][0]["receipt"]["verification"]["claim_id"] == claimed["claim_id"]

def test_verified_receipt_completes_task(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Search", [step()])
    agent.claim_next_step(task["task_id"], "chrome-1", "browser", {"browser.search_products"})
    result = agent.record_step_result(
        task["task_id"], "search", "chrome-1",
        success=True, verified=True,
        receipt={"status": "completed", "observed_result_count": 8},
    )
    assert result["state"] == "completed"
    assert result["steps"][0]["receipt"]["status"] == "completed"
    assert result["steps"][0]["receipt"]["execution_success"] is True
    assert result["steps"][0]["receipt"]["outcome_verified"] is True



def test_expired_execution_claim_cannot_submit_a_late_result(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Set phone volume", [step("device.volume.set", "android")])
    agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"})

    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_steps SET claimed_at = ? WHERE task_id = ? AND step_id = ?",
            ("2000-01-01T00:00:00+00:00", task["task_id"], "search"),
        )

    with pytest.raises(AgentRuntimeError, match="execution claim has expired"):
        agent.record_step_result(
            task["task_id"], "search", "phone-1",
            success=True, verified=True,
            receipt={"status": "late success from expired worker"},
        )

    saved = agent.get_task(task["task_id"])
    assert saved["steps"][0]["state"] == "running"
    assert saved["steps"][0]["receipt"] is None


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

    available_task = agent.get_task(task["task_id"])
    available = available_task["steps"][0]
    assert agent.is_claim_stale(available)
    assert agent.can_recover_stale_claim(available)
    assert available_task["recovery"]["status"] == "safe_retry_available"
    assert available_task["recovery"]["safe_retry_step_ids"] == ["search"]
    recovered = agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"})
    assert recovered["state"] == "running"
    assert recovered["claimed_by"] == "phone-1"
    assert recovered["claim_id"] != claimed["claim_id"]
    assert recovered["claimed_at"] != "2000-01-01T00:00:00+00:00"
    refreshed = agent.get_task(task["task_id"])
    assert any(event["event_type"] == "step_stale_claim_recovered" for event in refreshed["audit_events"])


def test_stale_non_idempotent_action_is_not_replayed_after_worker_crash(tmp_path):
    agent = runtime(tmp_path)
    alarm = {
        "step_id": "alarm",
        "capability": "device.alarm.create",
        "target_platform": "android",
        "title": "Create morning alarm",
        "arguments": {"hour": 7, "minute": 30},
    }
    task = agent.create_task("Create morning alarm", [alarm])
    claimed = agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.alarm.create"})
    assert claimed["state"] == "running"

    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_steps SET claimed_at = ? WHERE task_id = ? AND step_id = ?",
            ("2000-01-01T00:00:00+00:00", task["task_id"], "alarm"),
        )

    before_recovery = agent.get_task(task["task_id"])
    assert before_recovery["recovery"]["status"] == "owner_verification_required"
    assert before_recovery["recovery"]["safe_retry_step_ids"] == []
    assert not agent.can_recover_stale_claim(before_recovery["steps"][0])
    assert agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.alarm.create"}) is None
    recovered = agent.get_task(task["task_id"])
    assert recovered["state"] == "failed"
    assert recovered["steps"][0]["state"] == "failed"
    assert "external outcome is unknown" in recovered["steps"][0]["error"]
    assert recovered["recovery"]["required"] is True
    assert recovered["recovery"]["affected_step_ids"] == ["alarm"]
    assert recovered["recovery"]["automatic_replay"] is False
    assert any(event["event_type"] == "step_interrupted_outcome_unknown" for event in recovered["audit_events"])
    with pytest.raises(AgentRuntimeError, match="Terminal tasks"):
        agent.record_step_result(
            task["task_id"], "alarm", "phone-1",
            success=True, verified=True, receipt={"status": "created"},
        )


def test_stale_idempotent_claim_is_not_replayed_after_attempt_budget_exhausted(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Set phone volume", [step("device.volume.set", "android")])
    agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"})
    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_steps SET claimed_at = ?, attempt_count = max_attempts WHERE task_id = ? AND step_id = ?",
            ("2000-01-01T00:00:00+00:00", task["task_id"], "search"),
        )
    assert agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"}) is None
    recovered = agent.get_task(task["task_id"])
    assert recovered["state"] == "failed"
    assert recovered["steps"][0]["state"] == "failed"


def test_unknown_interrupted_action_waits_for_other_active_claim_to_settle(tmp_path):
    agent = runtime(tmp_path)
    first = {
        "step_id": "alarm",
        "capability": "device.alarm.create",
        "target_platform": "android",
        "title": "Create alarm",
        "arguments": {"hour": 7, "minute": 30},
    }
    second = {
        "step_id": "volume",
        "capability": "device.volume.set",
        "target_platform": "android",
        "title": "Set volume",
        "arguments": {"level": 30},
        "depends_on": [],
    }
    task = agent.create_task("Create alarm and set volume", [first, second])
    alarm_claim = agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.alarm.create", "device.volume.set"})
    volume_claim = agent.claim_next_step(task["task_id"], "phone-2", "android", {"device.alarm.create", "device.volume.set"})
    assert alarm_claim["step_id"] == "alarm"
    assert volume_claim["step_id"] == "volume"

    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_steps SET claimed_at = ? WHERE task_id = ? AND step_id = ?",
            ("2000-01-01T00:00:00+00:00", task["task_id"], "alarm"),
        )

    assert agent.claim_next_step(task["task_id"], "phone-3", "android", {"device.alarm.create", "device.volume.set"}) is None
    waiting = agent.get_task(task["task_id"])
    assert waiting["state"] == "running"
    assert waiting["recovery"]["required"] is True

    settled = agent.record_step_result(
        task["task_id"], "volume", "phone-2",
        success=True, verified=True, receipt={"status": "volume_set"},
    )
    assert settled["state"] == "failed"
    assert settled["steps"][0]["state"] == "failed"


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
        receipt={"error_code": "device_busy"}, retryable=True,
    )
    assert retry["state"] == "ready"
    assert retry["steps"][0]["state"] == "pending"
    assert retry["steps"][0]["attempt_count"] == 1

    second = agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"})
    assert second["attempt_count"] == 2
    final_failure = agent.record_step_result(
        task["task_id"], "search", "phone-1",
        success=False, verified=False, error="All bounded attempts failed.",
        receipt={"error_code": "device_busy"}, retryable=True,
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
        retryable=True,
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
        receipt={"error_code": "network_timeout"}, retryable=True,
    )
    assert pending["state"] == "ready"
    agent.claim_next_step(task["task_id"], "chrome-1", "browser", {"browser.search_products"})
    done = agent.record_step_result(
        task["task_id"], "search", "chrome-1",
        success=True, verified=True, receipt={"status": "completed", "result_count": 5},
    )
    assert done["state"] == "completed"
    assert done["steps"][0]["attempt_count"] == 2
    assert done["steps"][0]["error"] is None


def test_audit_chain_checkpoint_detects_deleted_tail_event_after_trigger_bypass(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Verify audit history", [step()])
    before = agent.verify_audit_chain(task["task_id"])
    assert before["valid"] is True
    assert before["event_count"] >= 1

    with sqlite3.connect(agent.database_path) as db:
        db.execute("DROP TRIGGER agent_audit_events_no_delete")
        db.execute(
            "DELETE FROM agent_audit_events WHERE event_id = "
            "(SELECT MAX(event_id) FROM agent_audit_events WHERE task_id = ?)",
            (task["task_id"],),
        )

    after = agent.verify_audit_chain(task["task_id"])
    assert after["valid"] is False
    assert after["integrity_error"] == "event_count_mismatch"


def test_audit_chain_checkpoint_survives_restart_and_detects_missing_events(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Persist audit checkpoint", [step()])
    task_id = task["task_id"]
    checkpoint = agent.verify_audit_chain(task_id)
    assert checkpoint["valid"] is True

    with sqlite3.connect(agent.database_path) as db:
        db.execute("DROP TRIGGER agent_audit_events_no_delete")
        db.execute(
            "DELETE FROM agent_audit_events WHERE task_id = ? "
            "AND event_id = (SELECT MAX(event_id) FROM agent_audit_events WHERE task_id = ?)",
            (task_id, task_id),
        )

    restarted = runtime(tmp_path)
    result = restarted.verify_audit_chain(task_id)
    assert result["valid"] is False
    assert result["integrity_error"] == "event_count_mismatch"


def test_audit_chain_verifier_detects_checkpoint_head_mismatch(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Check audit head", [step()])
    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_tasks SET audit_head_hash = ? WHERE task_id = ?",
            ("0" * 64, task["task_id"]),
        )
    result = agent.verify_audit_chain(task["task_id"])
    assert result["valid"] is False
    assert result["integrity_error"] == "head_hash_mismatch"


def test_legacy_database_migrates_audit_checkpoint_without_changing_event_history(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Migrate legacy audit database", [step()])
    task_id = task["task_id"]
    original = agent.verify_audit_chain(task_id)
    assert original["valid"] is True
    assert original["event_count"] >= 1

    # Simulate a database created before task-level audit checkpoints existed.
    with sqlite3.connect(agent.database_path) as db:
        db.execute("ALTER TABLE agent_tasks DROP COLUMN audit_event_count")
        db.execute("ALTER TABLE agent_tasks DROP COLUMN audit_head_hash")
        original_events = db.execute(
            "SELECT event_id, event_hash FROM agent_audit_events "
            "WHERE task_id = ? ORDER BY event_id",
            (task_id,),
        ).fetchall()

    migrated = runtime(tmp_path)
    integrity = migrated.verify_audit_chain(task_id)
    assert integrity["valid"] is True
    assert integrity["event_count"] == len(original_events)

    with sqlite3.connect(agent.database_path) as db:
        migrated_events = db.execute(
            "SELECT event_id, event_hash FROM agent_audit_events "
            "WHERE task_id = ? ORDER BY event_id",
            (task_id,),
        ).fetchall()
        anchor = db.execute(
            "SELECT audit_event_count, audit_head_hash FROM agent_tasks WHERE task_id = ?",
            (task_id,),
        ).fetchone()

    assert [tuple(row) for row in migrated_events] == [tuple(row) for row in original_events]
    assert anchor[0] == len(original_events)
    assert anchor[1] == original_events[-1][1]


def test_stale_failure_result_cannot_mutate_a_newer_execution_claim(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Search", [step()])
    claimed = agent.claim_next_step(task["task_id"], "chrome-1", "browser", {"browser.search_products"})
    replacement_claim_id = "b" * 32
    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_steps SET claim_id = ? WHERE task_id = ? AND step_id = ?",
            (replacement_claim_id, task["task_id"], "search"),
        )

    with pytest.raises(AgentRuntimeError, match="does not match the active execution claim"):
        agent.record_step_result(
            task["task_id"], "search", "chrome-1",
            success=False, verified=False, receipt={"error_code": "temporary"},
            claim_id=claimed["claim_id"],
        )

    saved = agent.get_task(task["task_id"])
    assert saved["steps"][0]["state"] == "running"
    assert saved["steps"][0]["claim_id"] == replacement_claim_id

def test_task_creation_rejects_coerced_text_and_non_finite_arguments(tmp_path):
    agent = runtime(tmp_path)
    with pytest.raises(AgentRuntimeError, match="Goal must be text"):
        agent.create_task(42, [step()])
    with pytest.raises(AgentRuntimeError, match="title must be text"):
        agent.create_task("Valid goal", [step(title=123)])
    with pytest.raises(AgentRuntimeError, match="finite JSON-safe"):
        agent.create_task("Valid goal", [step(arguments={"value": float("nan")})])
