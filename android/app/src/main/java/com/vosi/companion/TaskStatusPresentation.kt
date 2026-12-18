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
    /** True only when the backend authorizes this origin device to stop non-terminal work. */
    fun canCancelOriginTask(task: org.json.JSONObject): Boolean {
        if (!task.optBoolean("can_cancel_origin", false)) return false
        val state = task.optString("state").trim().lowercase()
        return state !in setOf("completed", "failed", "cancelled", "canceled")
    }

    /** Returns a step ID only when the authenticated device may manually confirm a pending result. */
    fun ownerConfirmationStepId(task: org.json.JSONObject): String? {
        if (!task.optBoolean("can_owner_confirm", false) ||
            !task.optBoolean("waiting_for_verification", false)
        ) return null
        val steps = task.optJSONArray("steps") ?: return null
        for (index in 0 until steps.length()) {
            val step = steps.optJSONObject(index) ?: continue
            if (step.optString("state").equals("awaiting_verification", ignoreCase = true)) {
                return step.optString("step_id").takeIf { it.isNotBlank() }
            }
        }
        return null
    }
}
