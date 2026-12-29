"""Static integration contracts for the Android companion.

These tests do not replace Gradle or physical-device tests. They guard critical
manifest, permission, privacy, credential, endpoint and background-worker
contracts against accidental source regressions.
"""
from pathlib import Path
import json
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
ANDROID = ROOT / "android" / "app"
ANDROID_NS = "{http://schemas.android.com/apk/res/android}"


def source(path: str) -> str:
    return (ANDROID / "src" / "main" / path).read_text(encoding="utf-8")


def test_android_identity_and_manifest_permissions_are_preserved():
    gradle = (ANDROID / "build.gradle.kts").read_text(encoding="utf-8")
    manifest = ET.parse(ANDROID / "src/main/AndroidManifest.xml").getroot()
    app = manifest.find("application")
    assert 'applicationId = "com.vosi.companion"' in gradle
    assert 'minSdk = 26' in gradle
    assert app is not None
    assert app.get(ANDROID_NS + "label") == "CHERRY AI"
    assert app.get(ANDROID_NS + "allowBackup") == "false"
    declared = {node.get(ANDROID_NS + "name") for node in manifest.findall("uses-permission")}
    assert {
        "android.permission.INTERNET", "android.permission.ACCESS_NETWORK_STATE",
        "android.permission.CAMERA", "android.permission.RECORD_AUDIO",
        "android.permission.READ_CONTACTS", "android.permission.CALL_PHONE",
        "android.permission.POST_NOTIFICATIONS",
    } <= declared


def test_accessibility_and_notification_services_are_permission_bound():
    manifest = ET.parse(ANDROID / "src/main/AndroidManifest.xml").getroot()
    services = {node.get(ANDROID_NS + "name"): node for node in manifest.findall("./application/service")}
    screen = services[".CherryScreenUnderstandingService"]
    assert screen.get(ANDROID_NS + "permission") == "android.permission.BIND_ACCESSIBILITY_SERVICE"
    assert screen.get(ANDROID_NS + "exported") == "true"
    assert screen.find("meta-data") is not None
    notification = services[".WhatsAppNotificationListener"]
    assert notification.get(ANDROID_NS + "permission") == "android.permission.BIND_NOTIFICATION_LISTENER_SERVICE"
    assert notification.get(ANDROID_NS + "exported") == "false"
    config = ET.parse(ANDROID / "src/main/res/xml/cherry_screen_understanding_service.xml").getroot()
    assert config.get(ANDROID_NS + "canRetrieveWindowContent") == "true"
    assert config.get(ANDROID_NS + "canPerformGestures") == "false"
    assert config.get(ANDROID_NS + "canRequestFilterKeyEvents") == "false"


def test_sensitive_android_capabilities_are_permission_and_setting_gated():
    foundation = source("java/com/vosi/companion/AndroidDeviceFoundation.kt")
    assert "hasPermission(context, Manifest.permission.READ_CONTACTS)" in foundation
    assert "hasPermission(context, Manifest.permission.CALL_PHONE)" in foundation
    assert "packageManager.hasSystemFeature(PackageManager.FEATURE_TELEPHONY)" in foundation
    assert "WhatsAppNotificationListener.isNotificationAccessEnabled(context)" in foundation
    assert "if (CherryScreenUnderstandingService.isEnabled(context))" in foundation
    gated = foundation.split("if (CherryScreenUnderstandingService.isEnabled(context))", 1)[1]
    assert '"screen.observe"' in gated
    assert '"device.ui.click_named_element"' in gated


def test_screen_observation_excludes_sensitive_inputs_and_bounds_collection():
    service = source("java/com/vosi/companion/CherryScreenUnderstandingService.kt")
    assert "containsPasswordField(root, 0)" in service
    assert "clearLatestObservation(this)" in service
    assert "node.isEditable" in service
    for token in ('viewId.contains("password")', 'viewId.contains("pin")',
                  'viewId.contains("otp")', 'viewId.contains("secret")'):
        assert token in service
    assert "MAX_NODES = 100" in service
    assert "MAX_DEPTH = 24" in service
    assert "MAX_LABEL_CHARS = 300" in service
    assert "override fun onInterrupt()" in service
    assert "override fun onDestroy()" in service


