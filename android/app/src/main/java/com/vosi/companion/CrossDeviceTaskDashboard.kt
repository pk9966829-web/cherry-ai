package com.vosi.companion

import android.app.Activity
import android.app.AlertDialog
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.time.Instant
import kotlin.concurrent.thread

/** Owner-facing cross-device task dashboard; hides raw arguments and credentials. */
internal object CrossDeviceTaskDashboard {
    fun show(activity: Activity, credential: JSONObject) {
        val baseUrl = try {
            CompanionEndpointGuard.checkedBaseUrl(credential.optString("backend_url"))
        } catch (error: Exception) {
            AlertDialog.Builder(activity).setTitle("Backend URL blocked")
                .setMessage((error.message ?: "The paired backend URL is not safe.").take(300))
                .setPositiveButton("OK", null).show()
            return
        }
        val token = credential.optString("device_token")
        if (baseUrl.isBlank() || token.isBlank()) {
            AlertDialog.Builder(activity)
                .setMessage("Paired-device credentials are unavailable. Pair again to view tasks.")
                .setPositiveButton("OK", null).show()
            return
        }
        thread {
            try {
                val connection = URL(baseUrl.trimEnd('/') + "/agent/tasks/updates")
                    .openConnection() as HttpURLConnection
                val code: Int
                val body: String
                try {
                    connection.requestMethod = "GET"
                    connection.connectTimeout = 10000
                    connection.readTimeout = 15000
                    connection.setRequestProperty("Authorization", "Bearer $token")
                    code = connection.responseCode
                    body = CompanionEndpointGuard.readBounded(connection)
                } finally {
                    connection.disconnect()
                }
                if (code !in 200..299) throw IllegalStateException("Task status request failed (HTTP $code).")
                val updates = JSONObject(body).optJSONArray("updates") ?: JSONArray()
                val tasks = (0 until updates.length()).mapNotNull { updates.optJSONObject(it) }
                    .filter { it.optString("task_id").isNotBlank() }.take(50)
                activity.runOnUiThread {
                    if (activity.isFinishing) return@runOnUiThread
                    if (tasks.isEmpty()) {
                        AlertDialog.Builder(activity).setTitle("Cross-device tasks")
                            .setMessage("No task updates are available yet. Send a task to a paired device, then refresh.")
                            .setPositiveButton("OK", null).show()
                        return@runOnUiThread
                    }
                    val labels = tasks.map { task ->
                        val state = TaskStatusPresentation.label(task)
                        val progress = task.optJSONObject("progress")
                        val completed = progress?.optInt("completed", 0) ?: 0
                        val total = progress?.optInt("total", 0) ?: 0
                        val pct = progress?.optInt("percent", 0)?.coerceIn(0, 100)
                        val progressText = if (total > 0) " • $completed/$total (" + (pct ?: 0) + "%)" else ""
                        task.optString("goal", "CHERRY AI task").take(100) + " • $state" + progressText
                    }.toTypedArray()
                    AlertDialog.Builder(activity).setTitle("Cross-device tasks (" + tasks.size + ")")
                        .setItems(labels) { _, index -> showTaskDetails(activity, credential, tasks[index]) }
                        .setNegativeButton("Close", null)
                        .setNeutralButton("Refresh") { _, _ -> show(activity, credential) }.show()
                }
            } catch (error: Exception) {
                activity.runOnUiThread {
                    if (activity.isFinishing) return@runOnUiThread
                    AlertDialog.Builder(activity).setTitle("Cross-device tasks unavailable")
                        .setMessage((error.message ?: "Could not load task status.").take(500))
                        .setPositiveButton("OK", null).show()
                }
            }
        }
    }

