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

    @Test fun validatesExactAndroidCapabilityArgumentSchemas() {
        AndroidClaimProtocol.validateArguments("device.volume.set", org.json.JSONObject("""{"volume":75}"""))
        AndroidClaimProtocol.validateArguments("device.alarm.create", org.json.JSONObject("""{"hour":7,"minute":30}"""))
        AndroidClaimProtocol.validateArguments("device.android.app.launch", org.json.JSONObject("""{"app_label":"Chrome"}"""))
        AndroidClaimProtocol.validateArguments("device.ui.click_named_element", org.json.JSONObject("""{"name":"Settings"}"""))
        AndroidClaimProtocol.validateArguments("screen.observe", org.json.JSONObject("""{}"""))
    }

    @Test fun rejectsAlarmWithoutMinuteToMatchBackendPlannerContract() {
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.validateArguments("device.alarm.create", org.json.JSONObject("""{"hour":7}"""))
        }
    }

    @Test fun rejectsCoercedOrUnexpectedAndroidCapabilityArguments() {
        val fractionalVolume = org.json.JSONObject("""{"volume":75.5}""")
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.validateArguments("device.volume.set", fractionalVolume)
        }
        val extraVolumeKey = org.json.JSONObject("""{"volume":75,"force":true}""")
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.validateArguments("device.volume.set", extraVolumeKey)
        }
        val fractionalAlarm = org.json.JSONObject("""{"hour":7,"minute":30.5}""")
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.validateArguments("device.alarm.create", fractionalAlarm)
        }
        val unexpectedScreenArgument = org.json.JSONObject("""{"package_name":"com.example"}""")
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.validateArguments("screen.observe", unexpectedScreenArgument)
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
    private fun updateWithStep(step: String): String =
        """{"success":true,"updates":[{"task_id":"task-1","goal":"Task","state":"completed","steps":[$step]}]}"""

    @Test fun rejectsTaskUpdateStepWithMissingIdentityFields() {
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.parseUpdates(updateWithStep("""{"step_id":"step-1","state":"completed"}"""))
        }
    }

    @Test fun rejectsUnknownTaskUpdateStepState() {
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.parseUpdates(updateWithStep("""{"step_id":"step-1","title":"Do thing","capability":"device.volume.set","state":"mystery","receipt":null,"error":null}"""))
        }
    }

    @Test fun rejectsDuplicateTaskUpdateStepIds() {
        val first = """{"step_id":"step-1","title":"First","capability":"device.volume.set","state":"completed","receipt":null,"error":null}"""
        val second = """{"step_id":"step-1","title":"Second","capability":"device.alarm.create","state":"failed","receipt":null,"error":"failed"}"""
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.parseUpdates("""{"success":true,"updates":[{"task_id":"task-1","goal":"Task","state":"completed","steps":[$first,$second]}]}""")
        }
    }

    @Test fun rejectsMalformedTaskUpdateReceiptTypes() {
        val step = """{"step_id":"step-1","title":"Task","capability":"device.volume.set","state":"completed","receipt":"not-an-object","error":null}"""
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.parseUpdates(updateWithStep(step))
        }
    }

    @Test fun rejectsOversizedTaskUpdateNotificationText() {
        val longText = "x".repeat(1501)
        val step = """{"step_id":"step-1","title":"Task","capability":"device.volume.set","state":"failed","receipt":null,"error":"$longText"}"""
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.parseUpdates(updateWithStep(step))
        }
    }

    @Test fun rejectsMalformedTaskLevelErrorText() {
        val body = """{"success":true,"updates":[{"task_id":"task-1","goal":"Task","state":"failed","error":42,"steps":[]}]}"""
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.parseUpdates(body)
        }
    }

    @Test fun acceptsWellFormedTaskUpdateStepAndReceipt() {
        val step = """{"step_id":"step-1","title":"Set volume","capability":"device.volume.set","state":"completed","receipt":{"confirmation":"Volume updated"},"error":null}"""
        val updates = AndroidClaimProtocol.parseUpdates(updateWithStep(step))
        assertEquals("step-1", updates.getJSONObject(0).getJSONArray("steps").getJSONObject(0).getString("step_id"))
    }

    @Test fun rejectsOversizedReceiptConfirmation() {
        val confirmation = "x".repeat(1501)
        val step = """{"step_id":"step-1","title":"Task","capability":"device.volume.set","state":"completed","receipt":{"confirmation":"$confirmation"},"error":null}"""
        assertThrows(IllegalArgumentException::class.java) {
            AndroidClaimProtocol.parseUpdates(updateWithStep(step))
        }
    }

}
