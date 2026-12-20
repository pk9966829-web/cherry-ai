"""Source-level safety contracts for Android background task execution and receipt signing.

These tests supplement JVM tests; they do not replace an Android build or physical-device acceptance.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANDROID = ROOT / "android/app/src/main/java/com/vosi/companion"
WORKER = ANDROID / "VosiBackgroundTaskWorker.kt"
CLAIM_PROTOCOL = ANDROID / "AndroidClaimProtocol.kt"
RECEIPT_PROTOCOL = ANDROID / "AndroidReceiptProtocol.kt"
CREDENTIAL_STORE = ANDROID / "DeviceCredentialStore.kt"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_background_worker_disables_redirects_before_sending_device_credentials():
    source = _read(WORKER)
    assert "connection.instanceFollowRedirects = false" in source
    assert "unexpected redirect" in source


def test_background_worker_bounds_response_body_size():
    source = _read(WORKER)
    assert "1_048_576" in source
    assert "response exceeded the 1 MiB safety limit" in source


def test_background_worker_uses_a_finite_retry_budget():
    source = _read(WORKER)
    assert "MAX_BACKGROUND_ATTEMPTS = 5" in source
    assert "runAttemptCount + 1 >= MAX_BACKGROUND_ATTEMPTS" in source
    assert "return Result.failure()" in source


def test_background_actions_require_a_live_claim_heartbeat():
    source = _read(WORKER)
    assert "withClaimHeartbeat(" in source
    assert "leaseLost.set(true)" in source
    assert "if (leaseLost.get())" in source
    assert "heartbeat.join(" in source


def test_background_worker_retries_transient_task_claim_failures():
    source = _read(WORKER)
    assert "if (claimCode == 404 || claimCode == 409) continue" in source
    assert "if (claimCode !in 200..299)" in source
    assert "CHERRY AI could not claim the queued task" in source
    assert "if (claimCode !in 200..299) continue" not in source


def test_queue_and_claim_payloads_are_validated_by_the_shared_protocol():
    worker = _read(WORKER)
    protocol = _read(CLAIM_PROTOCOL)
    assert "AndroidClaimProtocol.parseQueue(body)" in worker
    assert "AndroidClaimProtocol.parseClaim(claimBody, queued" in worker
    assert "MAX_QUEUE_ITEMS = 100" in protocol
    assert "duplicate step" in protocol
    assert 'strictString(step, "target_platform"' in protocol
    assert 'rawAttempt is Int || rawAttempt is Long' in protocol
    assert "receipt_context" in protocol


def test_claim_renewal_is_bound_to_step_and_attempt_generation():
    worker = _read(WORKER)
    protocol = _read(CLAIM_PROTOCOL)
    assert "AndroidClaimProtocol.validateRenewal(response, stepId, claimAttempt)" in worker
    assert 'strictString(claim, "step_id"' in protocol
    assert 'claim_attempt' in protocol


def test_task_updates_are_strictly_validated_before_notifications():
    worker = _read(WORKER)
    protocol = _read(CLAIM_PROTOCOL)
    assert "AndroidClaimProtocol.parseUpdates(body)" in worker
    assert "MAX_UPDATE_ITEMS = 100" in protocol
    assert "Task updates contain a duplicate task" in protocol
    assert "Task update contains an unknown state" in protocol


def test_android_capability_arguments_are_checked_before_device_side_effects():
    worker = _read(WORKER)
    protocol = _read(CLAIM_PROTOCOL)
    assert worker.index("AndroidClaimProtocol.validateArguments(capability, args)") < worker.index("when (capability)")
    assert 'exact(setOf("volume"))' in protocol
    assert 'exact(setOf("app_label"))' in protocol
    assert 'exact(setOf("name"))' in protocol
    assert 'exact(emptySet())' in protocol
    assert 'integer("minute", 0, 59)' in protocol


def test_invalid_android_arguments_are_reported_against_the_active_claim():
    worker = _read(WORKER)
    assert "val result = try {" in worker
    assert "AndroidClaimProtocol.validateArguments(capability, args)" in worker
    assert 'put("success", false).put("verified", false)' in worker


def test_android_receipt_result_requires_server_success_envelope():
    worker = _read(WORKER)
    assert "validateSuccessEnvelope(resultBody)" in worker
    assert "Could not save the task receipt" in worker


def test_screen_observation_evidence_fits_the_signed_receipt_budget():
    worker = _read(WORKER)
    assert "safeSnapshot.toString().length <= 7_000" in worker


def test_receipt_canonical_json_uses_python_compatible_utf8_rules():
    source = _read(RECEIPT_PROTOCOL)
    assert "StandardCharsets.UTF_8" in source
    assert "sortedWith(Comparator(::compareCodePoints))" in source
    assert "ensure_ascii=False" in source
    assert "allow_nan=False" in source
    assert "pythonFloat(value)" in source


def test_receipt_payload_schema_is_exact_and_bounded():
    source = _read(RECEIPT_PROTOCOL)
    assert "actual == receiptFields" in source
    assert "bytes.size <= 9_000" in source
    assert "expiresAt - issuedAt <= 300" in source
    assert "digest.all { it in \"0123456789abcdef\" }" in source


def test_device_credential_store_signs_only_validated_canonical_bytes():
    source = _read(CREDENTIAL_STORE)
    assert "AndroidReceiptProtocol.signingBytes(payload)" in source
    assert "signer.update(canonical)" in source
    assert "AndroidReceiptProtocol.canonicalBytes(completeReceipt).size <= 10_000" in source


def test_android_notifications_use_stable_task_scoped_identity():
    source = _read(WORKER)
    assert 'manager.notify("cherry-task:$taskId", 0, notification)' in source
    assert "manager.notify(title.hashCode(), notification)" not in source


def test_android_notification_ledger_is_task_and_state_scoped():
    source = _read(WORKER)
    assert 'val ledgerKey = "terminal_state:$taskId"' in source
    assert 'preferences.getString(ledgerKey, null) == state' in source


def test_android_notification_ledger_commits_only_after_successful_notify():
    source = _read(WORKER)
    notify = source.index('if (!postStatus(taskId, title, detail, state == "completed"))')
    commit = source.index('preferences.edit().putString(ledgerKey, state).commit()')
    assert notify < commit
    assert 'if (!preferences.edit().putString(ledgerKey, state).commit())' in source


def test_android_denied_notification_permission_does_not_mark_delivery():
    source = _read(WORKER)
    assert 'private fun postStatus(taskId: String, title: String, detail: String, completed: Boolean = false): Boolean' in source
    assert 'catch (_: SecurityException)' in source
    assert '            false' in source
    assert 'if (!postStatus(taskId, title, detail, state == "completed"))' in source


def test_android_terminal_notification_prefers_explicit_error_details():
    source = _read(WORKER)
    assert 'val taskError = task.optString("error")' in source
    assert 'if (error.isNotBlank()) detail = error' in source
    assert 'if (taskError.isBlank()' in source


def test_android_immediate_sync_does_not_replace_active_execution():
    source = _read(WORKER)
    assert '"vosi-background-task-immediate", ExistingWorkPolicy.KEEP, request' in source
    assert '"vosi-background-task-immediate", ExistingWorkPolicy.REPLACE, request' not in source



def test_signed_receipt_submission_retries_same_payload_with_bounded_attempts():
    source = _read(WORKER)
    assert "RESULT_SUBMISSION_ATTEMPTS = 3" in source
    assert "submitResultWithRetry(" in source
    assert "request(baseUrl, path, \"POST\", token, body)" in source
    assert "code !in setOf(408, 425, 429) && code < 500" in source
    assert "Thread.currentThread().interrupt()" in source
    assert "RECEIPT_LIFETIME_SECONDS = 300" in source


def test_android_worker_validates_success_after_retryable_receipt_acknowledgement():
    source = _read(WORKER)
    submission = source.index("submitResultWithRetry(")
    acknowledgement = source.index("validateSuccessEnvelope(resultBody)", submission)
    assert submission < acknowledgement
    assert "Could not save the task receipt" in source


def test_android_signed_receipt_is_encrypted_and_committed_before_submission():
    store = _read(ANDROID / "DeviceCredentialStore.kt")
    worker = _read(WORKER)
    assert 'PENDING_AAD = "cherry-ai-pending-receipt-v1"' in store
    assert 'Cipher.getInstance("AES/GCM/NoPadding")' in store
    assert "cipher.updateAAD(PENDING_AAD.toByteArray(Charsets.UTF_8))" in store
    assert ".putString(PENDING_CIPHERTEXT" in store and ".commit()" in store
    assert worker.index("DeviceCredentialStore.savePendingReceipt(") < worker.index("submitPendingReceipt(baseUrl, token, storedCredential)")


def test_android_worker_recovers_pending_receipt_before_claiming_new_tasks():
    worker = _read(WORKER)
    assert worker.index("submitPendingReceipt(baseUrl, token, credential)") < worker.index("executeAvailableTasks(baseUrl, token)")


def test_android_pending_receipt_is_bound_to_pairing_and_exact_claim():
    store = _read(ANDROID / "DeviceCredentialStore.kt")
    assert 'record.optString("account_id") != accountId' in store
    assert 'record.optString("device_id") != deviceId' in store
    assert 'record.getString("path") == "/agent/tasks/$taskId/steps/$stepId/result"' in store
    assert 'body.optInt("claim_attempt", -1) == record.getInt("claim_attempt")' in store


def test_android_pending_receipt_is_cleared_only_after_valid_acknowledgement():
    worker = _read(WORKER)
    store = _read(ANDROID / "DeviceCredentialStore.kt")
    ack = worker.index("AndroidClaimProtocol.validateSuccessEnvelope(response)", worker.index("private fun submitPendingReceipt"))
    clear = worker.index("DeviceCredentialStore.clearPendingReceipt", ack)
    assert ack < clear
    assert 'if (pending.optString("receipt_id") != receiptId) return' in store


def test_android_pending_receipt_storage_is_bounded_and_authenticated():
    store = _read(ANDROID / "DeviceCredentialStore.kt")
    assert "16_384" in store
    assert "Pending Android receipt failed authenticated decryption" in store
    assert "PENDING_AAD" in store


def test_android_worker_persists_server_claim_account_before_receipt_recovery():
    worker = _read(WORKER)
    bind = worker.index('storedCredential.put("account_id", claimed.accountId)')
    credential_write = worker.index("DeviceCredentialStore.save(applicationContext, storedCredential.toString())", bind)
    receipt_write = worker.index("DeviceCredentialStore.savePendingReceipt(", credential_write)
    assert bind < credential_write < receipt_write
    assert 'credential.optString("user_id", credential.optString("account_id", ""))' in worker


def test_android_worker_reconciles_late_committed_receipts_through_exact_signed_replay():
    worker = _read(WORKER)
    assert "submitPendingReceipt(baseUrl, token, credential)" in worker
    assert "DeviceCredentialStore.clearPendingReceipt(applicationContext, pending.getString(\"receipt_id\"))" in worker
    assert "AndroidClaimProtocol.validateSuccessEnvelope(response)" in worker
