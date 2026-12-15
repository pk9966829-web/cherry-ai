package com.vosi.companion

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.AccessibilityServiceInfo
import android.content.Context
import android.graphics.Rect
import android.provider.Settings
import android.text.InputType
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import org.json.JSONArray
import org.json.JSONObject

/**
 * Explicitly user-enabled screen observer and owner-confirmed UI click bridge.
 * Screen context remains local; interaction is initiated only from the companion UI.
 */
class CherryScreenUnderstandingService : AccessibilityService() {
    override fun onServiceConnected() {
        super.onServiceConnected()
        activeService = this
        serviceInfo = serviceInfo.apply {
            eventTypes = AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED or
                AccessibilityEvent.TYPE_WINDOW_CONTENT_CHANGED
            feedbackType = AccessibilityServiceInfo.FEEDBACK_GENERIC
            flags = AccessibilityServiceInfo.FLAG_RETRIEVE_INTERACTIVE_WINDOWS
            notificationTimeout = 350
        }
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        if (event == null) return
        val activePackage = event.packageName?.toString().orEmpty()
        if (activePackage.isBlank() || activePackage == packageName) return
        val root = rootInActiveWindow ?: return
        try {
            if (containsPasswordField(root, 0)) {
                clearLatestObservation(this)
                return
            }
            val nodes = JSONArray()
            collectSafeNodes(root, nodes, intArrayOf(MAX_NODES), 0)
            val snapshot = JSONObject()
                .put("schema_version", 1)
                .put("observed_at_ms", System.currentTimeMillis())
                .put("package_name", activePackage)
                .put("elements", nodes)
            getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .edit().putString(KEY_LATEST, snapshot.toString()).apply()
        } catch (_: Exception) {
            clearLatestObservation(this)
        } finally {
            root.recycle()
        }
    }

    /**
     * Clicks a single exact-label, enabled, clickable non-editable node.
     * Ambiguous labels and password-containing windows fail closed.
     */
    fun clickVisibleLabel(label: String, expectedPackageName: String): Boolean {
        val requested = label.trim().take(MAX_LABEL_CHARS)
        if (requested.isBlank() || expectedPackageName.isBlank()) return false
        val root = rootInActiveWindow ?: return false
        val matches = mutableListOf<AccessibilityNodeInfo>()
        try {
            if (root.packageName?.toString() != expectedPackageName) return false
            if (containsPasswordField(root, 0)) {
                clearLatestObservation(this)
                return false
            }
            collectClickableMatches(root, requested, matches, 0)
            if (matches.size != 1) return false
            return matches[0].performAction(AccessibilityNodeInfo.ACTION_CLICK)
        } catch (_: Exception) {
            return false
        } finally {
            matches.forEach { it.recycle() }
            root.recycle()
        }
    }

    override fun onInterrupt() {
        clearLatestObservation(this)
    }

    override fun onDestroy() {
        if (activeService === this) activeService = null
        clearLatestObservation(this)
        super.onDestroy()
    }

    private fun containsPasswordField(node: AccessibilityNodeInfo, depth: Int): Boolean {
        if (depth > MAX_DEPTH) return false
        val className = node.className?.toString().orEmpty()
        val viewId = node.viewIdResourceName?.lowercase().orEmpty()
        val passwordInput = (node.inputType and (
            InputType.TYPE_TEXT_VARIATION_PASSWORD or
                InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD or
                InputType.TYPE_TEXT_VARIATION_WEB_PASSWORD or
                InputType.TYPE_NUMBER_VARIATION_PASSWORD
            )) != 0
        if (passwordInput || viewId.contains("password") ||
            (className.contains("EditText", ignoreCase = true) && node.isPassword)
        ) return true
        for (i in 0 until node.childCount) {
            val child = node.getChild(i) ?: continue
            try {
                if (containsPasswordField(child, depth + 1)) return true
            } finally {
                child.recycle()
            }
        }
        return false
    }