def test_semantic_click_revalidates_exact_unique_enabled_target():
    service = source("java/com/vosi/companion/CherryScreenUnderstandingService.kt")
    worker = source("java/com/vosi/companion/VosiBackgroundTaskWorker.kt")
    assert "root.packageName?.toString() != expectedPackageName" in service
    assert "matches.size != 1" in service
    assert "node.isEnabled && node.isClickable" in service
    assert "node.isEditable" in service
    assert 'args.keys().asSequence().toSet() == setOf("name")' in worker
    assert "age in 0L..20_000L" in worker
    assert "CherryScreenUnderstandingService.clickLabel(applicationContext, name, packageName)" in worker


def test_device_credentials_are_keystore_encrypted_and_cleared_on_disconnect():
    store = source("java/com/vosi/companion/DeviceCredentialStore.kt")
    assert 'Cipher.getInstance("AES/GCM/NoPadding")' in store
    assert '"AndroidKeyStore"' in store
    assert "KeyGenParameterSpec.Builder" in store
    clear = store.split("fun clear(context: Context)", 1)[1].split("fun signingPublicKeyPem", 1)[0]
    assert "edit().clear().apply()" in clear
    assert "keyStore.deleteEntry(SIGNING_ALIAS)" in clear
    assert "keyStore.deleteEntry(KEY_ALIAS)" in clear


def test_backend_url_policy_requires_https_outside_private_networks():
    foundation = source("java/com/vosi/companion/AndroidDeviceFoundation.kt")
    endpoint = foundation.split("internal object DeviceBackendEndpoint", 1)[1]
    assert 'scheme == "http" || scheme == "https"' in endpoint
    assert 'if (scheme == "http")' in endpoint
    assert "isLocalOrPrivateHost(host!!)" in endpoint
    assert 'host == "localhost"' in endpoint
    assert 'host.startsWith("127.")' not in endpoint
    assert "values[0] == 127" in endpoint
    assert "uri.query.isNullOrBlank()" in endpoint
    assert "values[0] == 10" in endpoint
    assert "values[0] == 192 && values[1] == 168" in endpoint
    assert "values[0] == 172 && values[1] in 16..31" in endpoint
    assert "uri.userInfo.isNullOrBlank()" in endpoint


def test_background_worker_is_bounded_and_fails_safely_on_auth_loss():
    worker = source("java/com/vosi/companion/VosiBackgroundTaskWorker.kt")
    assert "DeviceCredentialStore.load(applicationContext) ?: return Result.success()" in worker
    assert "heartbeatCode == 401 || heartbeatCode == 403" in worker
    assert "Result.retry()" in worker
    assert "tasks.take(3)" in worker
    protocol = source("java/com/vosi/companion/AndroidClaimProtocol.kt")
    assert "private const val MAX_QUEUE_ITEMS = 100" in protocol
    assert "tasks.length() <= MAX_QUEUE_ITEMS" in protocol
    for capability in ('"device.alarm.create"', '"device.volume.set"',
                       '"device.android.app.launch"', '"screen.observe"',
                       '"device.ui.click_named_element"'):
        assert capability in protocol


def test_android_app_startup_schedules_persistent_work_and_pairing_stores_securely():
    app = source("java/com/vosi/companion/VosiApplication.kt")
    store = source("java/com/vosi/companion/DeviceCredentialStore.kt")
    worker = source("java/com/vosi/companion/VosiBackgroundTaskWorker.kt")
    assert "VosiBackgroundTaskScheduler.ensureScheduled(this)" in app
    assert "VosiBackgroundTaskScheduler.ensureScheduled(context)" in store
    assert "DeviceCredentialStore.load(applicationContext)" in worker


