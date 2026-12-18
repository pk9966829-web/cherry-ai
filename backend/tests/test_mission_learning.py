from datetime import datetime, timezone
import hashlib
import json

from mission_learning import MissionLearningStore, classify_task_outcome


def _task(task_id="mission-1", state="completed", receipt_overrides=None):
    receipt_overrides = receipt_overrides or {}
    return {
        "task_id": task_id,
        "goal": "Create a project folder and verify the result",
        "state": state,
        "steps": [{
            "step_id": "step-1",
            "capability": "device.explorer.open_known_folder",
            "target_platform": "desktop",
            "receipt": {
                "receipt_id": "receipt-1234567890",
                "execution_success": True,
                "outcome_verified": True,
                "verification": {
                    "verified": True,
                    "method": "screen.verify_text",
                    "observed_at": datetime.now(timezone.utc).isoformat(),
                },
                **receipt_overrides,
            },
        }],
    }


def _ledger(valid=True):
    return {"valid": valid, "event_count": 8}


def _events(task):
    if task["state"] == "failed":
        return [{
            "event_type": "step_result_recorded",
            "step_id": task["steps"][0]["step_id"],
            "metadata": {"state": "failed"},
        }]
    results = []
    for step in task["steps"]:
        receipt = step["receipt"]
        encoded = json.dumps(receipt, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        results.append({
            "step_id": step["step_id"],
            "execution_success": receipt.get("execution_success") is True,
            "outcome_verified": receipt.get("outcome_verified") is True,
            "receipt_sha256": hashlib.sha256(encoded.encode("utf-8")).hexdigest(),
        })
    return [{"event_type": "task_completed", "metadata": {"step_results": results}}]


def _record(store, user_id, task):
    return store.record_task(user_id, task, _ledger(), _events(task))


def test_verified_learning_requires_completed_task_valid_ledger_and_receipt():
    task = _task()
    result = classify_task_outcome(task, _ledger(), _events(task))
    assert result["state"] == "verified_success"
    assert result["step_count"] == 1
    assert result["ledger_event_count"] == 8
    assert len(result["receipt_fingerprints"]) == 1


def test_failed_or_ambiguous_missions_never_become_successes():
    failed = _task(state="failed")
    cancelled = _task(state="cancelled")
    assert classify_task_outcome(failed, _ledger(), _events(failed))["state"] == "failed"
    rejected = _task(state="rejected")
    assert classify_task_outcome(rejected, _ledger(), _events(rejected))["state"] == "unverified"
    assert classify_task_outcome(failed, _ledger(False), _events(failed))["state"] == "unverified"
    assert classify_task_outcome(_task(), _ledger(False), _events(_task()))["state"] == "unverified"
    assert classify_task_outcome(_task(receipt_overrides={"outcome_verified": False}),
                                 _ledger(), _events(_task(receipt_overrides={"outcome_verified": False})))["state"] == "unverified"
    assert classify_task_outcome(cancelled, _ledger(), _events(cancelled))["state"] == "unverified"


def test_missing_or_false_verification_provenance_blocks_learning():
    task = _task()
    task["steps"][0]["receipt"]["verification"] = {
        "verified": False, "method": "screen.verify_text", "observed_at": "not-a-date"
    }
    assert classify_task_outcome(task, _ledger(), _events(task))["state"] == "unverified"


def test_learning_is_account_isolated_and_never_stores_raw_goal_or_arguments(tmp_path):
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    task = _task()
    assert _record(store, "account-a", task)["recorded"] is True
    _record(store, "account-b", _task())
    a = store.list_strategies("account-a")
    b = store.list_strategies("account-b")
    assert len(a["strategies"]) == len(b["strategies"]) == 1
    assert "Create a project folder" not in repr(a)
    assert "arguments" not in repr(a)


def test_duplicate_mission_id_is_idempotent(tmp_path):
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    task = _task()
    _record(store, "account-a", task)
    duplicate = _record(store, "account-a", task)
    assert duplicate["duplicate"] is True
    assert store.list_strategies("account-a")["strategies"][0]["verified_successes"] == 1


def test_only_verified_successes_train_and_repeated_failures_suppress(tmp_path):
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    _record(store, "account-a", _task())
    _record(store, "account-a", _task("mission-2", state="failed"))
    _record(store, "account-a", _task("mission-3", state="failed"))
    strategy = store.list_strategies("account-a")["strategies"][0]
    assert strategy["verified_successes"] == 1
    assert strategy["verified_failures"] == 2
    assert strategy["status"] == "suppressed"
    assert strategy["automatic_execution"] is False


def test_strategy_requires_two_verified_successes_before_usable(tmp_path):
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    _record(store, "account-a", _task())
    assert store.list_strategies("account-a")["strategies"][0]["status"] == "candidate"
    _record(store, "account-a", _task("mission-2"))
    strategy = store.list_strategies("account-a")["strategies"][0]
    assert strategy["status"] == "usable"
    assert strategy["verified_successes"] == 2


def test_retention_caps_outcomes_per_account(tmp_path, monkeypatch):
    import mission_learning as learning
    monkeypatch.setattr(learning, "MAX_OUTCOMES_PER_ACCOUNT", 2)
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    for index in range(4):
        _record(store, "account-a", _task(f"mission-{index}"))
    history = store.list_strategies("account-a")["recent_outcomes"]
    assert len(history) == 2
    assert {item["mission_id"] for item in history} == {"mission-2", "mission-3"}


def test_unverified_outcome_does_not_change_strategy_counts(tmp_path):
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    _record(store, "account-a", _task())
    cancelled = _task("mission-2", state="cancelled")
    _record(store, "account-a", cancelled)
    strategy = store.list_strategies("account-a")["strategies"][0]
    assert strategy["verified_successes"] == 1
    assert strategy["verified_failures"] == 0
    assert store.list_strategies("account-a")["recent_outcomes"][0]["outcome_state"] == "unverified"


def test_runtime_verified_signed_receipt_can_train_without_separate_observation(tmp_path):
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    task = _task()
    task["steps"][0]["receipt"] = {
        "receipt_id": "signed-receipt-123456",
        "execution_success": True,
        "outcome_verified": True,
    }
    result = _record(store, "account-a", task)
    assert result["outcome_state"] == "verified_success"
    assert store.list_strategies("account-a")["strategies"][0]["verified_successes"] == 1


def test_failure_only_signature_is_not_presented_as_a_learned_candidate(tmp_path):
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    _record(store, "account-a", _task(state="failed"))
    strategy = store.list_strategies("account-a")["strategies"][0]
    assert strategy["verified_successes"] == 0
    assert strategy["status"] == "insufficient_evidence"


def test_receipt_tampering_after_task_completion_is_detected_by_audit_hash(tmp_path):
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    task = _task()
    events = _events(task)
    task["steps"][0]["receipt"]["verification"]["evidence"] = "changed after audit"
    result = store.record_task("account-a", task, _ledger(), events)
    assert result["outcome_state"] == "unverified"
    assert result["reason"] == "receipt_does_not_match_completion_audit"


def test_completed_task_without_completion_audit_is_unverified():
    task = _task()
    assert classify_task_outcome(task, _ledger(), [])["state"] == "unverified"
