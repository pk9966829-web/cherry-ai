package com.vosi.companion

import org.json.JSONArray
import org.json.JSONObject
import java.math.BigDecimal
import java.math.BigInteger
import java.nio.charset.StandardCharsets
import java.security.MessageDigest

/**
 * Cross-platform canonical JSON for Android execution receipts.
 *
 * The backend uses Python json.dumps(sort_keys=True, separators=(",", ":"),
 * ensure_ascii=False, allow_nan=False). Keep number and string rendering aligned.
 */
internal object AndroidReceiptProtocol {
    private val receiptFields = setOf(
        "version", "receipt_id", "account_id", "device_id", "task_id", "step_id",
        "claim_attempt", "capability", "args_sha256", "success", "verified",
        "issued_at", "expires_at", "evidence"
    )

    fun canonicalJson(value: Any?): String = when (value) {
        null, JSONObject.NULL -> "null"
        is JSONObject -> {
            val keys = value.keys().asSequence().toList().sortedWith(Comparator(::compareCodePoints))
            keys.joinToString(prefix = "{", postfix = "}", separator = ",") { key ->
                quote(key) + ":" + canonicalJson(value.get(key))
            }
        }
        is JSONArray -> (0 until value.length()).joinToString(
            prefix = "[", postfix = "]", separator = ","
        ) { canonicalJson(value.get(it)) }
        is String -> quote(value)
        is Boolean -> value.toString()
        is Byte, is Short, is Int, is Long, is BigInteger -> value.toString()
        is BigDecimal -> pythonFloat(value.toDouble())
        is Float -> pythonFloat(value.toDouble())
        is Double -> pythonFloat(value)
        else -> throw IllegalArgumentException("Unsupported value in canonical receipt JSON.")
    }

    fun canonicalBytes(value: Any?): ByteArray =
        canonicalJson(value).toByteArray(StandardCharsets.UTF_8)

    fun argumentsSha256(arguments: JSONObject): String = sha256(canonicalBytes(arguments))

    fun signingBytes(payload: JSONObject): ByteArray {
        validateReceiptPayload(payload)
        val bytes = canonicalBytes(payload)
        // Leave room for the base64 DER signature and its JSON property in the
        // backend's 10 KB whole-receipt limit.
        require(bytes.size <= 9_000) { "Execution receipt payload exceeds the signing size limit." }
        return bytes
    }

    fun validateReceiptPayload(payload: JSONObject) {
        val actual = payload.keys().asSequence().toSet()
        require(actual == receiptFields) { "Execution receipt fields are incomplete or unexpected." }
        require(integer(payload.opt("version"), "version") == 1L) {
            "Execution receipt version is unsupported."
        }
        val receiptId = strictString(payload, "receipt_id", 16, 128)
        require(receiptId.none { it.code < 32 || it.code in 127..159 }) {
            "Execution receipt ID contains control characters."
        }
        strictString(payload, "account_id", 0, 128, allowEmpty = true)
        strictString(payload, "device_id", 1, 128)
        strictString(payload, "task_id", 1, 128)
        strictString(payload, "step_id", 1, 128)
        strictString(payload, "capability", 1, 100)
        val digest = strictString(payload, "args_sha256", 64, 64)
        require(digest.all { it in "0123456789abcdef" }) {
            "Execution receipt argument digest is malformed."
        }
        require(payload.opt("success") == true && payload.opt("verified") == true) {
            "Only successful, verified local execution can produce a success receipt."
        }
        require(integer(payload.opt("claim_attempt"), "claim_attempt") in 1..Int.MAX_VALUE.toLong()) {
            "Execution receipt claim attempt is invalid."
        }
        val issuedAt = integer(payload.opt("issued_at"), "issued_at")
        val expiresAt = integer(payload.opt("expires_at"), "expires_at")
        require(issuedAt > 0 && expiresAt > issuedAt && expiresAt - issuedAt <= 300) {
            "Execution receipt validity window is invalid."
        }
        require(payload.opt("evidence") is JSONObject) {
            "Execution receipt evidence must be a JSON object."
        }
    }

    private fun integer(value: Any?, field: String): Long {
        require(value is Int || value is Long) { "Execution receipt $field must be an integer." }
        return (value as Number).toLong()
    }

    private fun strictString(
        value: JSONObject, field: String, min: Int, max: Int, allowEmpty: Boolean = false
    ): String {
        val raw = value.opt(field)
        require(raw is String && raw.length in min..max && (allowEmpty || raw.isNotBlank())) {
            "Execution receipt $field is malformed."
        }
        require(raw.none { it.code < 32 || it.code in 127..159 }) {
            "Execution receipt $field contains control characters."
        }
        return raw
    }

    private fun quote(value: String): String = buildString {
        append('"')
        for (char in value) {
            when (char) {
                '"' -> append("\\\"")
                '\\' -> append("\\\\")
                '\b' -> append("\\b")
                '\u000c' -> append("\\f")
                '\n' -> append("\\n")
                '\r' -> append("\\r")
                '\t' -> append("\\t")
                else -> if (char.code < 0x20) {
                    append("\\u")
                    append(char.code.toString(16).padStart(4, '0'))
                } else {
                    append(char)
                }
            }
        }
        append('"')
    }

    private fun pythonFloat(value: Double): String {
        require(value.isFinite()) { "Non-finite numbers are not valid canonical JSON." }
        if (value == 0.0) {
            return if (java.lang.Double.doubleToRawLongBits(value) < 0) "-0.0" else "0.0"
        }
        val decimal = BigDecimal.valueOf(value).stripTrailingZeros()
        val exponent = decimal.precision() - decimal.scale() - 1
        if (exponent in -4..15) {
            val plain = decimal.toPlainString()
            return if (decimal.scale() <= 0) "$plain.0" else plain
        }
        val digits = decimal.unscaledValue().abs().toString()
        val mantissa = if (digits.length == 1) digits else digits.substring(0, 1) + "." + digits.substring(1)
        val sign = if (decimal.signum() < 0) "-" else ""
        val exponentSign = if (exponent >= 0) "+" else "-"
        val exponentDigits = kotlin.math.abs(exponent).toString().padStart(2, '0')
        return "$sign$mantissa" + "e" + exponentSign + exponentDigits
    }

    private fun compareCodePoints(left: String, right: String): Int {
        var li = 0
        var ri = 0
        while (li < left.length && ri < right.length) {
            val lc = left.codePointAt(li)
            val rc = right.codePointAt(ri)
            if (lc != rc) return lc.compareTo(rc)
            li += Character.charCount(lc)
            ri += Character.charCount(rc)
        }
        return (left.length - li).compareTo(right.length - ri)
    }

    private fun sha256(bytes: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }
}