def test_android_companion_profile_is_in_machine_inventory():
    inventory = json.loads((ROOT / "screen ai/public/capability-inventory.json").read_text(encoding="utf-8"))
    profiles = {profile for capability in inventory["capabilities"] for profile in capability["profiles"]}
    assert "android-companion" in profiles
    capability = next(item for item in inventory["capabilities"] if "android-companion" in item["profiles"])
    assert capability["manual_required"]


def test_android_voice_session_is_single_flight_and_checks_recognition_availability():
    activity = source("java/com/vosi/companion/MainActivity.kt")
    assert "@Volatile private var voiceRecognitionPending = false" in activity
    assert "@Volatile private var voiceTurnInProgress = false" in activity
    assert "if (voiceRecognitionPending || voiceTurnInProgress)" in activity
    assert "intent.resolveActivity(packageManager) == null" in activity
    assert "voiceRecognitionPending = true" in activity
    assert "voiceRecognitionPending = false" in activity
    assert "if (voiceTurnInProgress) return" in activity


def test_android_voice_permission_denial_restores_controls_and_explains_settings():
    activity = source("java/com/vosi/companion/MainActivity.kt")
    assert "voicePermission -> {" in activity
    assert "voiceConversationButton.isEnabled = true" in activity
    assert "Microphone permission was not granted." in activity
    assert "enable it in Android Settings" in activity


def test_android_voice_network_completion_cannot_update_destroyed_activity():
    activity = source("java/com/vosi/companion/MainActivity.kt")
    assert "val sessionGeneration = voiceSessionGeneration" in activity
    assert "sessionGeneration != voiceSessionGeneration || isFinishing" in activity
    assert "voiceSessionGeneration += 1" in activity
    assert "Voice conversation failed. Check your connection and pairing, then try again." in activity
    assert "Voice conversation failed: ${error.message" not in activity


def test_android_voice_cancelled_or_empty_recognition_restores_retryable_controls():
    activity = source("java/com/vosi/companion/MainActivity.kt")
    result = activity.split("override fun onActivityResult", 1)[1].split("private fun sendVoiceTurn", 1)[0]
    assert "voiceRecognitionPending = false" in result
    assert "if (!isFinishing) voiceConversationButton.isEnabled = true" in result
    assert "if (resultCode != RESULT_OK)" in result
    assert "Voice input was cancelled or unavailable." in result
    assert "if (transcript.isBlank())" in result
    assert "I did not catch that. Please try speaking again." in result
    assert result.index("if (transcript.isBlank())") < result.index("sendVoiceTurn(transcript)")


def test_android_voice_turn_has_bounded_network_timeouts_and_recovers_controls():
    activity = source("java/com/vosi/companion/MainActivity.kt")
    request = activity.split("private fun requestDeviceApi", 1)[1].split("private fun pairPhoneDevice", 1)[0]
    voice = activity.split("private fun sendVoiceTurn", 1)[1].split("private fun reviewOriginTaskApprovals", 1)[0]
    assert "connection.connectTimeout = 10000" in request
    assert "connection.readTimeout = readTimeoutMs" in request
    assert "readTimeoutMs = 45000" in voice
    assert "voiceTurnInProgress = false" in voice
    assert "voiceConversationButton.isEnabled = true" in voice
    assert "Voice conversation failed. Check your connection and pairing, then try again." in voice


def test_android_voice_tts_and_pending_network_callbacks_are_cleaned_up_with_activity_lifecycle():
    activity = source("java/com/vosi/companion/MainActivity.kt")
    pause = activity.split("override fun onPause()", 1)[1].split("private fun showPhoneBatteryStatus", 1)[0]
    destroy = activity.split("override fun onDestroy()", 1)[1].split("private fun disconnectPhoneDevice", 1)[0]
    assert "activityResumed = false" in pause
    assert "stopCompanionSpeech()" in pause
    assert "voiceSessionGeneration += 1" in destroy
    assert "voiceRecognitionPending = false" in destroy
    assert "voiceTurnInProgress = false" in destroy
    assert "stopCompanionSpeech()" in destroy
    assert "textToSpeech?.shutdown()" in destroy
    assert "textToSpeech = null" in destroy
    assert "textToSpeechReady = false" in destroy



