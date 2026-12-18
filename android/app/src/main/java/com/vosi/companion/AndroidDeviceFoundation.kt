package com.vosi.companion

import android.Manifest
import android.app.AlarmManager
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioManager
import android.net.Uri
import android.os.Build
import org.json.JSONArray

/**
 * Privacy-preserving Android capability inventory for the CHERRY AI device bridge.
 *
 * Capabilities are advertised only when their Android API and required permission
 * are available. This inventory intentionally excludes identifiers and personal data.
 */
internal object AndroidDeviceFoundation {
    fun advertisedCapabilities(context: Context): List<String> {
        val packageManager = context.packageManager
        val capabilities = mutableSetOf<String>()

        if (hasPermission(context, Manifest.permission.READ_CONTACTS)) {
            capabilities += "phone.contacts.read"
        }
        if (packageManager.hasSystemFeature(PackageManager.FEATURE_TELEPHONY) &&
            hasPermission(context, Manifest.permission.CALL_PHONE)
        ) {
            capabilities += "phone.call"
        }
        if (WhatsAppNotificationListener.isNotificationAccessEnabled(context)) {
            capabilities += "phone.whatsapp.quick_reply"
        }
        // The paired phone can originate low-risk cross-device requests.
        capabilities += "agent.task.request"

        // Android exposes app launching through the system launcher API; the worker
        // resolves one exact installed launcher label before starting it.
        capabilities += "device.android.app.launch"

        if (context.getSystemService(Context.ALARM_SERVICE) is AlarmManager) {
            capabilities += "device.alarm.create"
        }
        if (context.getSystemService(Context.AUDIO_SERVICE) is AudioManager) {
            capabilities += "device.volume.set"
        }
        // Screen observation is available only after the user explicitly enables
        // CHERRY AI's Accessibility service in Android Settings.
        if (CherryScreenUnderstandingService.isEnabled(context)) {
            capabilities += "screen.observe"
            capabilities += "device.ui.click_named_element"
        }
        return capabilities.sorted()
    }

    fun capabilityArray(context: Context): JSONArray =
        JSONArray().apply { advertisedCapabilities(context).forEach { put(it) } }

    /** Safe diagnostics contain platform/API and permission booleans only. */
    fun diagnostics(context: Context): Map<String, Any> {
        val packageManager = context.packageManager
        return mapOf(
            "platform" to "android",
            "sdk_int" to Build.VERSION.SDK_INT,
            "contacts_permission" to hasPermission(context, Manifest.permission.READ_CONTACTS),
            "call_permission" to hasPermission(context, Manifest.permission.CALL_PHONE),
            "telephony_available" to packageManager.hasSystemFeature(PackageManager.FEATURE_TELEPHONY),
            "notification_access_enabled" to WhatsAppNotificationListener.isNotificationAccessEnabled(context),
            "alarm_api_available" to (context.getSystemService(Context.ALARM_SERVICE) is AlarmManager),
            "audio_api_available" to (context.getSystemService(Context.AUDIO_SERVICE) is AudioManager),
            "capabilities" to advertisedCapabilities(context)
        )
    }

    private fun hasPermission(context: Context, permission: String): Boolean =
        context.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED
}

/**
 * Backend endpoint policy: HTTPS is required for hosted/non-local servers.
 * Cleartext HTTP is allowed only for loopback or RFC1918 private IPv4 hosts,
 * covering local development and trusted LAN pairing without accepting public HTTP.
 */
internal object DeviceBackendEndpoint {
    fun validate(rawValue: String): String {
        val normalized = rawValue.trim().trimEnd('/')
        require(normalized.length in 1..300) { "Backend URL must contain 1 to 300 characters." }

        val uri = Uri.parse(normalized)
        val scheme = uri.scheme?.lowercase()
        val host = uri.host?.lowercase()
        require((scheme == "http" || scheme == "https") && !host.isNullOrBlank()) {
            "Enter a valid backend URL beginning with http:// or https://."
        }
        require(uri.userInfo.isNullOrBlank() && uri.fragment.isNullOrBlank() && uri.query.isNullOrBlank()) {
            "Backend URL must not contain credentials, query strings, or fragments."
        }
        if (scheme == "http") {
            require(isLocalOrPrivateHost(host!!)) {
                "Use HTTPS for hosted backends. HTTP is allowed only for localhost or a private LAN IP."
            }
        }
        return normalized
    }

    private fun isLocalOrPrivateHost(host: String): Boolean {
        if (host == "localhost" || host == "::1" || host == "0:0:0:0:0:0:0:1") return true
        val octets = host.split('.')
        if (octets.size != 4) return false
        // Do not trust a textual prefix such as "127.": hosts like
        // 127.attacker.example are DNS names, not loopback addresses.
        if (octets.any { it.isEmpty() || it.length > 3 || (it.length > 1 && it.startsWith('0')) }) return false
        val values = octets.map { part ->
            if (part.any { !it.isDigit() }) return false
            part.toIntOrNull() ?: return false
        }
        if (values.any { it !in 0..255 }) return false
        return values[0] == 127 || values[0] == 10 ||
            (values[0] == 192 && values[1] == 168) ||
            (values[0] == 172 && values[1] in 16..31)
    }
}
