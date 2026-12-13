package com.vosi.companion

import android.app.Activity
import android.app.AlertDialog
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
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
                        .setItems(labels) { _, index -> showTaskDetails(activity, tasks[index]) }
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

    private fun showTaskDetails(activity: Activity, task: JSONObject) {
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
            val error = step.optString("error").takeIf { it.isNotBlank() }
            if (error != null) text.append("\nFailure: ").append(error.take(400))
        }
        AlertDialog.Builder(activity).setTitle("Task details").setMessage(text.toString().take(6000))
            .setPositiveButton("OK", null).show()
    }

}
