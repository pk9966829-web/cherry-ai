package com.vosi.companion

import android.content.Context
import android.content.Intent

/** Local, user-driven app launching. No package inventory is uploaded or persisted. */
internal object AndroidAppControl {
    data class LaunchableApp(val label: String, val packageName: String)

    fun launchableApps(context: Context): List<LaunchableApp> {
        val pm = context.packageManager
        val launcher = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        return try {
            pm.queryIntentActivities(launcher, 0)
                .asSequence()
                .mapNotNull { resolve ->
                    val activity = resolve.activityInfo ?: return@mapNotNull null
                    val packageName = activity.packageName
                    if (packageName == context.packageName || packageName.isBlank()) return@mapNotNull null
                    val label = resolve.loadLabel(pm)?.toString()?.trim().orEmpty()
                    if (label.isBlank()) return@mapNotNull null
                    LaunchableApp(label.take(120), packageName.take(200))
                }
                .distinctBy { it.packageName }
                .sortedBy { it.label.lowercase() }
                .take(MAX_APPS)
                .toList()
        } catch (_: Exception) {
            emptyList()
        }
    }

    fun launch(context: Context, packageName: String): Boolean {
        val requested = packageName.trim().take(200)
        if (requested.isBlank() || requested == context.packageName) return false
        return try {
            val launchIntent = context.packageManager.getLaunchIntentForPackage(requested) ?: return false
            launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            context.startActivity(launchIntent)
            true
        } catch (_: Exception) {
            false
        }
    }

    private const val MAX_APPS = 120
}
