package com.vosi.companion

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test
import java.security.MessageDigest

class AndroidReceiptProtocolTest {
    private fun validReceipt(): JSONObject = JSONObject()
        .put("version", 1)
        .put("receipt_id", "12345678-1234-1234-1234-123456789012")
        .put("account_id", "account-1")
        .put("device_id", "device-1")
        .put("task_id", "task-1")
        .put("step_id", "step-1")
        .put("claim_attempt", 2)
        .put("capability", "device.volume.set")
        .put("args_sha256", "a".repeat(64))
        .put("success", true)
        .put("verified", true)
        .put("issued_at", 1_800_000_000L)
        .put("expires_at", 1_800_000_120L)
        .put("evidence", JSONObject().put("confirmation", "Volume set"))

    @Test fun canonicalizesSortedNestedJsonAndUnicode() {
        val value = JSONObject("""{"z":"café","b":[true,null,{"y":2,"x":"ok"}],"a":1}""")
        assertEquals("""{"a":1,"b":[true,null,{"x":"ok","y":2}],"z":"café"}""",
            AndroidReceiptProtocol.canonicalJson(value))
    }

    @Test fun canonicalizesPythonCompatibleFloatingPointNotation() {
        val value = JSONObject("""{"a":1.0,"b":1e-5,"c":1e16,"d":-0.0,"e":0.0001}""")
        assertEquals(
            """{"a":1.0,"b":1e-05,"c":1e+16,"d":-0.0,"e":0.0001}""",
            AndroidReceiptProtocol.canonicalJson(value)
        )
    }

    @Test fun escapesJsonControlCharactersWithoutEscapingUnicode() {
        val value = JSONObject().put("text", "line\nquote\" slash/")
        assertEquals("""{"text":"line\nquote\" slash/"}""",
            AndroidReceiptProtocol.canonicalJson(value))
    }

    @Test fun hashesArgumentsFromCanonicalUtf8Bytes() {
        val args = JSONObject("""{"volume":75,"label":"café"}""")
        val expected = MessageDigest.getInstance("SHA-256")
            .digest("""{"label":"café","volume":75}""".toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }
        assertEquals(expected, AndroidReceiptProtocol.argumentsSha256(args))
    }

    @Test fun acceptsCompleteSuccessReceiptAndEmptyGuestScope() {
        val receipt = validReceipt().put("account_id", "")
        AndroidReceiptProtocol.validateReceiptPayload(receipt)
        assertEquals(true, AndroidReceiptProtocol.signingBytes(receipt).isNotEmpty())
    }

    @Test fun rejectsMissingAndUnexpectedReceiptFields() {
        val missing = validReceipt()
        missing.remove("step_id")
        assertThrows(IllegalArgumentException::class.java) {
            AndroidReceiptProtocol.validateReceiptPayload(missing)
        }
        val unexpected = validReceipt().put("debug", "must-not-be-signed")
        assertThrows(IllegalArgumentException::class.java) {
            AndroidReceiptProtocol.validateReceiptPayload(unexpected)
        }
    }

    @Test fun rejectsCoercedAttemptsAndInvalidSuccessFlags() {
        val fractional = validReceipt().put("claim_attempt", 2.5)
        assertThrows(IllegalArgumentException::class.java) {
            AndroidReceiptProtocol.validateReceiptPayload(fractional)
        }
        val unverified = validReceipt().put("verified", false)
        assertThrows(IllegalArgumentException::class.java) {
            AndroidReceiptProtocol.validateReceiptPayload(unverified)
        }
    }

    @Test fun rejectsMalformedDigestAndExpiredWindow() {
        val digest = validReceipt().put("args_sha256", "g".repeat(64))
        assertThrows(IllegalArgumentException::class.java) {
            AndroidReceiptProtocol.validateReceiptPayload(digest)
        }
        val expired = validReceipt().put("expires_at", 1_800_000_000L)
        assertThrows(IllegalArgumentException::class.java) {
            AndroidReceiptProtocol.validateReceiptPayload(expired)
        }
    }

    @Test fun rejectsOversizedPayloadAndNonFiniteNumbers() {
        val oversized = validReceipt().put("evidence", JSONObject().put("confirmation", "x".repeat(9500)))
        assertThrows(IllegalArgumentException::class.java) {
            AndroidReceiptProtocol.signingBytes(oversized)
        }
        // org.json rejects NaN through put(); parsing preserves the non-finite token.
        val nonFinite = JSONObject("{\"value\":NaN}")
        assertThrows(IllegalArgumentException::class.java) {
            AndroidReceiptProtocol.canonicalJson(nonFinite)
        }
    }

    @Test fun rejectsReceiptExpiryLongerThanBackendLimit() {
        val tooLong = validReceipt().put("expires_at", 1_800_000_301L)
        assertThrows(IllegalArgumentException::class.java) {
            AndroidReceiptProtocol.validateReceiptPayload(tooLong)
        }
    }

    @Test fun rejectsBooleanReceiptVersion() {
        val receipt = validReceipt().put("version", true)
        assertThrows(IllegalArgumentException::class.java) {
            AndroidReceiptProtocol.validateReceiptPayload(receipt)
        }
    }

    @Test fun sortsSupplementaryUnicodeKeysByCodePointLikePython() {
        val value = JSONObject().put("𐀀", "supplementary").put("", "bmp")
        assertEquals("""{"":"bmp","𐀀":"supplementary"}""", AndroidReceiptProtocol.canonicalJson(value))
    }
}
