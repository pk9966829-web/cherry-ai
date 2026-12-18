package com.vosi.companion

import org.json.JSONArray
import org.json.JSONObject

internal data class AndroidQueuedTask(val taskId: String, val stepId: String, val capability: String)
internal data class AndroidClaimedStep(
    val stepId: String, val capability: String, val claimAttempt: Int,
    val accountId: String, val arguments: JSONObject
)

/** Strict JSON protocol checks before Android performs a local side effect. */
internal object AndroidClaimProtocol {
    private const val MAX_QUEUE_ITEMS = 100
    private const val MAX_UPDATE_ITEMS = 100
    private const val MAX_TASK_STEPS = 30
    private val backgroundCapabilities = setOf(
        "device.alarm.create", "device.volume.set", "device.android.app.launch",
        "screen.observe", "device.ui.click_named_element"
    )

    fun validateSuccessEnvelope(body: String) {
        require(JSONObject(body).opt("success") == true) { "Backend response did not confirm success." }
    }

    fun validateArguments(capability: String, arguments: JSONObject) {
        val keys = arguments.keys().asSequence().toSet()
        fun exact(expected: Set<String>) {
            require(keys == expected) { "Android task arguments do not match the capability schema." }
        }
        fun integer(name: String, minimum: Int, maximum: Int) {
            val raw = arguments.opt(name)
            require((raw is Int || raw is Long) && (raw as Number).toLong() in minimum.toLong()..maximum.toLong()) {
                "Android task argument '$name' must be an integer in range."
            }
        }
        fun string(name: String, minimum: Int, maximum: Int) {
            val raw = arguments.opt(name)
            require(raw is String && raw.length in minimum..maximum && raw.isNotBlank() &&
                raw.none { it.code < 32 || it.code in 127..159 }) {
                "Android task argument '$name' is malformed."
            }
        }
        when (capability) {
            "device.volume.set" -> {
                exact(setOf("volume"))
                integer("volume", 0, 100)
            }
            "device.alarm.create" -> {
                require(keys == setOf("hour") || keys == setOf("hour", "minute")) {
                    "Android alarm arguments must contain hour and optional minute only."
                }
                integer("hour", 0, 23)
                if ("minute" in keys) integer("minute", 0, 59)
            }
            "device.android.app.launch" -> {
                exact(setOf("app_label"))
                string("app_label", 1, 80)
            }
            "device.ui.click_named_element" -> {
                exact(setOf("name"))
                string("name", 1, 160)
            }
            "screen.observe" -> exact(emptySet())
            else -> throw IllegalArgumentException("This Android capability is not supported in background.")
        }
    }

    fun parseQueue(body: String): List<AndroidQueuedTask> {
        val root = JSONObject(body)
        require(root.opt("success") == true) { "Task queue did not confirm success." }
        val tasks = root.opt("tasks") as? JSONArray
            ?: throw IllegalArgumentException("Task queue is missing its tasks array.")
        require(tasks.length() <= MAX_QUEUE_ITEMS) { "Task queue exceeded its supported item limit." }
        val parsed = ArrayList<AndroidQueuedTask>(tasks.length())
        val seen = HashSet<String>()
        for (index in 0 until tasks.length()) {
            val item = tasks.opt(index) as? JSONObject
                ?: throw IllegalArgumentException("Task queue contains a malformed item.")
            val taskId = strictString(item, "task_id", 1, 128)
            val stepId = strictString(item, "step_id", 1, 128)
            val capability = strictString(item, "capability", 1, 100)
            require(seen.add("$taskId|$stepId")) { "Task queue contains a duplicate step." }
            parsed += AndroidQueuedTask(taskId, stepId, capability)
        }
        return parsed
    }

    fun parseClaim(body: String, queued: AndroidQueuedTask, deviceId: String): AndroidClaimedStep {
        require(deviceId.isNotBlank() && deviceId.length <= 128) { "Paired Android device identity is invalid." }
        val root = JSONObject(body)
        require(root.opt("success") == true) { "Task claim did not confirm success." }
        val step = root.opt("step") as? JSONObject
            ?: throw IllegalArgumentException("Task claim is missing its step object.")
        val stepId = strictString(step, "step_id", 1, 128)
        val capability = strictString(step, "capability", 1, 100)
        val platform = strictString(step, "target_platform", 1, 40)
        require(stepId == queued.stepId) { "Claimed step does not match the queued step." }
        require(capability == queued.capability) { "Claimed capability does not match the queued capability." }
        require(platform == "android") { "Claimed step is not assigned to Android." }
        require(capability in backgroundCapabilities) { "Claimed capability is not supported by background sync." }
        val rawAttempt = step.opt("attempt_count")
        require(rawAttempt is Int || rawAttempt is Long) { "Claim attempt must be a JSON integer." }
        val attempt = (rawAttempt as Number).toLong()
        require(attempt in 1..Int.MAX_VALUE.toLong()) { "Claim attempt is outside the supported range." }
        val args = step.opt("arguments") as? JSONObject
            ?: throw IllegalArgumentException("Claimed step is missing its arguments object.")
        val context = step.opt("receipt_context") as? JSONObject
            ?: throw IllegalArgumentException("Claimed step is missing its receipt context.")
        // Guest/legacy paired devices may legitimately have an empty account ID;
        // the backend signs and verifies the same empty owner scope for those devices.
        val accountId = strictString(context, "account_id", 0, 128, allowEmpty = true)
        return AndroidClaimedStep(stepId, capability, attempt.toInt(), accountId, args)
    }

