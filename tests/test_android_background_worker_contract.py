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


def test_android_task_notifications_use_stable_task_scoped_identity():
    source = _source()
    assert 'manager.notify("cherry-task:$taskId", 0, notification)' in source
    assert "manager.notify(title.hashCode(), notification)" not in source


def test_android_task_notification_ledger_is_task_and_state_scoped():
    source = _source()
    assert 'val ledgerKey = "terminal_state:$taskId"' in source
    assert 'preferences.getString(ledgerKey, null) == state' in source


def test_android_task_notification_ledger_commits_only_after_successful_notify():
    source = _source()
    notify = source.index('if (!postStatus(taskId, title, detail, state == "completed"))')
    commit = source.index('preferences.edit().putString(ledgerKey, state).commit()')
    assert notify < commit
    assert 'if (!preferences.edit().putString(ledgerKey, state).commit())' in source


def test_android_denied_notification_permission_does_not_mark_delivery():
    source = _source()
    assert 'private fun postStatus(taskId: String, title: String, detail: String, completed: Boolean = false): Boolean' in source
    assert 'catch (_: SecurityException)' in source
    assert '            false' in source
    assert 'if (!postStatus(taskId, title, detail, state == "completed"))' in source


def test_android_terminal_notification_prefers_explicit_error_details():
    source = _source()
    assert 'val taskError = task.optString("error")' in source
    assert 'if (error.isNotBlank()) detail = error' in source
    assert 'if (taskError.isBlank()' in source


def test_android_immediate_sync_does_not_replace_active_execution():
    source = _source()
    assert '"vosi-background-task-immediate", ExistingWorkPolicy.KEEP, request' in source
    assert '"vosi-background-task-immediate", ExistingWorkPolicy.REPLACE, request' not in source
