package com.vosi.companion

import java.net.InetAddress
import java.net.URI
import java.net.URL

/**
 * Validates backend origins before attaching a device bearer credential.
 * HTTPS is required for public hosts. Cleartext is limited to localhost,
 * .local hostnames, and literal private/loopback/link-local IP addresses
 * to preserve the intended on-LAN companion setup without allowing token
 * transmission to arbitrary internet hosts over HTTP.
 */
internal object CompanionEndpointGuard {
    fun checkedBaseUrl(raw: String): String {
        val uri = try { URI(raw.trim()) } catch (_: Exception) {
            throw IllegalArgumentException("The paired backend URL is invalid.")
        }
        val scheme = uri.scheme?.lowercase()
        val host = uri.host?.lowercase()
        require(scheme == "https" || scheme == "http") {
            "The paired backend URL must use HTTP or HTTPS."
        }
        require(!host.isNullOrBlank() && uri.userInfo == null && uri.query == null && uri.fragment == null) {
            "The paired backend URL must have a valid host and no embedded credentials or query."
        }
        require(uri.path.isNullOrEmpty() || uri.path == "/") {
            "The paired backend URL must be an origin without a path."
        }
        if (scheme == "http") {
            require(isLocalHost(host)) {
                "Cleartext HTTP is permitted only for a local paired backend. Use HTTPS for remote servers."
            }
        }
        return uri.toASCIIString().trimEnd('/')
    }

    private fun isLocalHost(host: String): Boolean {
        if (host == "localhost" || host.endsWith(".localhost") || host.endsWith(".local")) return true
        // Avoid resolving arbitrary public DNS names while deciding whether HTTP is safe.
        val numericAddress = host.matches(Regex("[0-9.]+")) || host.contains(':')
        if (!numericAddress) return false
        return try {
            val address = InetAddress.getByName(host)
            address.isLoopbackAddress || address.isSiteLocalAddress || address.isLinkLocalAddress
        } catch (_: Exception) {
            false
        }
    }

    fun readBounded(connection: java.net.HttpURLConnection, maxBytes: Int = 512 * 1024): String {
        require(maxBytes in 1..(2 * 1024 * 1024))
        val code = connection.responseCode
        val stream = if (code in 200..299) connection.inputStream else connection.errorStream
        if (stream == null) return ""
        stream.use { input ->
            val output = java.io.ByteArrayOutputStream()
            val buffer = ByteArray(8192)
            var total = 0
            while (true) {
                val count = input.read(buffer)
                if (count < 0) break
                total += count
                if (total > maxBytes) throw IllegalStateException("The backend response exceeded the safety limit.")
                output.write(buffer, 0, count)
            }
            return output.toString(Charsets.UTF_8.name())
        }
    }
}
