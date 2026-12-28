from datetime import datetime, timedelta, timezone

from mission_learning_evolution import (
    adapt_strategy_context,
    compose_verified_strategies,
    detect_negative_transfer,
    evaluate_strategy_maturity,
    explain_strategy_decision,
    mission_learning_diagnostics,
)


NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)


def _strategy(key="k1", capability="device.browser.search", platform="desktop"):
    return {
        "strategy_key": key,
        "evidence_status": "usable",
        "feedback": {"decision": "accepted"},
        "strategy": {
            "intent_fingerprint": "a" * 64,
            "sequence": [{"capability": capability, "platform": platform}],
        },
    }


def test_maturity_requires_minimum_verified_sample_and_conservative_bound():
    small = evaluate_strategy_maturity(2, 0, NOW.isoformat(), now=NOW)
    assert small["status"] == "candidate"
    mature = evaluate_strategy_maturity(9, 1, NOW.isoformat(), now=NOW)
    assert mature["status"] == "mature"
    assert mature["eligible"] is True
    assert mature["calibrated_probability"] is False


def test_maturity_suppresses_failure_heavy_strategy():
    result = evaluate_strategy_maturity(2, 5, NOW.isoformat(), now=NOW)
    assert result["status"] == "suppressed"
    assert result["eligible"] is False


def test_maturity_expires_old_or_missing_evidence():
    old = (NOW - timedelta(days=100)).isoformat()
    assert evaluate_strategy_maturity(9, 1, old, now=NOW)["status"] == "stale"
    assert evaluate_strategy_maturity(9, 1, None, now=NOW)["status"] == "stale"


def test_maturity_rejects_bool_counts_and_invalid_time():
    assert evaluate_strategy_maturity(True, 1, NOW.isoformat(), now=NOW)["status"] == "invalid_evidence"
    assert evaluate_strategy_maturity(5, 1, "2026-12-20T00:00:00", now=NOW)["status"] == "stale"


def test_context_adaptation_preserves_sequence_and_requires_acceptance():
    item = _strategy()
    target = {"platform": "desktop", "capabilities": ["device.browser.search"], "app_family": None}
    result = adapt_strategy_context(item, target)
    assert result["compatible"] is True
    assert result["sequence"] == item["strategy"]["sequence"]
    assert result["automatic_execution"] is False


def test_context_adaptation_fails_closed_on_platform_capability_and_app_mismatch():
    item = _strategy()
    assert not adapt_strategy_context(item, {"platform": "android", "capabilities": ["device.browser.search"]})["compatible"]
    assert not adapt_strategy_context(item, {"platform": "desktop", "capabilities": []})["compatible"]
    item["strategy"]["app_family"] = "chrome"
    assert not adapt_strategy_context(item, {"platform": "desktop", "capabilities": ["device.browser.search"], "app_family": "firefox"})["compatible"]


def test_context_adaptation_requires_verified_accepted_strategy_and_valid_fingerprint():
    item = _strategy()
    item["feedback"]["decision"] = "rejected"
    target = {"platform": "desktop", "capabilities": ["device.browser.search"]}
    assert not adapt_strategy_context(item, target)["compatible"]
    item["feedback"]["decision"] = "accepted"
    item["strategy"]["intent_fingerprint"] = "not-a-digest"
    assert not adapt_strategy_context(item, target)["compatible"]


def test_composition_preserves_declared_order_and_adds_dependency_chain():
    result = compose_verified_strategies([_strategy("one"), _strategy("two", "device.files.open")])
    assert result["composable"] is True
    assert [s["step_id"] for s in result["steps"]] == ["s1_1", "s2_1"]
    assert result["steps"][1]["depends_on"] == ["s1_1"]
    assert result["requires_user_approval"] is True


def test_composition_rejects_unaccepted_duplicate_and_cross_platform_strategies():
    first = _strategy("same")
    assert not compose_verified_strategies([first, first])["composable"]
    rejected = _strategy("rejected")
    rejected["feedback"]["decision"] = "rejected"
    assert not compose_verified_strategies([rejected])["composable"]
    assert not compose_verified_strategies([_strategy(), _strategy("android", platform="android")])["composable"]


def test_composition_enforces_strategy_and_step_limits():
    assert not compose_verified_strategies([])["composable"]
    too_many = _strategy()
    too_many["strategy"]["sequence"] = [{"capability": "device.x", "platform": "desktop"}] * 51
    assert not compose_verified_strategies([too_many])["composable"]


