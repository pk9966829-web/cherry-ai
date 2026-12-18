package com.vosi.companion

import android.app.AlarmManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.media.AudioManager
import android.os.Build
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.util.Calendar
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

private const val MAX_BACKGROUND_ATTEMPTS = 5

/**
 * Best-effort persistent task polling for low-risk Android-local actions.
 * WorkManager persists the schedule across process death and device reboot.
 * Android still controls execution timing; force-stop and battery policies can pause it.
 */
class VosiBackgroundTaskWorker(
    appContext: Context,
    workerParams: WorkerParameters
) : Worker(appContext, workerParams) {

    override fun doWork(): Result {
        val credential = DeviceCredentialStore.load(applicationContext) ?: return Result.success()
        return try {
            val baseUrl = credential.getString("backend_url").trimEnd('/')
            val deviceId = credential.getString("device_id")
            val token = credential.getString("device_token")
            val (heartbeatCode, heartbeatBody) = request(
                baseUrl, "/agent/devices/${segment(deviceId)}/heartbeat", "POST", token
            )
            if (heartbeatCode == 401 || heartbeatCode == 403) {
                postStatus("CHERRY AI needs you to reconnect this phone", "Open CHERRY AI and pair this phone again.")
                return Result.success()
            }
            if (heartbeatCode !in 200..299 || !JSONObject(heartbeatBody).optBoolean("success")) {
                throw IOException("CHERRY AI backend heartbeat failed (HTTP $heartbeatCode).")
            }
            executeAvailableTasks(baseUrl, token)
            publishTaskUpdates(baseUrl, token)
            Result.success()
        } catch (_: IOException) {
            retryOrFail()
        } catch (_: Exception) {
            retryOrFail()
        }
    }

    private fun retryOrFail(): Result {
        if (runAttemptCount + 1 >= MAX_BACKGROUND_ATTEMPTS) {
            try {
                postStatus(
                    "CHERRY AI background sync paused",
                    "Background sync stopped after repeated errors. Open CHERRY AI to reconnect or retry."
                )
            } catch (_: Exception) {
                // Notification failure must not reset the retry budget.
            }
            return Result.failure()
        }
        return Result.retry()
    }

    private fun executeAvailableTasks(baseUrl: String, token: String) {
        val (code, body) = request(baseUrl, "/agent/tasks/available", "GET", token)
        if (code !in 200..299) throw IOException("Task queue unavailable (HTTP $code).")
        val queue = JSONObject(body)
        val tasks = queue.optJSONArray("tasks")
            ?: throw IOException("CHERRY AI returned an invalid task-queue response.")
        if (tasks.length() > 100) {
            throw IOException("CHERRY AI task queue exceeded the supported item limit.")
        }
        for (index in 0 until minOf(tasks.length(), 3)) {
            val task = tasks.optJSONObject(index)
                ?: throw IOException("CHERRY AI returned a malformed task-queue item.")
            val rawTaskId = task.opt("task_id")
            val rawCapability = task.opt("capability")
            if (rawTaskId !is String || rawCapability !is String ||
                rawTaskId.isBlank() || rawCapability.isBlank()) {
                throw IOException("CHERRY AI returned a task without its required identity or capability.")
            }
            val taskId = rawTaskId
            val queuedCapability = rawCapability
            if (queuedCapability !in setOf("device.alarm.create", "device.volume.set", "device.android.app.launch", "screen.observe", "device.ui.click_named_element")) continue
            val (claimCode, claimBody) = request(baseUrl, "/agent/tasks/${segment(taskId)}/claim", "POST", token)
            // A stale queue snapshot is an expected race, not a worker failure.
            // Transient server/rate-limit/auth failures must reach WorkManager's
            // bounded retry path instead of being silently reported as success.
            if (claimCode == 404 || claimCode == 409) continue
            if (claimCode !in 200..299) {
                throw IOException("CHERRY AI could not claim the queued task (HTTP $claimCode).")
            }
            val step = JSONObject(claimBody).optJSONObject("step")
                ?: throw IOException("CHERRY AI returned an invalid task-claim response.")
            val stepId = step.optString("step_id")
            val capability = step.optString("capability")
            val claimAttempt = step.optInt("attempt_count", 0)
            // The queue listing is only a snapshot. Validate the server's actual
            // claim response before dispatching any Android-side effect. If the
            // claimed step is for a foreground-only capability, leave its claim
            // untouched so it can expire and be picked up by the appropriate client.
            if (stepId.isBlank() || claimAttempt < 1 ||
                capability !in setOf("device.alarm.create", "device.volume.set",
                    "device.android.app.launch", "screen.observe", "device.ui.click_named_element") ||
                step.optString("target_platform") != "android") {
                postStatus(
                    "CHERRY AI task needs foreground execution",
                    "A claimed task is not supported by background sync. Open CHERRY AI to continue."
                )
                continue
            }
            val result = try {
                val args = step.optJSONObject("arguments") ?: JSONObject()
                val (confirmation, screenObservation) = withClaimHeartbeat(
                    baseUrl, token, taskId, stepId, claimAttempt
                ) {
                    val screenObservation = if (capability == "screen.observe") observePhoneScreen() else null
                    val confirmation = when (capability) {
                    "device.android.app.launch" -> launchPhoneApp(args)
                    "device.volume.set" -> setPhoneVolume(args)
                    "device.alarm.create" -> schedulePhoneAlarm(taskId, args)
                    "screen.observe" -> "Fresh Android Accessibility observation captured."
                    "device.ui.click_named_element" -> clickPhoneElement(args)
                    else -> throw IllegalArgumentException("This Android capability is not supported in background.")
                    }
                    confirmation to screenObservation
                }
                val issuedAt = System.currentTimeMillis() / 1000L
                val arguments = step.optJSONObject("arguments") ?: JSONObject()
                val storedCredential = DeviceCredentialStore.load(applicationContext)
                    ?: throw IllegalStateException("Android device credential is unavailable.")
                val receipt = JSONObject()
                    .put("version", 1)
                    .put("receipt_id", java.util.UUID.randomUUID().toString())
                    .put("account_id", step.optJSONObject("receipt_context")?.optString("account_id", "") ?: "")
                    .put("device_id", storedCredential.optString("device_id"))
                    .put("task_id", taskId).put("step_id", stepId)
                    .put("claim_attempt", claimAttempt)
                    .put("capability", step.optString("capability"))
                    .put("args_sha256", DeviceCredentialStore.argumentsSha256(arguments))
                    .put("success", true).put("verified", true)
                    .put("issued_at", issuedAt).put("expires_at", issuedAt + 120L)
                    .put("evidence", JSONObject().put("confirmation", confirmation)
                        .apply {
                            screenObservation?.let { put("screen_observation", it) }
                        })
                receipt.put("signature", DeviceCredentialStore.signReceipt(receipt))
                JSONObject().put("success", true).put("verified", true)
                    .put("claim_attempt", claimAttempt)
                    .put("receipt", receipt)
            } catch (error: Exception) {
                JSONObject().put("success", false).put("verified", false)
                    .put("claim_attempt", claimAttempt)
                    .put("receipt", JSONObject())
                    .put("error", (error.message ?: "Android background task failed").take(1500))
            }
            val (resultCode, _) = request(
                baseUrl, "/agent/tasks/${segment(taskId)}/steps/${segment(stepId)}/result",
                "POST", token, result
            )
            if (resultCode !in 200..299) throw IOException("Could not save the task receipt (HTTP $resultCode).")
        }
    }

    /**
     * Performs a user-approved exact-label click only on the same fresh foreground
     * app that was observed immediately before execution. The backend has already
     * enforced the high-risk approval digest; this is the local final revalidation.
     */
    private fun clickPhoneElement(args: JSONObject): String {
        require(args.keys().asSequence().toSet() == setOf("name")) {
            "Android UI click accepts only an exact element name."
        }
        val name = args.optString("name").trim()
        require(name.length in 1..160 && name.none { it.code < 32 || it.code in 127..159 }) {
            "Provide one exact visible control label."
        }
        require(!Regex("\\b(delete|remove|purchase|buy|pay|payment|checkout|place\\s+order|submit|send|transfer|publish|post|share|invite|grant|revoke|sign\\s*out|log\\s*out|shutdown|restart|format|reset|install|uninstall|close\\s+account|cancel\\s+subscription)\\b", RegexOption.IGNORE_CASE).containsMatchIn(name)) {
            "This potentially destructive or external action must be completed manually."
        }
        check(CherryScreenUnderstandingService.isEnabled(applicationContext)) {
            "Enable CHERRY AI Screen Understanding in Android Accessibility settings first."
        }
        val snapshot = CherryScreenUnderstandingService.latestObservation(applicationContext)
            ?: throw IllegalStateException("No fresh Android screen observation is available.")
        val packageName = snapshot.optString("package_name")
        val observedAt = snapshot.optLong("observed_at_ms", 0L)
        val age = System.currentTimeMillis() - observedAt
        require(packageName.isNotBlank() && packageName != applicationContext.packageName &&
            observedAt > 0L && age in 0L..20_000L) {
            "The foreground app changed or its screen observation is stale. Observe it again before clicking."
        }
        check(CherryScreenUnderstandingService.clickLabel(applicationContext, name, packageName)) {
            "The exact control was not uniquely available in the observed app; nothing was clicked."
        }
        return "Clicked the exact approved control '$name' in $packageName."
    }

    /**
     * Returns only the bounded, non-editable accessibility snapshot collected by
     * the explicitly enabled service. It must be fresh and the task must already
     * have passed backend approval before this worker can claim it.
     */
    private fun observePhoneScreen(): JSONObject {
        check(CherryScreenUnderstandingService.isEnabled(applicationContext)) {
            "Enable CHERRY AI Screen Understanding in Android Accessibility settings first."
        }
        val snapshot = CherryScreenUnderstandingService.latestObservation(applicationContext)
            ?: throw IllegalStateException("No Android screen observation is available yet.")
        val observedAt = snapshot.optLong("observed_at_ms", 0L)
        val age = System.currentTimeMillis() - observedAt
        require(observedAt > 0L && age in 0L..20_000L) {
            "The Android screen observation is stale. Keep the target screen open and try again."
        }
        require(snapshot.optString("package_name").isNotBlank() &&
            snapshot.optString("package_name") != applicationContext.packageName) {
            "The current screen is not an external application."
        }
        val source = snapshot.optJSONArray("elements") ?: JSONArray()
        require(source.length() <= 100) { "The Android screen snapshot exceeds the element limit." }
        val safeElements = JSONArray()
        for (index in 0 until source.length()) {
            val item = source.optJSONObject(index) ?: continue
            val label = item.optString("label").trim().take(300)
            if (label.isBlank()) continue
            safeElements.put(JSONObject()
                .put("label", label)
                .put("class_name", item.optString("class_name").take(120))
                .put("clickable", item.optBoolean("clickable"))
                .put("enabled", item.optBoolean("enabled")))
        }
        val safeSnapshot = JSONObject()
            .put("schema_version", 1)
            .put("observed_at_ms", observedAt)
            .put("age_ms", age)
            .put("package_name", snapshot.optString("package_name"))
            .put("elements", safeElements)
        require(safeSnapshot.toString().length <= 16_000) {
            "The Android screen snapshot exceeds the response size limit."
        }
        return safeSnapshot
    }

    private fun launchPhoneApp(args: JSONObject): String {
        require(args.keys().asSequence().toSet() == setOf("app_label")) {
            "Android app launch accepts only one exact visible app label."
        }
        val requested = args.optString("app_label").trim()
        require(requested.length in 1..80 &&
            requested.none { it.code < 32 || it.code in 127..159 }) {
            "Provide an installed app's exact visible name."
        }
        val launcherIntent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        val matches = applicationContext.packageManager
            .queryIntentActivities(launcherIntent, android.content.pm.PackageManager.MATCH_DEFAULT_ONLY)
            .filter { it.loadLabel(applicationContext.packageManager).toString().equals(requested, ignoreCase = true) }
            .map { it.activityInfo.packageName }
            .filter { it != applicationContext.packageName }
            .distinct()
        require(matches.size == 1) {
            if (matches.isEmpty()) "No installed app exactly matches '$requested'."
            else "More than one installed app matches '$requested'; use a more specific app name."
        }
        val launchIntent = applicationContext.packageManager.getLaunchIntentForPackage(matches.single())
            ?: throw IllegalStateException("The selected app does not expose a launcher activity.")
        launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        applicationContext.startActivity(launchIntent)
        return "Opened $requested."
    }

    private fun setPhoneVolume(args: JSONObject): String {
        val percent = args.optInt("volume", -1)
        require(percent in 0..100) { "Phone volume must be between 0 and 100." }
        val audio = applicationContext.getSystemService(Context.AUDIO_SERVICE) as AudioManager
        val maxVolume = audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
        val target = (maxVolume * percent / 100.0).toInt()
        audio.setStreamVolume(AudioManager.STREAM_MUSIC, target, 0)
        check(audio.getStreamVolume(AudioManager.STREAM_MUSIC) == target) {
            "Android did not apply the requested volume."
        }
        return "Phone media volume set to $percent%."
    }

    private fun schedulePhoneAlarm(taskId: String, args: JSONObject): String {
        val hour = args.optInt("hour", -1)
        val minute = args.optInt("minute", 0)
        require(hour in 0..23 && minute in 0..59) { "Use a valid 24-hour alarm time." }
        val alarmTime = Calendar.getInstance().apply {
            set(Calendar.HOUR_OF_DAY, hour)
            set(Calendar.MINUTE, minute)
            set(Calendar.SECOND, 0)
            set(Calendar.MILLISECOND, 0)
            if (timeInMillis <= System.currentTimeMillis()) add(Calendar.DAY_OF_YEAR, 1)
        }
        val intent = Intent(applicationContext, VosiAlarmReceiver::class.java).putExtra("title", "CHERRY AI alarm")
        val pending = PendingIntent.getBroadcast(
            applicationContext, taskId.hashCode(), intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val manager = applicationContext.getSystemService(Context.ALARM_SERVICE) as AlarmManager
        manager.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, alarmTime.timeInMillis, pending)
        return "Phone alarm scheduled for ${String.format("%02d:%02d", hour, minute)}."
    }

    private fun publishTaskUpdates(baseUrl: String, token: String) {
        val (code, body) = request(baseUrl, "/agent/tasks/updates", "GET", token)
        if (code !in 200..299) return
        val updates = JSONObject(body).optJSONArray("updates") ?: JSONArray()
        val preferences = applicationContext.getSharedPreferences("vosi_task_notifications", Context.MODE_PRIVATE)
        for (index in 0 until updates.length()) {
            val task = updates.optJSONObject(index) ?: continue
            val state = task.optString("state")
            if (state !in setOf("completed", "failed", "cancelled", "skipped")) continue
            val taskId = task.optString("task_id")
            if (preferences.getString(taskId, null) == state) continue
            val steps = task.optJSONArray("steps") ?: JSONArray()
            var detail = if (state == "completed") "Task completed successfully." else "Task $state."
            for (stepIndex in 0 until steps.length()) {
                val step = steps.optJSONObject(stepIndex) ?: continue
                val receipt = step.optJSONObject("receipt")
                if (receipt != null && receipt.optString("confirmation").isNotBlank()) detail = receipt.optString("confirmation")
                if (step.optString("error").isNotBlank()) detail = step.optString("error")
            }
            postStatus(task.optString("goal", "VOSI task"), detail, state == "completed")
            preferences.edit().putString(taskId, state).apply()
        }
    }

    private fun postStatus(title: String, detail: String, completed: Boolean = false) {
        val channelId = "vosi_background_tasks"
        val manager = applicationContext.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            manager.createNotificationChannel(NotificationChannel(
                channelId, "CHERRY AI background tasks", NotificationManager.IMPORTANCE_DEFAULT
            ))
        }
        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(applicationContext, channelId)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(applicationContext)
        }
        val notification = builder.setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle(if (completed) "CHERRY AI task completed" else title)
            .setContentText(detail)
            .setStyle(Notification.BigTextStyle().bigText("$title\n$detail"))
            .setAutoCancel(true).build()
        try { manager.notify(title.hashCode(), notification) } catch (_: SecurityException) {
            // Execution remains valid when notification permission is denied.
        }
    }

    private fun <T> withClaimHeartbeat(
        baseUrl: String, token: String, taskId: String, stepId: String,
        claimAttempt: Int, action: () -> T
    ): T {
        val stopped = AtomicBoolean(false)
        val leaseLost = AtomicBoolean(false)
        val heartbeat = Thread({
            while (!stopped.get()) {
                try {
                    Thread.sleep(60_000L)
                } catch (_: InterruptedException) {
                    return@Thread
                }
                if (stopped.get()) return@Thread
                try {
                    val body = JSONObject().put("claim_attempt", claimAttempt)
                    val (code, response) = request(
                        baseUrl,
                        "/agent/tasks/${segment(taskId)}/steps/${segment(stepId)}/renew",
                        "POST", token, body
                    )
                    val claim = JSONObject(response).optJSONObject("claim")
                    if (code !in 200..299 || !JSONObject(response).optBoolean("success") ||
                        claim == null || claim.optInt("claim_attempt", -1) != claimAttempt ||
                        claim.optString("step_id") != stepId
                    ) {
                        throw IOException("CHERRY AI execution lease renewal was not confirmed.")
                    }
                } catch (_: Exception) {
                    leaseLost.set(true)
                    return@Thread
                }
            }
        }, "cherry-android-claim-${stepId.take(20)}").apply { isDaemon = true }
        heartbeat.start()
        val value = try {
            action()
        } finally {
            stopped.set(true)
            heartbeat.interrupt()
            try {
                heartbeat.join(35_000L)
                if (heartbeat.isAlive) leaseLost.set(true)
            } catch (_: InterruptedException) {
                Thread.currentThread().interrupt()
                leaseLost.set(true)
            }
        }
        if (leaseLost.get()) {
            throw IOException("Android action outcome is uncertain because its execution lease could not be renewed.")
        }
        return value
    }

    private fun request(
        baseUrl: String, path: String, method: String, token: String, body: JSONObject? = null
    ): Pair<Int, String> {
        val connection = URL(baseUrl + path).openConnection() as HttpURLConnection
        try {
            connection.requestMethod = method
            // Never forward a paired-device bearer token through an HTTP redirect.
            connection.instanceFollowRedirects = false
            connection.connectTimeout = 10000
            connection.readTimeout = 20000
            connection.setRequestProperty("Authorization", "Bearer $token")
            if (body != null) {
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                connection.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            }
            val code = connection.responseCode
            if (code in 300..399) throw IOException("CHERRY AI backend returned an unexpected redirect (HTTP $code).")
            val stream = if (code in 200..299) connection.inputStream else connection.errorStream
            val responseText = stream?.bufferedReader()?.use { reader ->
                val output = StringBuilder()
                val buffer = CharArray(8192)
                while (true) {
                    val count = reader.read(buffer)
                    if (count < 0) break
                    if (output.length + count > 1_048_576) {
                        throw IOException("CHERRY AI backend response exceeded the 1 MiB safety limit.")
                    }
                    output.append(buffer, 0, count)
                }
                output.toString()
            } ?: ""
            return code to responseText
        } finally { connection.disconnect() }
    }

    private fun segment(value: String): String =
        java.net.URLEncoder.encode(value, Charsets.UTF_8.name()).replace("+", "%20")
}

object VosiBackgroundTaskScheduler {
    private const val PERIODIC_WORK = "vosi-background-task-poll"

    fun ensureScheduled(context: Context) {
        val constraints = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()
        val periodic = PeriodicWorkRequestBuilder<VosiBackgroundTaskWorker>(15, TimeUnit.MINUTES)
            .setConstraints(constraints)
            .setBackoffCriteria(androidx.work.BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(context).enqueueUniquePeriodicWork(
            PERIODIC_WORK, ExistingPeriodicWorkPolicy.KEEP, periodic
        )
        runSoon(context)
    }

    fun runSoon(context: Context) {
        val request = OneTimeWorkRequestBuilder<VosiBackgroundTaskWorker>()
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setBackoffCriteria(androidx.work.BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(context).enqueueUniqueWork(
            "vosi-background-task-immediate", ExistingWorkPolicy.REPLACE, request
        )
    }
}
