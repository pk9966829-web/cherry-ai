package com.vosi.companion

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class AndroidClaimProtocolTest {
    private val queued = AndroidQueuedTask("task-1", "step-1", "device.volume.set")

    @Test fun parsesStrictQueueIdentity() {
        val tasks = AndroidClaimProtocol.parseQueue("""{"success":true,"tasks":[{"task_id":"task-1","step_id":"step-1","capability":"device.volume.set"}]}""")
        assertEquals(queued, tasks.single())
    }

    @Test fun rejectsQueueWithoutExplicitSuccess() {
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.parseQueue("""{"tasks":[]}""")
        }
    }

    @Test fun rejectsMalformedOrDuplicateQueueItems() {
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.parseQueue("""{"success":true,"tasks":[{"task_id":"task-1","step_id":"step-1","capability":"device.volume.set"},{"task_id":"task-1","step_id":"step-1","capability":"device.volume.set"}]}""")
        }
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.parseQueue("""{"success":true,"tasks":[{"task_id":"task-1","step_id":4,"capability":"device.volume.set"}]}""")
        }
    }

    @Test fun parsesClaimWithAccountAndExactAttempt() {
        val claim = AndroidClaimProtocol.parseClaim(
            """{"success":true,"step":{"step_id":"step-1","capability":"device.volume.set","target_platform":"android","attempt_count":2,"arguments":{"volume":40},"receipt_context":{"account_id":"account-1"}}}""",
            queued, "device-1"
        )
        assertEquals("account-1", claim.accountId)
        assertEquals(2, claim.claimAttempt)
        assertEquals(40, claim.arguments.getInt("volume"))
    }

    @Test fun rejectsClaimForDifferentQueuedStepOrCapability() {
        val body = """{"success":true,"step":{"step_id":"other","capability":"device.volume.set","target_platform":"android","attempt_count":1,"arguments":{},"receipt_context":{"account_id":"account-1"}}}"""
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.parseClaim(body, queued, "device-1")
        }
    }

    @Test fun rejectsCoercedAttemptAndMissingReceiptContext() {
        val fractional = """{"success":true,"step":{"step_id":"step-1","capability":"device.volume.set","target_platform":"android","attempt_count":1.5,"arguments":{},"receipt_context":{"account_id":"account-1"}}}"""
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.parseClaim(fractional, queued, "device-1")
        }
        val missingContext = """{"success":true,"step":{"step_id":"step-1","capability":"device.volume.set","target_platform":"android","attempt_count":1,"arguments":{}}}"""
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.parseClaim(missingContext, queued, "device-1")
        }
    }

    @Test fun acceptsExplicitEmptyGuestAccountScope() {
        val claim = AndroidClaimProtocol.parseClaim(
            """{"success":true,"step":{"step_id":"step-1","capability":"device.volume.set","target_platform":"android","attempt_count":1,"arguments":{},"receipt_context":{"account_id":""}}}""",
            queued, "device-1"
        )
        assertEquals("", claim.accountId)
    }

    @Test fun rejectsMissingArgumentsAndWrongPlatform() {
        val noArgs = """{"success":true,"step":{"step_id":"step-1","capability":"device.volume.set","target_platform":"android","attempt_count":1,"receipt_context":{"account_id":"account-1"}}}"""
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.parseClaim(noArgs, queued, "device-1")
        }
        val wrongPlatform = """{"success":true,"step":{"step_id":"step-1","capability":"device.volume.set","target_platform":"desktop","attempt_count":1,"arguments":{},"receipt_context":{"account_id":"account-1"}}}"""
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.parseClaim(wrongPlatform, queued, "device-1")
        }
    }

    @Test fun validatesRenewalAttemptWithoutCoercion() {
        AndroidClaimProtocol.validateRenewal("""{"success":true,"claim":{"step_id":"step-1","claim_attempt":2}}""", "step-1", 2)
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.validateRenewal("""{"success":true,"claim":{"step_id":"step-1","claim_attempt":2.0}}""", "step-1", 2)
        }
    }

    @Test fun acceptsAllBackendTaskLifecycleStates() {
        val states = listOf(
            "pending", "scheduled", "ready", "running", "awaiting_approval",
            "awaiting_verification", "paused", "completed", "failed", "cancelled", "skipped"
        )
        for ((index, state) in states.withIndex()) {
            val body = """{"success":true,"updates":[{"task_id":"task-$index","goal":"Task","state":"$state","steps":[]}]}"""
            assertEquals(state, AndroidClaimProtocol.parseUpdates(body).getJSONObject(0).getString("state"))
        }
    }

    @Test fun rejectsMalformedTaskUpdatesInsteadOfDroppingThem() {
        val parsed = AndroidClaimProtocol.parseUpdates("""{"success":true,"updates":[{"task_id":"task-1","goal":"Set volume","state":"completed","steps":[]}]}""")
        assertEquals(1, parsed.length())
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.parseUpdates("""{"success":true,"updates":[{"task_id":"task-1","goal":"Set volume","state":"unknown","steps":[]}]}""")
        }
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.parseUpdates("""{"success":true,"updates":[{"task_id":"task-1","goal":"Set volume","state":"completed"}]}""")
        }
    }
}