def test_negative_transfer_flags_only_context_local_material_drop():
    result = detect_negative_transfer(
        {"context_key": "desktop-v1", "successes": 9, "failures": 1},
        {"context_key": "desktop-v2", "successes": 2, "failures": 8},
    )
    assert result["flagged"] is True
    assert result["scope"] == "target_context_only"
    assert result["automatic_global_suppression"] is False


def test_negative_transfer_requires_distinct_context_and_sufficient_samples():
    assert not detect_negative_transfer(
        {"context_key": "same", "successes": 9, "failures": 1},
        {"context_key": "same", "successes": 1, "failures": 9},
    )["flagged"]
    assert not detect_negative_transfer(
        {"context_key": "a", "successes": 2, "failures": 1},
        {"context_key": "b", "successes": 0, "failures": 3},
    )["flagged"]


def test_negative_transfer_rejects_invalid_threshold():
    result = detect_negative_transfer(
        {"context_key": "a", "successes": 9, "failures": 1},
        {"context_key": "b", "successes": 1, "failures": 9},
        minimum_drop=2,
    )
    assert result["flagged"] is False
    assert "invalid_drop_threshold" in result["reason_codes"]


def test_explanation_withholds_unaccepted_or_negative_transfer():
    maturity = {"eligible": True, "reason_codes": ["sample_and_freshness_thresholds_met"]}
    compatible = {"compatible": True, "reason_codes": ["accepted_strategy_context_compatible"]}
    accepted = explain_strategy_decision(maturity, compatible, {"decision": "accepted"})
    assert accepted["decision"] == "recommend_for_fresh_planning"
    rejected = explain_strategy_decision(maturity, compatible, {"decision": "rejected"})
    assert rejected["decision"] == "withhold"
    transfer = explain_strategy_decision(maturity, compatible, {"decision": "accepted"}, {"flagged": True, "reason_codes": ["contextual_performance_regression"]})
    assert transfer["decision"] == "withhold"


def test_explanation_never_claims_execution_or_includes_sensitive_payloads():
    result = explain_strategy_decision({"eligible": False, "reason_codes": []}, {"compatible": False, "reason_codes": []})
    assert result["automatic_execution"] is False
    assert result["contains_user_prompt_or_receipt_data"] is False


def test_diagnostics_are_bounded_and_aggregate_only():
    items = [{"status": "mature", "verified_successes": 3, "verified_failures": 1}] * 101
    result = mission_learning_diagnostics(items, now=NOW)
    assert result["strategies_examined"] == 100
    assert result["truncated"] is True
    assert result["verified_successes"] == 300
    assert result["privacy"] == "aggregate_counts_only"


def test_diagnostics_handle_malformed_rows_and_invalid_collection():
    result = mission_learning_diagnostics([None, {"status": "unknown", "verified_successes": True}], now=NOW)
    assert result["status_counts"]["invalid"] == 2
    assert mission_learning_diagnostics("not-a-list")["valid"] is False



def test_explanation_requires_explicit_acceptance_even_when_other_gates_pass():
    result = explain_strategy_decision(
        {"eligible": True, "reason_codes": []},
        {"compatible": True, "reason_codes": []},
    )
    assert result["decision"] == "withhold"
    assert "explicit_acceptance_missing_or_rejected" in result["reason_codes"]


def test_policy_rejects_invalid_reference_times_and_sample_thresholds():
    assert evaluate_strategy_maturity(9, 1, NOW.isoformat(), now="not-a-datetime")["status"] == "invalid_policy"
    assert mission_learning_diagnostics([], now="not-a-datetime")["valid"] is False
    result = detect_negative_transfer(
        {"context_key": "a", "successes": 9, "failures": 1},
        {"context_key": "b", "successes": 1, "failures": 9},
        minimum_trials=True,
    )
    assert result["flagged"] is False
    assert result["reason_codes"] == ["invalid_sample_threshold"]



def test_diagnostics_normalize_existing_mission_learning_statuses():
    result = mission_learning_diagnostics([
        {"status": "usable", "verified_successes": 3, "verified_failures": 0},
        {"status": "insufficient_evidence", "verified_successes": 1, "verified_failures": 0},
        {"status": "user_rejected", "verified_successes": 3, "verified_failures": 0},
        {"status": "invalid_descriptor", "verified_successes": 0, "verified_failures": 0},
    ], now=NOW)
    assert result["status_counts"] == {
        "mature": 1, "candidate": 1, "suppressed": 1, "stale": 0, "invalid": 1
    }