def test_android_voice_turn_reuses_persisted_id_for_safe_retry():
    activity = source("java/com/vosi/companion/MainActivity.kt")
    voice = activity.split("private fun sendVoiceTurn", 1)[1].split("private fun reviewOriginTaskApprovals", 1)[0]
    assert "UUID.randomUUID().toString()" in activity
    assert 'getString("pending_voice_transcript", null)' in voice
    assert 'getString("pending_voice_request_id", null)' in voice
    assert 'putString("pending_voice_transcript", transcript)' in voice
    assert 'putString("pending_voice_request_id", newId)' in voice
    assert '.put("request_id", requestId)' in voice
    assert 'remove("pending_voice_request_id")' in voice
    assert 'remove("pending_voice_transcript")' in voice
    assert '.commit()' in voice


def test_android_voice_retry_id_is_only_cleared_after_a_successful_response():
    activity = source("java/com/vosi/companion/MainActivity.kt")
    voice = activity.split("private fun sendVoiceTurn", 1)[1].split("private fun reviewOriginTaskApprovals", 1)[0]
    assert voice.index('if (code !in 200..299 || !response.optBoolean("success"))') < voice.index('remove("pending_voice_request_id")')
    assert "catch (_: Exception)" in voice
    assert voice.index('remove("pending_voice_request_id")') < voice.index("runOnUiThread {")


def test_android_voice_tts_uses_audio_focus_and_releases_it_on_completion_or_interruption():
    activity = source("java/com/vosi/companion/MainActivity.kt")
    assert "AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)" in activity
    assert "AudioAttributes.USAGE_ASSISTANT" in activity
    assert "AudioAttributes.CONTENT_TYPE_SPEECH" in activity
    assert "audioManager.requestAudioFocus(request)" in activity
    assert "audioManager.abandonAudioFocusRequest(request)" in activity
    assert "override fun onDone(utteranceId: String?)" in activity
    assert "override fun onError(utteranceId: String?)" in activity
    assert "override fun onStop(utteranceId: String?, interrupted: Boolean)" in activity
    assert "activeSpeechUtteranceId != utteranceId" in activity
    assert "activeSpeechUtteranceId = null" in activity
    assert "focusChange == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT" in activity
    assert "runOnUiThread { stopCompanionSpeech() }" in activity


def test_android_talking_to_cherry_ai_interrupts_current_tts_before_listening():
    activity = source("java/com/vosi/companion/MainActivity.kt")
    start = activity.split("private fun startVoiceConversation()", 1)[1].split("private fun showPhoneBatteryStatus", 1)[0]
    assert "stopCompanionSpeech()" in start
    assert "speakCompanionSpeech(pending," in activity
    assert "private fun speakCompanionSpeech(text: String, utteranceId: String)" in activity
    assert "textToSpeech?.speak(answer" not in activity
    assert "textToSpeech?.speak(message" not in activity


def test_android_loopback_http_policy_parses_numeric_ipv4_instead_of_prefix_matching():
    foundation = source("java/com/vosi/companion/AndroidDeviceFoundation.kt")
    endpoint = foundation.split("internal object DeviceBackendEndpoint", 1)[1]
    assert 'host.startsWith("127.")' not in endpoint
    assert "octets.size != 4" in endpoint
    assert "part.any { !it.isDigit() }" in endpoint
    assert "values[0] == 127" in endpoint
    assert "values[0] == 10" in endpoint
    assert "values[0] == 192 && values[1] == 168" in endpoint
    assert "values[0] == 172 && values[1] in 16..31" in endpoint


def test_android_task_receipts_include_claim_generation_and_terminal_skips_notify():
    activity = source("java/com/vosi/companion/MainActivity.kt")
    worker = source("java/com/vosi/companion/VosiBackgroundTaskWorker.kt")
    assert activity.count('"claim_attempt", step.optInt("attempt_count", 0)') >= 2
    assert worker.count('"claim_attempt", claimAttempt') >= 2
    assert '"completed", "failed", "cancelled", "skipped"' in worker


