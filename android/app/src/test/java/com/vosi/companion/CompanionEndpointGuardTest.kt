package com.vosi.companion

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class CompanionEndpointGuardTest {
    @Test
    fun acceptsHttpsOriginForRemoteBackend() {
        assertEquals("https://api.example.com", CompanionEndpointGuard.checkedBaseUrl("https://api.example.com/"))
    }

    @Test
    fun acceptsLoopbackHttpForUsbAdbReverse() {
        assertEquals("http://127.0.0.1:8001", CompanionEndpointGuard.checkedBaseUrl("http://127.0.0.1:8001"))
        assertEquals("http://localhost:8001", CompanionEndpointGuard.checkedBaseUrl("http://localhost:8001/"))
    }

    @Test
    fun acceptsPrivateLanHttpOrigin() {
        assertEquals("http://192.168.1.20:8001", CompanionEndpointGuard.checkedBaseUrl("http://192.168.1.20:8001"))
        assertEquals("http://10.0.0.5", CompanionEndpointGuard.checkedBaseUrl("http://10.0.0.5"))
    }

    @Test
    fun rejectsPublicHostOverCleartextHttp() {
        assertThrows(IllegalArgumentException::class.java) {
            CompanionEndpointGuard.checkedBaseUrl("http://api.example.com")
        }
        assertThrows(IllegalArgumentException::class.java) {
            CompanionEndpointGuard.checkedBaseUrl("http://8.8.8.8")
        }
    }

    @Test
    fun rejectsEmbeddedCredentialsAndNonOriginUrlParts() {
        assertThrows(IllegalArgumentException::class.java) {
            CompanionEndpointGuard.checkedBaseUrl("https://user:secret@api.example.com")
        }
        assertThrows(IllegalArgumentException::class.java) {
            CompanionEndpointGuard.checkedBaseUrl("https://api.example.com/backend")
        }
        assertThrows(IllegalArgumentException::class.java) {
            CompanionEndpointGuard.checkedBaseUrl("https://api.example.com?token=secret")
        }
    }

    @Test
    fun rejectsUnsupportedSchemesAndMalformedUrls() {
        assertThrows(IllegalArgumentException::class.java) {
            CompanionEndpointGuard.checkedBaseUrl("ftp://192.168.1.2")
        }
        assertThrows(IllegalArgumentException::class.java) {
            CompanionEndpointGuard.checkedBaseUrl("not a url")
        }
    }
}


class AndroidExecutionClaimGuardTest {
    @Test
    fun acceptsOnlyClaimsWithBothStepAndAttemptIdentifiers() {
        assertEquals(true, AndroidDeviceFoundation.hasCompleteExecutionClaim("step-1", "claim-1"))
    }

    @Test
    fun rejectsMissingOrWhitespaceOnlyClaimIdentifiers() {
        assertEquals(false, AndroidDeviceFoundation.hasCompleteExecutionClaim("", "claim-1"))
        assertEquals(false, AndroidDeviceFoundation.hasCompleteExecutionClaim("step-1", ""))
        assertEquals(false, AndroidDeviceFoundation.hasCompleteExecutionClaim("  ", "claim-1"))
        assertEquals(false, AndroidDeviceFoundation.hasCompleteExecutionClaim("step-1", "  "))
    }
}


class AndroidBackgroundRetryPolicyTest {
    @org.junit.Test
    fun retryBudgetIsBoundedToFiveAttempts() {
        assertEquals(5, MAX_EXECUTION_ATTEMPTS)
        assertEquals(true, shouldRetryBackgroundExecution(0))
        assertEquals(true, shouldRetryBackgroundExecution(3))
        assertEquals(false, shouldRetryBackgroundExecution(4))
        assertEquals(false, shouldRetryBackgroundExecution(5))
        assertEquals(false, shouldRetryBackgroundExecution(-1))
    }
}


class AndroidCredentialEnvelopeGuardTest {
    @Test
    fun acceptsOnlyCompleteEncryptedCredentialEnvelope() {
        assertEquals(true, hasCompleteCredentialEnvelope("base64-iv", "base64-ciphertext"))
    }

    @Test
    fun rejectsMissingOrBlankEncryptedCredentialParts() {
        assertEquals(false, hasCompleteCredentialEnvelope(null, null))
        assertEquals(false, hasCompleteCredentialEnvelope("iv", null))
        assertEquals(false, hasCompleteCredentialEnvelope(null, "ciphertext"))
        assertEquals(false, hasCompleteCredentialEnvelope("", "ciphertext"))
        assertEquals(false, hasCompleteCredentialEnvelope("iv", "  "))
    }
}
