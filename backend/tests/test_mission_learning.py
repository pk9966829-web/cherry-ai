from datetime import datetime, timedelta, timezone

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
                "receipt_id": "receipt-1",
                "execution_success": True,
                "outcome_verified": True,
                "verification": {
                    "method": "screen.verify_text",
                    "observed_at": datetime.now(timezone.utc).isoformat(),
                },
                **receipt_overrides,
            },
        }],
    }


def _ledger(valid=True):
    return {"valid": valid, "event_count": 8}


def test_verified_learning_requires_completed_task_valid_ledger_and_receipt():
    result = classify_task_outcome(_task(), _ledger())
    assert result["state"] == "verified_success"
    assert result["step_count"] == 1
    assert result["ledger_event_count"] == 8
    assert len(result["receipt_fingerprints"]) == 1


def test_failed_or_ambiguous_missions_never_become_successes():
    assert classify_task_outcome(_task(state="failed"), _ledger())["state"] == "failed"
    assert classify_task_outcome(_task(state="failed"), _ledger(False))["state"] == "unverified"
    assert classify_task_outcome(_task(), _ledger(False))["state"] == "unverified"
    assert classify_task_outcome(_task(receipt_overrides={"outcome_verified": False}), _ledger())["state"] == "unverified"
    assert classify_task_outcome(_task(state="cancelled"), _ledger())["state"] == "unverified"


def test_missing_verification_provenance_blocks_learning():
    task = _task()
    task["steps"][0]["receipt"]["verification"] = {"method": "screen.verify_text", "observed_at": "not-a-date"}
    assert classify_task_outcome(task, _ledger())["state"] == "unverified"


def test_learning_is_account_isolated_and_never_stores_raw_goal_or_arguments(tmp_path):
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    result = store.record_task("account-a", _task(), _ledger())
    assert result["recorded"] is True
    store.record_task("account-b", _task(), _ledger())
    a = store.list_strategies("account-a")
    b = store.list_strategies("account-b")
    assert len(a["strategies"]) == len(b["strategies"]) == 1
    assert "Create a project folder" not in repr(a)
    assert "arguments" not in repr(a)


def test_duplicate_mission_id_is_idempotent(tmp_path):
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    store.record_task("account-a", _task(), _ledger())
    duplicate = store.record_task("account-a", _task(), _ledger())
    assert duplicate["duplicate"] is True
    assert store.list_strategies("account-a")["strategies"][0]["verified_successes"] == 1


def test_only_verified_successes_train_and_repeated_failures_suppress(tmp_path):
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    task = _task()
    store.record_task("account-a", task, _ledger())
    task2 = _task("mission-2", state="failed")
    store.record_task("account-a", task2, _ledger())
    task3 = _task("mission-3", state="failed")
    store.record_task("account-a", task3, _ledger())
    strategy = store.list_strategies("account-a")["strategies"][0]
    assert strategy["verified_successes"] == 1
    assert strategy["verified_failures"] == 2
    assert strategy["status"] == "suppressed"
    assert strategy["automatic_execution"] is False


def test_strategy_requires_two_verified_successes_before_usable(tmp_path):
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    store.record_task("account-a", _task(), _ledger())
    assert store.list_strategies("account-a")["strategies"][0]["status"] == "candidate"
    store.record_task("account-a", _task("mission-2"), _ledger())
    strategy = store.list_strategies("account-a")["strategies"][0]
    assert strategy["status"] == "usable"
    assert strategy["verified_successes"] == 2


def test_retention_caps_outcomes_per_account(tmp_path):
    import mission_learning as learning
    learning.MAX_OUTCOMES_PER_ACCOUNT = 2
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    for index in range(4):
        task = _task(f"mission-{index}")
        store.record_task("account-a", task, _ledger())
    history = store.list_strategies("account-a")["recent_outcomes"]
    assert len(history) == 2
    assert {item["mission_id"] for item in history} == {"mission-2", "mission-3"}


def test_unverified_outcome_does_not_change_strategy_counts(tmp_path):
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    store.record_task("account-a", _task(), _ledger())
    store.record_task("account-a", _task("mission-2", state="cancelled"), _ledger())
    strategy = store.list_strategies("account-a")["strategies"][0]
    assert strategy["verified_successes"] == 1
    assert strategy["verified_failures"] == 0
    assert store.list_strategies("account-a")["recent_outcomes"][0]["outcome_state"] == "unverified"



def test_runtime_verified_signed_receipt_can_train_without_separate_observation(tmp_path):
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    task = _task()
    task["steps"][0]["receipt"] = {
        "receipt_id": "signed-receipt-42",
        "execution_success": True,
        "outcome_verified": True,
    }
    result = store.record_task("account-a", task, _ledger())
    assert result["outcome_state"] == "verified_success"
    assert store.list_strategies("account-a")["strategies"][0]["verified_successes"] == 1



def test_failure_only_signature_is_not_presented_as_a_learned_candidate(tmp_path):
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    store.record_task("account-a", _task(state="failed"), _ledger())
    strategy = store.list_strategies("account-a")["strategies"][0]
    assert strategy["verified_successes"] == 0
    assert strategy["status"] == "insufficient_evidence"
