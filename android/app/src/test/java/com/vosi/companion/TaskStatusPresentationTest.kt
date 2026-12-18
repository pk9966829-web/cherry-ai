package com.vosi.companion

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Test

class TaskStatusPresentationTest {
    @Test fun prefersCanonicalStatusFromBackend() {
        assertEquals("Waiting for your approval", TaskStatusPresentation.label(
            JSONObject("""{"state":"running","display_status":"pending_approval"}""")
        ))
    }

    @Test fun doesNotTreatUnverifiedCompletionAsVerified() {
        assertEquals("Completed — verification pending", TaskStatusPresentation.label(
            JSONObject("""{"state":"completed","display_status":"completed_unverified","verified":false}""")
        ))
    }

    @Test fun supportsOlderBackendStateFields() {
        assertEquals("In progress", TaskStatusPresentation.label(JSONObject("""{"state":"running"}""")))
    }

    @Test fun unknownStateFailsClosed() {
        assertEquals("Status unavailable", TaskStatusPresentation.label(JSONObject("""{"state":"new_state"}""")))
    }
    @Test fun ownerConfirmationRequiresPermissionAndPendingVerification() {
        val task = JSONObject("""{"can_owner_confirm":true,"waiting_for_verification":true,"steps":[{"step_id":"s1","state":"awaiting_verification"}]}""")
        assertEquals("s1", TaskStatusPresentation.ownerConfirmationStepId(task))
    }

    @Test fun ownerConfirmationIsHiddenFromOtherAccounts() {
        val task = JSONObject("""{"can_owner_confirm":false,"waiting_for_verification":true,"steps":[{"step_id":"s1","state":"awaiting_verification"}]}""")
        assertEquals(null, TaskStatusPresentation.ownerConfirmationStepId(task))
    }

    @Test fun ownerConfirmationIsHiddenWhenNoVerificationIsPending() {
        val task = JSONObject("""{"can_owner_confirm":true,"waiting_for_verification":false,"steps":[{"step_id":"s1","state":"awaiting_verification"}]}""")
        assertEquals(null, TaskStatusPresentation.ownerConfirmationStepId(task))
    }

    @Test fun ownerConfirmationDoesNotSelectCompletedSteps() {
        val task = JSONObject("""{"can_owner_confirm":true,"waiting_for_verification":true,"steps":[{"step_id":"done","state":"completed"},{"step_id":"pending","state":"awaiting_verification"}]}""")
        assertEquals("pending", TaskStatusPresentation.ownerConfirmationStepId(task))
    }
    @Test fun ownerConfirmationRejectsMissingStepId() {
        val task = JSONObject("""{"can_owner_confirm":true,"waiting_for_verification":true,"steps":[{"state":"awaiting_verification"}]}""")
        assertEquals(null, TaskStatusPresentation.ownerConfirmationStepId(task))
    }

    @Test fun originCancellationRequiresBackendEligibility() {
        val task = JSONObject("""{"can_cancel_origin":true,"state":"running"}""")
        assertEquals(true, TaskStatusPresentation.canCancelOriginTask(task))
        assertEquals(false, TaskStatusPresentation.canCancelOriginTask(
            JSONObject("""{"can_cancel_origin":false,"state":"running"}""")
        ))
    }

    @Test fun originCancellationIsHiddenForTerminalTasks() {
        for (state in listOf("completed", "failed", "cancelled", "canceled")) {
            assertEquals(false, TaskStatusPresentation.canCancelOriginTask(
                JSONObject("""{"can_cancel_origin":true,"state":"$state"}""")
            ))
        }
    }

    @Test fun originCancellationFailsClosedForMissingStateOrPermission() {
        assertEquals(false, TaskStatusPresentation.canCancelOriginTask(JSONObject("""{"state":"running"}""")))
        assertEquals(false, TaskStatusPresentation.canCancelOriginTask(JSONObject("""{"can_cancel_origin":true}""")))
    }
}
