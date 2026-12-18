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

    /** Formats the privacy-minimized trust summary returned by the backend. */
    fun trustSummary(summary: org.json.JSONObject): String {
        val integrity = summary.optJSONObject("ledger_integrity")
        val valid = integrity?.optBoolean("valid", false) == true
        val eventCount = integrity?.optInt("event_count", 0)?.coerceAtLeast(0) ?: 0
        val evidence = summary.optJSONArray("evidence_summary")
        var executed = 0
        var verified = 0
        if (evidence != null) {
            for (index in 0 until evidence.length()) {
                val item = evidence.optJSONObject(index) ?: continue
                if (item.optBoolean("execution_success", false)) executed++
                if (item.optBoolean("outcome_verified", false)) verified++
            }
        }
        val approvals = summary.optJSONArray("approval_history")?.length() ?: 0
        val page = summary.optJSONObject("events_page")
        return buildString {
            append("Audit ledger: ").append(if (valid) "Integrity verified" else "Integrity check failed")
            append("\nRecorded events: ").append(eventCount)
            append("\nSteps executed: ").append(executed)
            append("\nOutcomes verified: ").append(verified)
            append("\nApproval decisions: ").append(approvals)
            if (page?.optBoolean("has_more", false) == true) append("\nAdditional history is available.")
        }
    }

    /** Creates a bounded, metadata-free activity list; raw event metadata is never displayed. */
    fun eventLabels(events: org.json.JSONArray): List<String> {
        return (0 until events.length()).mapNotNull { index ->
            val event = events.optJSONObject(index) ?: return@mapNotNull null
            val rawType = event.optString("event_type").trim()
            val safeType = rawType.replace(Regex("[^A-Za-z0-9_.-]"), "").take(64)
            val type = when (safeType) {
                "stale_claim_outcome_unknown" -> "Worker lease expired — action outcome unknown; owner review required"
                "step_started" -> "Step started"
                "step_completed" -> "Step completed"
                "step_failed" -> "Step failed"
                "step_approved" -> "Step approved"
                "step_skipped" -> "Step skipped"
                "task_cancelled" -> "Task cancelled"
                else -> safeType.replace('_', ' ').ifBlank { "Task event" }
            }
            val step = event.optString("step_id").trim()
                .replace(Regex("[^A-Za-z0-9_-]"), "").take(64)
            val occurred = event.optString("occurred_at").trim()
                .replace(Regex("[^A-Za-z0-9T:+.Z-]"), "").take(32)
            buildString {
                append(type)
                if (step.isNotBlank()) append(" • ").append(step)
                if (occurred.isNotBlank()) append("\n").append(occurred)
            }
        }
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
