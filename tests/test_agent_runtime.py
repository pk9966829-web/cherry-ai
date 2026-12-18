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


def test_independent_steps_can_be_claimed_by_two_paired_platforms_concurrently(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    agent = runtime(tmp_path)
    task = agent.create_task(
        "Research and adjust phone settings",
        [
            {
                "step_id": "browser-research",
                "capability": "browser.search_products",
                "target_platform": "browser",
                "title": "Research options",
                "arguments": {"query": "desk lamp"},
                "depends_on": [],
            },
            {
                "step_id": "phone-volume",
                "capability": "device.volume.set",
                "target_platform": "android",
                "title": "Set phone volume",
                "arguments": {"volume": 40},
                "depends_on": [],
            },
            {
                "step_id": "follow-up",
                "capability": "browser.search_products",
                "target_platform": "browser",
                "title": "Follow up after phone action",
                "arguments": {"query": "desk lamp comparison"},
                "depends_on": ["phone-volume"],
            },
        ],
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        browser_future = pool.submit(
            agent.claim_next_step, task["task_id"], "browser-device", "browser",
            {"browser.search_products"},
        )
        phone_future = pool.submit(
            agent.claim_next_step, task["task_id"], "android-device", "android",
            {"device.volume.set"},
        )
        browser_claim = browser_future.result()
        phone_claim = phone_future.result()

    assert browser_claim["step_id"] == "browser-research"
    assert phone_claim["step_id"] == "phone-volume"
    assert browser_claim["claimed_by"] == "browser-device"
    assert phone_claim["claimed_by"] == "android-device"
    assert agent.claim_next_step(
        task["task_id"], "browser-device-2", "browser", {"browser.search_products"},
    ) is None


def test_live_worker_can_renew_its_lease_without_changing_claim_owner(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Long-running inspection", [step()])
    claimed = agent.claim_next_step(
        task["task_id"], "worker-one", "browser", {"browser.search_products"},
    )
    renewed = agent.renew_claim(task["task_id"], "search", "worker-one")
    assert renewed["claimed_by"] == "worker-one"
    assert renewed["lease_expires_at"]
    current = agent.get_step(task["task_id"], "search")
    assert current["claimed_by"] == claimed["claimed_by"]
    assert current["claimed_at"] == renewed["claimed_at"]


def test_other_worker_cannot_renew_or_steal_a_live_claim(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Long-running inspection", [step()])
    agent.claim_next_step(
        task["task_id"], "worker-one", "browser", {"browser.search_products"},
    )
    with pytest.raises(AgentRuntimeError, match="holding the active execution claim"):
        agent.renew_claim(task["task_id"], "search", "worker-two")
    assert agent.get_step(task["task_id"], "search")["claimed_by"] == "worker-one"


def test_expired_claim_cannot_be_resurrected_by_heartbeat(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Long-running inspection", [step()])
    agent.claim_next_step(
        task["task_id"], "worker-one", "browser", {"browser.search_products"},
    )
    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_steps SET claimed_at = ? WHERE task_id = ? AND step_id = ?",
            ("2000-01-01T00:00:00+00:00", task["task_id"], "search"),
        )
    with pytest.raises(AgentRuntimeError, match="claim has expired"):
        agent.renew_claim(task["task_id"], "search", "worker-one")
    assert agent.get_step(task["task_id"], "search")["claimed_at"] == "2000-01-01T00:00:00+00:00"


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


def test_stale_non_idempotent_claim_is_failed_without_replaying_action(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task(
        "Click the purchase button",
        [step("device.ui.click_named_element", "desktop")],
    )
    claimed = agent.claim_next_step(
        task["task_id"], "desktop-1", "desktop", {"device.ui.click_named_element"}
    )
    assert claimed["state"] == "running"

    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_steps SET claimed_at = ? WHERE task_id = ? AND step_id = ?",
            ("2000-01-01T00:00:00+00:00", task["task_id"], "search"),
        )

    # A second worker must not repeat a click whose first outcome is unknown.
    assert agent.claim_next_step(
        task["task_id"], "desktop-2", "desktop", {"device.ui.click_named_element"}
    ) is None
    failed = agent.get_task(task["task_id"])
    assert failed["state"] == "failed"
    assert failed["steps"][0]["state"] == "failed"
    assert "outcome is unknown" in failed["steps"][0]["error"]
    assert failed["steps"][0]["claimed_by"] is None
    assert any(
        event["event_type"] == "stale_claim_outcome_unknown"
        for event in failed["audit_events"]
    )


def test_unrelated_device_cannot_fail_task_by_probing_stale_claim(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task(
        "Click a button",
        [step("device.ui.click_named_element", "desktop")],
    )
    agent.claim_next_step(
        task["task_id"], "desktop-1", "desktop", {"device.ui.click_named_element"}
    )
    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_steps SET claimed_at = ? WHERE task_id = ? AND step_id = ?",
            ("2000-01-01T00:00:00+00:00", task["task_id"], "search"),
        )

    assert agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"}) is None
    assert agent.get_task(task["task_id"])["state"] == "running"


def test_stale_retryable_claim_respects_attempt_budget(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Set phone volume", [step("device.volume.set", "android")])
    first = agent.claim_next_step(task["task_id"], "phone-1", "android", {"device.volume.set"})
    assert first["attempt_count"] == 1
    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_steps SET attempt_count = 2, claimed_at = ? WHERE task_id = ? AND step_id = ?",
            ("2000-01-01T00:00:00+00:00", task["task_id"], "search"),
        )
    assert agent.claim_next_step(
        task["task_id"], "phone-2", "android", {"device.volume.set"}
    ) is None
    failed = agent.get_task(task["task_id"])
    assert failed["state"] == "failed"
    assert "outcome is unknown" in failed["steps"][0]["error"]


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

def test_verification_required_desktop_step_uses_supported_screen_contract(tmp_path):
    from datetime import datetime, timezone

    agent = runtime(tmp_path)
    action = step(
        "device.ui.click_named_element", "desktop",
        arguments={"name": "Open menu", "control_type": "Button"},
        verification_required=True,
        expected_outcome="text:Untitled",
    )
    task = agent.create_task("Open the menu and confirm the expected screen text", [action])
    agent.approve_step(task["task_id"], "search")
    claimed = agent.claim_next_step(task["task_id"], "desktop-1", "desktop", {"device.ui.click_named_element"})
    assert claimed["state"] == "running"
    assert claimed["verification_required"] is True
    assert claimed["expected_outcome"] == "text:Untitled"

    pending = agent.record_step_result(
        task["task_id"], "search", "desktop-1",
        success=True, verified=True,
        receipt={"execution": "Windows accepted the app launch"},
    )
    assert pending["state"] == "awaiting_verification"
    assert pending["steps"][0]["state"] == "awaiting_verification"

    completed = agent.record_step_verification(
        task["task_id"], "search", "desktop-1",
        {
            "method": "screen.verify_text",
            "evidence": "Fresh foreground OCR confirmed the declared phrase.",
            "observed_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    assert completed["state"] == "completed"
    assert completed["steps"][0]["receipt"]["outcome_verified"] is True


@pytest.mark.parametrize("expected_outcome", ["ready", "text:", "control:" + ("x" * 201), "change-now"])
def test_verification_required_rejects_ambiguous_or_unbounded_contracts(tmp_path, expected_outcome):
    agent = runtime(tmp_path)
    action = step(
        "device.app.launch", "desktop",
        arguments={"app": "notepad"},
        verification_required=True,
        expected_outcome=expected_outcome,
    )
    with pytest.raises(AgentRuntimeError, match="Expected"):
        agent.create_task("Open the menu", [action])


def test_verification_required_is_not_available_for_non_desktop_steps(tmp_path):
    agent = runtime(tmp_path)
    action = step(
        "browser.search_products", "browser",
        verification_required=True,
        expected_outcome="text:Search results",
    )
    with pytest.raises(AgentRuntimeError, match="desktop steps only"):
        agent.create_task("Search", [action])

def test_raw_mouse_action_must_depend_on_prior_screen_context_step(tmp_path):
    agent = runtime(tmp_path)
    mouse = {
        "step_id": "click",
        "capability": "device.mouse.click",
        "target_platform": "desktop",
        "title": "Click observed point",
        "arguments": {
            "x": 200, "y": 300, "button": "left",
            "observation_session_id": "latest",
            "window_identity": "latest",
            "coordinate_space": "absolute_screen_pixels",
        },
    }
    with pytest.raises(AgentRuntimeError, match="screen.inspect_context"):
        agent.create_task("Click a visible control", [mouse])

    inspection = {
        "step_id": "inspect",
        "capability": "screen.inspect_context",
        "target_platform": "desktop",
        "title": "Inspect foreground window",
        "arguments": {},
    }
    task = agent.create_task(
        "Inspect then click a visible point",
        [inspection, {**mouse, "depends_on": ["inspect"]}],
    )
    assert task["steps"][1]["depends_on"] == ["inspect"]

def test_origin_device_can_manually_confirm_a_persistently_unverified_step(tmp_path):
    from datetime import datetime, timezone

    agent = runtime(tmp_path)
    task = agent.create_task(
        "Open menu and verify result",
        origin_device_id="phone-origin",
        steps=[{
            "step_id": "click-menu",
            "capability": "device.ui.click_named_element",
            "target_platform": "desktop",
            "title": "Open menu",
            "arguments": {"name": "Open menu", "control_type": "Button"},
            "verification_required": True,
            "expected_outcome": "text:Settings",
        }],
    )
    agent.approve_step(task["task_id"], "click-menu")
    agent.claim_next_step(
        task["task_id"], "desktop-worker", "desktop",
        {"device.ui.click_named_element"},
    )
    agent.record_step_result(
        task["task_id"], "click-menu", "desktop-worker",
        True, True, {"execution": "Windows delivered the click."},
    )

    with pytest.raises(AgentRuntimeError, match="paired device holding"):
        agent.record_step_verification(
            task["task_id"], "click-menu", "unrelated-device",
            {
                "method": "owner.manual_confirmation",
                "evidence": "The user confirmed the result.",
                "observed_at": datetime.now(timezone.utc).isoformat(),
            },
            owner_confirmation=True,
        )

    completed = agent.record_step_verification(
        task["task_id"], "click-menu", "phone-origin",
        {
            "method": "owner.manual_confirmation",
            "evidence": "The user confirmed the result.",
            "observed_at": datetime.now(timezone.utc).isoformat(),
        },
        owner_confirmation=True,
    )
    assert completed["state"] == "completed"
    assert completed["steps"][0]["receipt"]["verification"]["method"] == "owner.manual_confirmation"

def test_cancellation_invalidates_running_claim_and_rejects_late_receipt(tmp_path):
    agent = runtime(tmp_path)
    first = step()
    second = {**step(), "step_id": "search-next", "title": "Continue search"}
    task = agent.create_task("Run two searches", [first, second])
    claimed = agent.claim_next_step(
        task["task_id"], "chrome-1", "browser", {"browser.search_products"}
    )
    assert claimed["step_id"] == "search"

    cancelled = agent.cancel_task(task["task_id"])
    assert cancelled["state"] == "cancelled"
    by_id = {item["step_id"]: item for item in cancelled["steps"]}
    assert by_id["search"]["state"] == "failed"
    assert by_id["search"]["claimed_by"] is None
    assert "outcome may be unknown" in by_id["search"]["error"]
    assert by_id["search-next"]["state"] == "skipped"
    assert agent.claim_next_step(
        task["task_id"], "chrome-1", "browser", {"browser.search_products"}
    ) is None

    with pytest.raises(AgentRuntimeError, match="Terminal tasks cannot accept execution results"):
        agent.record_step_result(
            task["task_id"], "search", "chrome-1",
            success=True, verified=True, receipt={"confirmation": "Late worker result"},
        )
    assert agent.get_task(task["task_id"])["state"] == "cancelled"


def test_cancelling_terminal_task_is_idempotent_and_preserves_completion(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Complete a search", [step()])
    agent.claim_next_step(
        task["task_id"], "chrome-1", "browser", {"browser.search_products"}
    )
    completed = agent.record_step_result(
        task["task_id"], "search", "chrome-1",
        success=True, verified=True, receipt={"confirmation": "Search completed"},
    )
    assert completed["state"] == "completed"

    repeated = agent.cancel_task(task["task_id"])
    assert repeated["state"] == "completed"
    assert repeated["steps"][0]["state"] == "completed"

def test_audit_chain_detects_tampering_and_cursor_pages_are_disjoint(tmp_path):
    agent = runtime(tmp_path)
    task = agent.create_task("Audit pagination", [step()])
    agent.cancel_task(task["task_id"])

    first = agent.list_audit_events(task["task_id"], limit=1)
    assert len(first["events"]) == 1
    assert first["has_more"] is True
    second = agent.list_audit_events(
        task["task_id"], limit=1, before_event_id=first["next_before_event_id"],
    )
    assert len(second["events"]) == 1
    assert second["events"][0]["event_id"] < first["events"][0]["event_id"]
    assert second["events"][0]["event_id"] != first["events"][0]["event_id"]
    with pytest.raises(AgentRuntimeError, match="positive event ID"):
        agent.list_audit_events(task["task_id"], limit=1, before_event_id=0)

    assert agent.verify_audit_chain(task["task_id"])["valid"] is True
    with sqlite3.connect(agent.database_path) as db:
        db.execute(
            "UPDATE agent_audit_events SET metadata_json = ? WHERE task_id = ? AND event_id = ?",
            ('{"tampered":true}', task["task_id"], first["events"][0]["event_id"]),
        )
    integrity = agent.verify_audit_chain(task["task_id"])
    assert integrity["valid"] is False
    assert integrity["invalid_event_id"] == first["events"][0]["event_id"]

