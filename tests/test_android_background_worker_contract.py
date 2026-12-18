"""Source-level safety contracts for Android background task execution.

These tests do not replace an Android build or physical-device acceptance.
"""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "android/app/src/main/java/com/vosi/companion/VosiBackgroundTaskWorker.kt"


def _source() -> str:
    return WORKER.read_text(encoding="utf-8")


def test_background_worker_disables_redirects_before_sending_device_credentials():
    source = _source()
    assert "connection.instanceFollowRedirects = false" in source
    assert "unexpected redirect" in source


def test_background_worker_bounds_response_body_size():
    source = _source()
    assert "1_048_576" in source
    assert "response exceeded the 1 MiB safety limit" in source


def test_background_worker_uses_a_finite_retry_budget():
    source = _source()
    assert "MAX_BACKGROUND_ATTEMPTS = 5" in source
    assert "runAttemptCount + 1 >= MAX_BACKGROUND_ATTEMPTS" in source
    assert "return Result.failure()" in source


def test_background_actions_require_a_live_claim_heartbeat():
    source = _source()
    assert "withClaimHeartbeat(" in source
    assert "leaseLost.set()" in source
    assert "if (leaseLost.get())" in source
    assert "heartbeat.join(" in source


def test_background_result_is_bound_to_claim_generation():
    source = _source()
    assert "claim_attempt" in source
    assert "claimAttempt < 1" in source
    assert "attempt_count" in source


def test_background_worker_retries_transient_task_claim_failures():
    source = _source()
    assert "if (claimCode == 404 || claimCode == 409) continue" in source
    assert "if (claimCode !in 200..299)" in source
    assert "throw IOException(\"CHERRY AI could not claim the queued task" in source
    assert "if (claimCode !in 200..299) continue" not in source


def test_background_worker_rejects_malformed_successful_claim_payloads():
    source = _source()
    assert "optJSONObject(\"step\")" in source
    assert "CHERRY AI returned an invalid task-claim response" in source


def test_background_worker_rejects_missing_or_oversized_task_queue():
    source = _source()
    assert 'optJSONArray("tasks")' in source
    assert "invalid task-queue response" in source
    assert "tasks.length() > 100" in source
    assert "task queue exceeded the supported item limit" in source
    assert 'optJSONArray("tasks") ?: JSONArray()' not in source


def test_background_worker_rejects_malformed_queue_items_and_missing_identity():
    source = _source()
    assert "malformed task-queue item" in source
    assert "rawTaskId !is String || rawCapability !is String" in source
    assert "rawTaskId.isBlank() || rawCapability.isBlank()" in source
    assert "required identity or capability" in source
    assert "optJSONObject(index) ?: continue" not in source

def test_android_task_update_notifications_use_validated_strict_fields():
    source = _source()
    assert "AndroidClaimProtocol.parseUpdates(body)" in source
    assert "updates.getJSONObject(index)" in source
    assert "task.getString(\"task_id\")" in source
    assert "task.getString(\"goal\")" in source
    assert "updates.optJSONObject(index) ?: continue" not in source
    assert 'task.optString("goal", "VOSI task")' not in source
