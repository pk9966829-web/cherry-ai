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


def test_strategy_feedback_is_append_only_account_scoped_and_does_not_change_evidence(tmp_path):
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    _record(store, "account-a", _task())
    _record(store, "account-a", _task("mission-2"))
    key = store.list_strategies("account-a")["strategies"][0]["strategy_key"]
    before = store.list_strategies("account-a")["strategies"][0]
    store.set_strategy_feedback("account-a", key, "accepted")
    store.set_strategy_feedback("account-a", key, "rejected")
    after = store.list_strategies("account-a")["strategies"][0]
    assert after["status"] == "user_rejected"
    assert after["feedback"]["decision"] == "rejected"
    assert after["verified_successes"] == before["verified_successes"] == 2
    assert len(store.list_strategies("account-a")["recent_feedback"]) == 2
    assert store.list_strategies("account-b")["strategies"] == []


def test_strategy_feedback_rejects_unknown_strategy_and_invalid_decision(tmp_path):
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    import pytest
    with pytest.raises(KeyError):
        store.set_strategy_feedback("account-a", "missing", "accepted")
    _record(store, "account-a", _task())
    key = store.list_strategies("account-a")["strategies"][0]["strategy_key"]
    with pytest.raises(ValueError):
        store.set_strategy_feedback("account-a", key, "execute")


def test_recommendations_require_exact_intent_two_successes_acceptance_and_device_support(tmp_path):
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    goal = _task()["goal"]
    _record(store, "account-a", _task())
    _record(store, "account-a", _task("mission-2"))
    key = store.list_strategies("account-a")["strategies"][0]["strategy_key"]
    assert store.recommend_strategies(
        "account-a", goal, "desktop", ["device.explorer.open_known_folder"]
    )["recommendations"] == []
    store.set_strategy_feedback("account-a", key, "accepted")
    compatible = store.recommend_strategies(
        "account-a", goal, "desktop", ["device.explorer.open_known_folder"]
    )
    assert len(compatible["recommendations"]) == 1
    assert compatible["recommendations"][0]["requires_fresh_plan_and_user_approval"] is True
    assert compatible["automatic_execution"] is False
    assert store.recommend_strategies(
        "account-a", goal, "android", ["device.explorer.open_known_folder"]
    )["recommendations"] == []
    assert store.recommend_strategies(
        "account-a", goal + " extra", "desktop", ["device.explorer.open_known_folder"]
    )["recommendations"] == []


def test_rejected_strategy_never_appears_in_recommendations(tmp_path):
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    goal = _task()["goal"]
    _record(store, "account-a", _task())
    _record(store, "account-a", _task("mission-2"))
    key = store.list_strategies("account-a")["strategies"][0]["strategy_key"]
    store.set_strategy_feedback("account-a", key, "accepted")
    store.set_strategy_feedback("account-a", key, "rejected")
    result = store.recommend_strategies(
        "account-a", goal, "desktop", ["device.explorer.open_known_folder"]
    )
    assert result["recommendations"] == []


def test_recommendations_fail_closed_without_supported_capabilities(tmp_path):
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    result = store.recommend_strategies("account-a", "goal", "desktop", [])
    assert result["recommendations"] == []
    assert result["reason"] == "no_supported_device_capabilities"


def test_clear_feedback_restores_evidence_status_but_does_not_boost_it(tmp_path):
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    _record(store, "account-a", _task())
    _record(store, "account-a", _task("mission-2"))
    key = store.list_strategies("account-a")["strategies"][0]["strategy_key"]
    store.set_strategy_feedback("account-a", key, "rejected")
    store.set_strategy_feedback("account-a", key, "clear")
    strategy = store.list_strategies("account-a")["strategies"][0]
    assert strategy["status"] == "usable"
    assert strategy["feedback"]["decision"] == "cleared"
    assert strategy["verified_successes"] == 2


def test_learning_feedback_recommendation_api_is_account_scoped_and_non_executing(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import agent_api
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    _record(store, "account-a", _task())
    _record(store, "account-a", _task("mission-2"))
    key = store.list_strategies("account-a")["strategies"][0]["strategy_key"]
    monkeypatch.setattr(agent_api, "mission_learning", store)
    actor = {"user_id": "account-a", "device_id": "desktop-a", "platform": "desktop",
             "capabilities": ["device.explorer.open_known_folder"]}
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: dict(actor))
    app = FastAPI()
    app.include_router(agent_api.router)
    client = TestClient(app)
    headers = {"Authorization": "Bearer paired-device"}
    feedback = client.post(f"/agent/learning/strategies/{key}/feedback",
                           headers=headers, json={"decision": "accepted"})
    assert feedback.status_code == 200
    goal = _task()["goal"]
    response = client.get("/agent/learning/recommendations",
                          headers=headers, params={"goal": goal})
    assert response.status_code == 200
    assert response.json()["recommendations"][0]["strategy_key"] == key
    assert response.json()["automatic_execution"] is False
    actor["user_id"] = "account-b"
    denied = client.post(f"/agent/learning/strategies/{key}/feedback",
                         headers=headers, json={"decision": "rejected"})
    assert denied.status_code == 404


def test_corrupt_strategy_descriptor_is_reported_but_never_recommended(tmp_path):
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    _record(store, "account-a", _task())
    _record(store, "account-a", _task("mission-2"))
    listing = store.list_strategies("account-a")
    key = listing["strategies"][0]["strategy_key"]
    with store._connect() as db:
        db.execute(
            "UPDATE mission_learning_strategies SET descriptor_json = ? WHERE user_id = ? AND strategy_key = ?",
            ("not-json", "account-a", key),
        )
    store.set_strategy_feedback("account-a", key, "accepted")
    result = store.list_strategies("account-a")["strategies"][0]
    assert result["status"] == "invalid_descriptor"
    assert result["strategy"] == {}
    assert store.recommend_strategies(
        "account-a", _task()["goal"], "desktop", ["device.explorer.open_known_folder"]
    )["recommendations"] == []


def test_feedback_history_is_bounded_per_account(tmp_path, monkeypatch):
    import mission_learning as learning
    monkeypatch.setattr(learning, "MAX_FEEDBACK_PER_ACCOUNT", 2)
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    _record(store, "account-a", _task())
    key = store.list_strategies("account-a")["strategies"][0]["strategy_key"]
    for decision in ("accepted", "rejected", "clear", "accepted"):
        store.set_strategy_feedback("account-a", key, decision)
    history = store.list_strategies("account-a")["recent_feedback"]
    assert len(history) == 2
    assert [item["decision"] for item in history] == ["accepted", "cleared"]


def test_strategy_feedback_rejects_non_string_decision(tmp_path):
    import pytest
    store = MissionLearningStore(tmp_path / "learning.sqlite3")
    _record(store, "account-a", _task())
    key = store.list_strategies("account-a")["strategies"][0]["strategy_key"]
    with pytest.raises(ValueError):
        store.set_strategy_feedback("account-a", key, ["accepted"])
