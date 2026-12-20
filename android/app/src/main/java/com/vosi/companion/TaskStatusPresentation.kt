package com.vosi.companion

/** Maps the backend's canonical task presentation contract to safe client labels. */
internal object TaskStatusPresentation {
    fun label(task: org.json.JSONObject): String {
        val canonical = task.optString("display_status").trim().lowercase()
        val raw = task.optString("state").trim().lowercase()
        val status = canonical.ifBlank { raw }
        return when (status) {
            "pending_approval", "awaiting_approval" -> "Waiting for your approval"
            "awaiting_verification" -> "Verifying result"
            "running", "ready", "planned" -> "In progress"
            "scheduled" -> "Scheduled"
            "queued", "pending" -> "Queued"
            "partially_completed" -> "Partially completed"
            "failed" -> "Failed"
            "cancelled", "canceled" -> "Cancelled"
            "verified_complete" -> "Completed and verified"
            "completed_unverified", "completed" -> "Completed — verification pending"
            "paused" -> "Paused"
            else -> "Status unavailable"
        }
    }
}