    private fun collectSafeNodes(
        node: AccessibilityNodeInfo,
        output: JSONArray,
        budget: IntArray,
        depth: Int
    ) {
        if (depth > MAX_DEPTH || budget[0] <= 0) return
        val className = node.className?.toString().orEmpty()
        val viewId = node.viewIdResourceName?.lowercase().orEmpty()
        val editable = node.isEditable || className.contains("EditText", ignoreCase = true)
        val sensitiveId = viewId.contains("password") || viewId.contains("pin") ||
            viewId.contains("otp") || viewId.contains("secret")
        if (!editable && !sensitiveId) {
            val label = (node.text?.toString() ?: node.contentDescription?.toString())
                ?.trim().orEmpty().take(MAX_LABEL_CHARS)
            if (label.isNotBlank()) {
                val bounds = Rect()
                node.getBoundsInScreen(bounds)
                output.put(JSONObject()
                    .put("label", label)
                    .put("class_name", className.take(120))
                    .put("clickable", node.isClickable)
                    .put("enabled", node.isEnabled)
                    .put("bounds", JSONArray().put(bounds.left).put(bounds.top)
                        .put(bounds.right).put(bounds.bottom)))
                budget[0]--
            }
        }
        for (i in 0 until node.childCount) {
            if (budget[0] <= 0) break
            val child = node.getChild(i) ?: continue
            try {
                collectSafeNodes(child, output, budget, depth + 1)
            } finally {
                child.recycle()
            }
        }
    }

    private fun collectClickableMatches(
        node: AccessibilityNodeInfo,
        requestedLabel: String,
        matches: MutableList<AccessibilityNodeInfo>,
        depth: Int
    ) {
        if (depth > MAX_DEPTH || matches.size > 1) return
        val className = node.className?.toString().orEmpty()
        val viewId = node.viewIdResourceName?.lowercase().orEmpty()
        val editable = node.isEditable || className.contains("EditText", ignoreCase = true)
        val sensitiveId = viewId.contains("password") || viewId.contains("pin") ||
            viewId.contains("otp") || viewId.contains("secret")
        val label = (node.text?.toString() ?: node.contentDescription?.toString())
            ?.trim().orEmpty().take(MAX_LABEL_CHARS)
        if (!editable && !sensitiveId && node.isEnabled && node.isClickable &&
            label == requestedLabel
        ) {
            matches.add(AccessibilityNodeInfo.obtain(node))
            if (matches.size > 1) return
        }
        for (i in 0 until node.childCount) {
            if (matches.size > 1) break
            val child = node.getChild(i) ?: continue
            try {
                collectClickableMatches(child, requestedLabel, matches, depth + 1)
            } finally {
                child.recycle()
            }
        }
    }

    companion object {
        private const val PREFS = "cherry_screen_observation"
        private const val KEY_LATEST = "latest"
        private const val MAX_NODES = 100
        private const val MAX_DEPTH = 24
        private const val MAX_LABEL_CHARS = 300
        @Volatile private var activeService: CherryScreenUnderstandingService? = null

        fun isEnabled(context: Context): Boolean {
            val enabled = Settings.Secure.getString(
                context.contentResolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES
            ) ?: return false
            val component = android.content.ComponentName(
                context, CherryScreenUnderstandingService::class.java
            ).flattenToString()
            return enabled.split(':').any { it.equals(component, ignoreCase = true) }
        }

        fun clickLabel(context: Context, label: String, expectedPackageName: String): Boolean =
            if (isEnabled(context)) activeService?.clickVisibleLabel(label, expectedPackageName) == true else false

        fun latestObservation(context: Context): JSONObject? {
            val raw = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .getString(KEY_LATEST, null) ?: return null
            return try { JSONObject(raw) } catch (_: Exception) { null }
        }

        private fun clearLatestObservation(context: Context) {
            context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .edit().remove(KEY_LATEST).apply()
        }
    }
}