    fun validateRenewal(body: String, stepId: String, claimAttempt: Int) {
        val root = JSONObject(body)
        require(root.opt("success") == true) { "Claim renewal did not confirm success." }
        val claim = root.opt("claim") as? JSONObject
            ?: throw IllegalArgumentException("Claim renewal is missing its claim object.")
        require(strictString(claim, "step_id", 1, 128) == stepId) { "Claim renewal returned a different step." }
        val raw = claim.opt("claim_attempt")
        require((raw is Int || raw is Long) && (raw as Number).toLong() == claimAttempt.toLong()) {
            "Claim renewal returned a different attempt generation."
        }
    }

    fun parseUpdates(body: String): JSONArray {
        val root = JSONObject(body)
        require(root.opt("success") == true) { "Task updates did not confirm success." }
        val updates = root.opt("updates") as? JSONArray
            ?: throw IllegalArgumentException("Task updates are missing their updates array.")
        require(updates.length() <= MAX_UPDATE_ITEMS) { "Task updates exceeded the supported item limit." }
        val seen = HashSet<String>()
        for (index in 0 until updates.length()) {
            val task = updates.opt(index) as? JSONObject
                ?: throw IllegalArgumentException("Task updates contain a malformed item.")
            val taskId = strictString(task, "task_id", 1, 128)
            strictString(task, "goal", 1, 2000)
            validateOptionalText(task, "error", 1500)
            val state = strictString(task, "state", 1, 40)
            require(state in setOf("pending", "scheduled", "ready", "running",
                "awaiting_approval", "awaiting_verification", "paused",
                "completed", "failed", "cancelled", "skipped")) {
                "Task update contains an unknown state."
            }
            require(seen.add(taskId)) { "Task updates contain a duplicate task." }
            val steps = task.opt("steps") as? JSONArray
                ?: throw IllegalArgumentException("Task update is missing its steps array.")
            require(steps.length() <= MAX_TASK_STEPS) { "Task update contains too many steps." }
            val seenStepIds = HashSet<String>()
            for (stepIndex in 0 until steps.length()) {
                val step = steps.opt(stepIndex) as? JSONObject
                    ?: throw IllegalArgumentException("Task update contains a malformed step.")
                val stepId = strictString(step, "step_id", 1, 128)
                strictString(step, "title", 1, 200)
                strictString(step, "capability", 1, 100)
                val stepState = strictString(step, "state", 1, 40)
                require(stepState in setOf("pending", "ready", "running", "awaiting_approval",
                    "awaiting_verification", "completed", "failed", "cancelled", "skipped")) {
                    "Task update contains an unknown step state."
                }
                require(seenStepIds.add(stepId)) { "Task update contains a duplicate step ID." }
                validateOptionalText(step, "error", 1500)
                val receipt = step.opt("receipt")
                require(receipt == null || receipt === JSONObject.NULL || receipt is JSONObject) {
                    "Task update contains a malformed receipt."
                }
                if (receipt is JSONObject) validateOptionalText(receipt, "confirmation", 1500)
            }
        }
        return updates
    }

    private fun validateOptionalText(value: JSONObject, key: String, max: Int) {
        val raw = value.opt(key)
        require(raw == null || raw === JSONObject.NULL || (raw is String && raw.length <= max)) {
            "Backend field '$key' is malformed or too long."
        }
        if (raw is String) {
            require(raw.none { it.code < 32 && it != '\n' && it != '\t' || it.code in 127..159 }) {
                "Backend field '$key' contains unsupported control characters."
            }
        }
    }

    private fun strictString(
        value: JSONObject, key: String, min: Int, max: Int, allowEmpty: Boolean = false
    ): String {
        val raw = value.opt(key)
        require(raw is String && raw.length in min..max && (allowEmpty || raw.isNotBlank())) {
            "Backend field '$key' is missing or malformed."
        }
        require(raw.none { it.code < 32 || it.code in 127..159 }) {
            "Backend field '$key' contains control characters."
        }
        return raw
    }
}