    private fun showTaskDetails(activity: Activity, credential: JSONObject, task: JSONObject) {
        val taskId = task.optString("task_id")
        val state = TaskStatusPresentation.label(task)
        val goal = task.optString("goal", "CHERRY AI task").take(300)
        val progress = task.optJSONObject("progress")
        val completed = progress?.optInt("completed", 0) ?: 0
        val total = progress?.optInt("total", 0) ?: 0
        val text = StringBuilder().append("Goal: ").append(goal)
            .append("\nStatus: ").append(state).append("\nTask ID: ").append(taskId.take(120))
        if (total > 0) text.append("\nProgress: ").append(completed).append("/").append(total)
        if (task.optBoolean("waiting_for_approval", false)) {
            text.append("\n\nWaiting for owner approval. Review pending approvals in the companion.")
        }
        val steps = task.optJSONArray("steps") ?: JSONArray()
        for (index in 0 until minOf(steps.length(), 10)) {
            val step = steps.optJSONObject(index) ?: continue
            text.append("\n\nStep ").append(index + 1).append(": ")
                .append(step.optString("title", step.optString("capability", "Task step")).take(180))
                .append("\nState: ").append(TaskStatusPresentation.label(JSONObject().put("state", step.optString("state"))))
            val receipt = step.optJSONObject("receipt")
            val confirmation = receipt?.optString("confirmation").orEmpty()
            if (confirmation.isNotBlank()) text.append("\nReceipt: ").append(confirmation.take(600))
            val expected = step.optString("expected_outcome").takeIf { it.isNotBlank() }
            if (expected != null) text.append("\nExpected outcome: ").append(expected.take(300))
            val verification = receipt?.optJSONObject("verification")
            val verificationMethod = verification?.optString("method").orEmpty()
            val verificationEvidence = verification?.optString("evidence").orEmpty()
            if (verificationMethod.isNotBlank()) {
                text.append("\nVerification: ").append(verificationMethod.take(100))
            }
            if (verificationEvidence.isNotBlank()) {
                text.append("\nVerification evidence: ").append(verificationEvidence.take(500))
            }
            val error = step.optString("error").takeIf { it.isNotBlank() }
            if (error != null) text.append("\nFailure: ").append(error.take(400))
        }
        val confirmationStepId = TaskStatusPresentation.ownerConfirmationStepId(task)
        val confirmationStep = if (confirmationStepId != null) {
            (0 until steps.length()).mapNotNull { steps.optJSONObject(it) }
                .firstOrNull { it.optString("step_id") == confirmationStepId }
        } else null
        val dialog = AlertDialog.Builder(activity).setTitle("Task details")
            .setMessage(text.toString().take(6000))
            .setPositiveButton("Trust & history") { _, _ ->
                showTaskTrust(activity, credential, taskId)
            }
        val canCancel = TaskStatusPresentation.canCancelOriginTask(task)
        if (confirmationStep != null) dialog.setNeutralButton("I confirmed the result", null)
        if (canCancel) dialog.setNegativeButton("Stop task", null)
        val shown = dialog.show()
        if (canCancel) {
            shown.getButton(AlertDialog.BUTTON_NEGATIVE).setOnClickListener {
                AlertDialog.Builder(activity)
                    .setTitle("Stop this CHERRY AI task?")
                    .setMessage("No further steps will be started. An action already sent to Windows or another device may still finish; its final outcome may be unknown.")
                    .setNegativeButton("Keep running", null)
                    .setPositiveButton("Stop task") { _, _ ->
                        cancelOriginTask(activity, credential, taskId)
                    }.show()
            }
        }
        if (confirmationStep != null) {
            shown.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener {
                val title = confirmationStep.optString("title", "this step").take(180)
                val expected = confirmationStep.optString("expected_outcome").take(300)
                val message = "Only confirm if you personally checked the device and saw the expected result.\n\nStep: $title" +
                    if (expected.isNotBlank()) "\nExpected: $expected" else ""
                AlertDialog.Builder(activity)
                    .setTitle("Confirm the task result")
                    .setMessage(message)
                    .setNegativeButton("Not yet", null)
                    .setPositiveButton("Yes, I saw it") { _, _ ->
                        submitOwnerConfirmation(activity, credential, taskId, confirmationStepId!!)
                    }.show()
            }
        }
    }

