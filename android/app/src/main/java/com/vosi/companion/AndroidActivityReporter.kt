package com.vosi.companion

import android.content.Context
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread

/**
 * Reports activities this companion actually performed.
 * Notification text, transcripts, and message bodies are never sent.
 */
object AndroidActivityReporter {
    fun report(context: Context, action: String, status: String, description: String, async: Boolean = true) {
        val appContext = context.applicationContext
        val send = send@{
            try {
                val credential = DeviceCredentialStore.load(appContext) ?: return@send
                val baseUrl = DeviceBackendEndpoint.validate(credential.getString("backend_url"))
                val token = credential.getString("device_token")
                val body = JSONObject()
                    .put("action_name", action)
                    .put("status", status)
                    .put("description", description)
                    .put("application", "Android")
                val connection = URL(baseUrl + "/agent/action-events").openConnection() as HttpURLConnection
                try {
                    connection.requestMethod = "POST"
                    connection.connectTimeout = 8000
                    connection.readTimeout = 8000
                    connection.doOutput = true
                    connection.setRequestProperty("Authorization", "Bearer $token")
                    connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                    connection.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
                    connection.responseCode
                } finally {
                    connection.disconnect()
                }
            } catch (_: Exception) {
                // A display event must not break the phone action that already happened.
            }
        }
        if (async) {
            thread(name = "cherry-android-activity", isDaemon = true) { send() }
        } else {
            send()
        }
    }
}
