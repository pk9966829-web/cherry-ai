package com.vosi.companion

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import androidx.core.app.NotificationCompat
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/** Polls owner call alerts and posts a short notification that opens the matching record. */
object CherryCallAlertSync {
    private const val PREFS = "vosi_companion_settings"
    private const val NOTICE_PREFS = "cherry_call_alert_ledger"

    fun sync(context: Context) {
        VosiSessionContext.app = context.applicationContext
        val token = AccountSessionStore.load() ?: return
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val backend = prefs.getString("device_backend_url", "http://127.0.0.1:8001")!!.trimEnd('/')
        val conn = URL("$backend/call-receptionist/alerts?limit=25").openConnection() as HttpURLConnection
        try {
            conn.connectTimeout = 8000
            conn.readTimeout = 10000
            conn.requestMethod = "GET"
            conn.setRequestProperty("Accept", "application/json")
            conn.setRequestProperty("Authorization", "Bearer $token")
            val code = conn.responseCode
            if (code !in 200..299) return
            val raw = conn.inputStream.bufferedReader().use { it.readText() }
            val alerts = JSONObject(raw).optJSONArray("alerts") ?: return
            for (i in 0 until alerts.length()) {
                notifyAlert(context, alerts.getJSONObject(i))
            }
        } catch (_: Exception) {
            // Alert polling must not break background task sync or the call-history screen.
        } finally {
            conn.disconnect()
        }
    }

    fun notifyAlert(context: Context, call: JSONObject) {
        val id = call.optInt("id")
        if (id <= 0) return
        val urgent = call.optString("urgency") == "urgent"
        val callback = call.optBoolean("callback_requested")
        if (!urgent && !callback) return
        val ledger = context.getSharedPreferences(NOTICE_PREFS, Context.MODE_PRIVATE)
        val key = "call_notice_$id"
        if (ledger.getBoolean(key, false)) return
        if (Build.VERSION.SDK_INT >= 33 &&
            context.checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) !=
            android.content.pm.PackageManager.PERMISSION_GRANTED
        ) return
        val manager = context.getSystemService(NotificationManager::class.java)
        val channel = "cherry_call_summary"
        if (Build.VERSION.SDK_INT >= 26) {
            manager.createNotificationChannel(
                NotificationChannel(channel, "Call summaries and callbacks", NotificationManager.IMPORTANCE_HIGH)
            )
        }
        val title = if (urgent) "Urgent call needs attention" else "Callback requested"
        val text = "${call.optString("caller_number", "Unknown caller")}: ${call.optString("summary", "").take(120)}"
        val openIntent = Intent(context, CherryCallHistoryActivity::class.java).apply {
            putExtra("call_id", id)
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val pending = PendingIntent.getActivity(
            context, 20000 + id, openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val notification = NotificationCompat.Builder(context, channel)
            .setContentIntent(pending)
            .setSmallIcon(android.R.drawable.sym_action_call)
            .setContentTitle(title)
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setAutoCancel(true)
            .build()
        manager.notify(20000 + id, notification)
        ledger.edit().putBoolean(key, true).apply()
    }
}