    private fun cancelOriginTask(activity: Activity, credential: JSONObject, taskId: String) {
        if (!taskId.matches(Regex("[A-Za-z0-9_-]{1,128}"))) {
            showMessage(activity, "Cannot stop task", "The task identifier is invalid.")
            return
        }
        val baseUrl = try {
            CompanionEndpointGuard.checkedBaseUrl(credential.optString("backend_url"))
        } catch (error: Exception) {
            showMessage(activity, "Cannot stop task", error.message ?: "The backend URL is not safe.")
            return
        }
        val token = credential.optString("device_token")
        if (baseUrl.isBlank() || token.isBlank()) {
            showMessage(activity, "Cannot stop task", "Paired-device credentials are missing. Pair again.")
            return
        }
        thread {
            try {
                val connection = URL(
                    baseUrl.trimEnd('/') + "/agent/tasks/" + taskId + "/cancel/origin"
                ).openConnection() as HttpURLConnection
                val code: Int
                val body: String
                try {
                    connection.requestMethod = "POST"
                    connection.connectTimeout = 10000
                    connection.readTimeout = 15000
                    connection.setRequestProperty("Authorization", "Bearer $token")
                    code = connection.responseCode
                    body = CompanionEndpointGuard.readBounded(connection)
                } finally {
                    connection.disconnect()
                }
                if (code !in 200..299) {
                    val detail = runCatching { JSONObject(body).optString("detail") }.getOrNull()
                    throw IllegalStateException(detail?.takeIf { it.isNotBlank() } ?: "Stop request failed (HTTP $code).")
                }
                activity.runOnUiThread {
                    if (activity.isFinishing) return@runOnUiThread
                    AlertDialog.Builder(activity).setTitle("Task stopped")
                        .setMessage("CHERRY AI stopped scheduling further steps. Any action already in progress may have an unknown external outcome.")
                        .setPositiveButton("OK") { _, _ -> show(activity, credential) }.show()
                }
            } catch (error: Exception) {
                activity.runOnUiThread {
                    if (!activity.isFinishing) showMessage(
                        activity, "Could not stop task",
                        (error.message ?: "The stop request failed.").take(500),
                    )
                }
            }
        }
    }

    private fun submitOwnerConfirmation(
        activity: Activity,
        credential: JSONObject,
        taskId: String,
        stepId: String,
    ) {
        val baseUrl = try {
            CompanionEndpointGuard.checkedBaseUrl(credential.optString("backend_url"))
        } catch (error: Exception) {
            showMessage(activity, "Confirmation unavailable", error.message ?: "The backend URL is not safe.")
            return
        }
        val token = credential.optString("device_token")
        if (baseUrl.isBlank() || token.isBlank()) {
            showMessage(activity, "Confirmation unavailable", "Paired-device credentials are missing. Pair again.")
            return
        }
        thread {
            try {
                val connection = URL(
                    baseUrl.trimEnd('/') + "/agent/tasks/" + taskId + "/steps/" + stepId + "/verify"
                ).openConnection() as HttpURLConnection
                val code: Int
                val body: String
                try {
                    connection.requestMethod = "POST"
                    connection.connectTimeout = 10000
                    connection.readTimeout = 15000
                    connection.doOutput = true
                    connection.setRequestProperty("Authorization", "Bearer $token")
                    connection.setRequestProperty("Content-Type", "application/json")
                    val payload = JSONObject()
                        .put("method", "owner.manual_confirmation")
                        .put("evidence", "I visually confirmed the expected outcome.")
                        .put("observed_at", Instant.now().toString())
                    connection.outputStream.use { it.write(payload.toString().toByteArray(Charsets.UTF_8)) }
                    code = connection.responseCode
                    body = CompanionEndpointGuard.readBounded(connection)
                } finally {
                    connection.disconnect()
                }
                if (code !in 200..299) {
                    val detail = runCatching { JSONObject(body).optString("detail") }.getOrNull()
                    throw IllegalStateException(detail?.takeIf { it.isNotBlank() } ?: "Confirmation failed (HTTP $code).")
                }
                activity.runOnUiThread {
                    if (activity.isFinishing) return@runOnUiThread
                    AlertDialog.Builder(activity).setTitle("Result confirmation recorded")
                        .setMessage("CHERRY AI recorded your manual confirmation. Refreshing task status.")
                        .setPositiveButton("OK") { _, _ -> show(activity, credential) }.show()
                }
            } catch (error: Exception) {
                activity.runOnUiThread {
                    if (!activity.isFinishing) showMessage(
                        activity, "Could not confirm result",
                        (error.message ?: "The confirmation request failed.").take(500),
                    )
                }
            }
        }
    }