def test_android_background_worker_stops_after_bounded_retry_budget():
    worker = source("java/com/vosi/companion/VosiBackgroundTaskWorker.kt")
    assert "private const val MAX_BACKGROUND_ATTEMPTS = 5" in worker
    assert "runAttemptCount + 1 >= MAX_BACKGROUND_ATTEMPTS" in worker
    assert "return Result.failure()" in worker
    assert "CHERRY AI background sync paused" in worker
    assert "return Result.retry()" in worker

 
def test_android_background_task_notifications_use_cherry_ai_product_identity():
    worker = source("java/com/vosi/companion/VosiBackgroundTaskWorker.kt")
    assert '"CHERRY AI needs you to reconnect this phone"' in worker
    assert 'if (completed) "CHERRY AI task completed" else title' in worker
    assert '"CHERRY AI alarm"' in worker
    assert '"CHERRY AI background tasks"' in worker
    assert '"VOSI task completed"' not in worker

 

def test_android_background_worker_validates_actual_claim_before_side_effects():
    worker = source("java/com/vosi/companion/VosiBackgroundTaskWorker.kt")
    protocol = source("java/com/vosi/companion/AndroidClaimProtocol.kt")
    assert "AndroidClaimProtocol.parseClaim(claimBody, queued, storedCredential.optString(\"device_id\"))" in worker
    guard = protocol.split("fun parseClaim", 1)[1].split("fun validateRenewal", 1)[0]
    assert "require(stepId == queued.stepId)" in guard
    assert "require(capability == queued.capability)" in guard
    assert 'require(platform == "android")' in guard
    assert "require(capability in backgroundCapabilities)" in guard
    assert "rawAttempt is Int || rawAttempt is Long" in guard
    assert "require(attempt in 1..Int.MAX_VALUE.toLong())" in guard


def test_android_background_authenticated_requests_never_follow_redirects():
    worker = source("java/com/vosi/companion/VosiBackgroundTaskWorker.kt")
    request = worker.split("private fun request(", 1)[1].split("private fun segment", 1)[0]
    assert "connection.instanceFollowRedirects = false" in request
    assert "if (code in 300..399) throw IOException" in request
    assert "Authorization" in request


def test_android_background_http_responses_are_size_bounded():
    worker = source("java/com/vosi/companion/VosiBackgroundTaskWorker.kt")
    request = worker.split("private fun request(", 1)[1].split("private fun segment", 1)[0]
    assert "output.length + count > 1_048_576" in request
    assert "CHERRY AI backend response exceeded the 1 MiB safety limit." in request
    assert "reader.read(buffer)" in request





def test_android_background_worker_renews_active_claim_and_fails_closed_on_lost_lease():
    worker = source("java/com/vosi/companion/VosiBackgroundTaskWorker.kt")
    protocol = source("java/com/vosi/companion/AndroidClaimProtocol.kt")
    heartbeat = worker.split("private fun <T> withClaimHeartbeat(", 1)[1].split("private fun submitResultWithRetry(", 1)[0]
    renewal = protocol.split("fun validateRenewal", 1)[1].split("fun parseUpdates", 1)[0]
    assert "Thread.sleep(60_000L)" in heartbeat
    assert "segment(taskId)" in heartbeat and "segment(stepId)" in heartbeat
    assert 'put("claim_attempt", claimAttempt)' in heartbeat
    assert "AndroidClaimProtocol.validateRenewal(response, stepId, claimAttempt)" in heartbeat
    assert 'strictString(claim, "step_id", 1, 128) == stepId' in renewal
    assert 'val raw = claim.opt("claim_attempt")' in renewal
    assert "(raw is Int || raw is Long)" in renewal
    assert "leaseLost.set(true)" in heartbeat
    assert "Android action outcome is uncertain" in heartbeat
    assert "heartbeat.interrupt()" in heartbeat
    assert "heartbeat.join(35_000L)" in heartbeat
    assert "withClaimHeartbeat(" in worker.split("val result = try", 1)[1].split("catch (error", 1)[0]