    /** Loads the account-scoped ledger summary without exposing raw receipt metadata. */
    private fun showTaskTrust(activity: Activity, credential: JSONObject, taskId: String) {
        if (!taskId.matches(Regex("[A-Za-z0-9_-]{1,128}"))) {
            showMessage(activity, "Trust details unavailable", "The task identifier is invalid.")
            return
        }
        thread {
            try {
                val summary = fetchDeviceJson(credential, "/agent/tasks/" + taskId + "/trust-summary")
                val message = TaskStatusPresentation.trustSummary(summary)
                activity.runOnUiThread {
                    if (activity.isFinishing) return@runOnUiThread
                    AlertDialog.Builder(activity).setTitle("Task trust & evidence")
                        .setMessage(message)
                        .setPositiveButton("Recent activity") { _, _ ->
                            showTaskEvents(activity, credential, taskId)
                        }
                        .setNegativeButton("Close", null).show()
                }
            } catch (error: Exception) {
                showMessage(activity, "Trust details unavailable",
                    (error.message ?: "Could not verify the task ledger.").take(500))
            }
        }
    }

    /** Shows a bounded recent event page; event metadata and raw execution payloads stay hidden. */
    private fun showTaskEvents(
        activity: Activity,
        credential: JSONObject,
        taskId: String,
        beforeEventId: Long? = null,
        newerLabels: List<String> = emptyList(),
    ) {
        thread {
            try {
                val cursor = beforeEventId?.takeIf { it > 0L }?.let { "&before_event_id=$it" }.orEmpty()
                val response = fetchDeviceJson(
                    credential, "/agent/tasks/" + taskId + "/events?limit=20" + cursor,
                )
                val pageLabels = TaskStatusPresentation.eventLabels(response.optJSONArray("events") ?: JSONArray())
                // Pages arrive oldest-to-newest within each page; prepend older entries.
                val combined = (pageLabels + newerLabels).take(100)
                val hasMore = response.optBoolean("has_more", false)
                val nextBeforeId = response.optLong("next_before_event_id", -1L)
                val canLoadOlder = hasMore && nextBeforeId > 0L && combined.size < 100
                val message = if (combined.isEmpty()) "No task history is available." else
                    combined.joinToString("\n\n").take(6000)
                activity.runOnUiThread {
                    if (activity.isFinishing) return@runOnUiThread
                    AlertDialog.Builder(activity).setTitle("Recent task activity")
                        .setMessage(message)
                        .setPositiveButton(if (canLoadOlder) "Load older" else "Close") { _, _ ->
                            if (canLoadOlder) {
                                showTaskEvents(activity, credential, taskId, nextBeforeId, combined)
                            }
                        }
                        .setNegativeButton("Close", null).show()
                }
            } catch (error: Exception) {
                showMessage(activity, "Task history unavailable",
                    (error.message ?: "Could not load task history.").take(500))
            }
        }
    }

    /** Shared bounded GET path for account-scoped task trust endpoints. */
    private fun fetchDeviceJson(credential: JSONObject, path: String): JSONObject {
        val baseUrl = CompanionEndpointGuard.checkedBaseUrl(credential.optString("backend_url"))
        val token = credential.optString("device_token")
        if (baseUrl.isBlank() || token.isBlank()) {
            throw IllegalStateException("Paired-device credentials are unavailable. Pair again.")
        }
        val connection = URL(baseUrl.trimEnd('/') + path).openConnection() as HttpURLConnection
        try {
            connection.requestMethod = "GET"
            connection.connectTimeout = 10000
            connection.readTimeout = 15000
            connection.setRequestProperty("Authorization", "Bearer $token")
            val code = connection.responseCode
            val body = CompanionEndpointGuard.readBounded(connection)
            if (code !in 200..299) {
                val detail = runCatching { JSONObject(body).optString("detail") }.getOrNull()
                throw IllegalStateException(detail?.takeIf { it.isNotBlank() }
                    ?: "Task trust request failed (HTTP $code).")
            }
            return JSONObject(body)
        } finally {
            connection.disconnect()
        }
    }

    private fun showMessage(activity: Activity, title: String, message: String) {
        activity.runOnUiThread {
            if (!activity.isFinishing) {
                AlertDialog.Builder(activity).setTitle(title).setMessage(message)
                    .setPositiveButton("OK", null).show()
            }
        }
    }

}
