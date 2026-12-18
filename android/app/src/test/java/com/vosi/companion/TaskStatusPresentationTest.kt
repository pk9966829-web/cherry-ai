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
    @Test fun trustSummaryReportsIntegrityAndVerificationSeparately() {
        val summary = JSONObject("""{
            "ledger_integrity":{"valid":true,"event_count":7},
            "evidence_summary":[
                {"execution_success":true,"outcome_verified":true},
                {"execution_success":true,"outcome_verified":false}
            ],
            "approval_history":[{},{}],
            "events_page":{"has_more":true}
        }""")
        val rendered = TaskStatusPresentation.trustSummary(summary)
        org.junit.Assert.assertTrue(rendered.contains("Integrity verified"))
        org.junit.Assert.assertTrue(rendered.contains("Recorded events: 7"))
        org.junit.Assert.assertTrue(rendered.contains("Steps executed: 2"))
        org.junit.Assert.assertTrue(rendered.contains("Outcomes verified: 1"))
        org.junit.Assert.assertTrue(rendered.contains("Approval decisions: 2"))
        org.junit.Assert.assertTrue(rendered.contains("Additional history"))
    }

    @Test fun invalidLedgerIsNeverPresentedAsVerified() {
        val summary = JSONObject("""{"ledger_integrity":{"valid":false,"event_count":3}}""")
        assertEquals(true, TaskStatusPresentation.trustSummary(summary).contains("Integrity check failed"))
    }

    @Test fun missingOrMalformedTrustFieldsFailClosedWithoutCrashing() {
        val summary = JSONObject("""{"ledger_integrity":{"valid":"yes","event_count":-9},"approval_history":"invalid"}""")
        val rendered = TaskStatusPresentation.trustSummary(summary)
        assertEquals(true, rendered.contains("Integrity check failed"))
        assertEquals(true, rendered.contains("Recorded events: 0"))
        assertEquals(true, rendered.contains("Approval decisions: 0"))
    }

    @Test fun eventTimelineStripsMarkupAndBoundsUntrustedFields() {
        val events = org.json.JSONArray().put(JSONObject().apply {
            put("event_type", "<script>step_started</script>")
            put("step_id", "safe-step<script>alert(1)</script>")
            put("occurred_at", "2026-12-18T10:20:30Z<script>")
            put("metadata", JSONObject().put("private", "never render"))
        })
        val label = TaskStatusPresentation.eventLabels(events).single()
        assertEquals(false, label.contains("<"))
        assertEquals(false, label.contains(">"))
        assertEquals(false, label.contains("never render"))
        assertEquals(true, label.contains("safe-stepscriptalert1script"))
    }

    @Test fun staleWorkerClaimClearlyWarnsThatExternalOutcomeIsUnknown() {
        val events = org.json.JSONArray().put(JSONObject("""{
            "event_type":"stale_claim_outcome_unknown",
            "step_id":"native-action",
            "occurred_at":"2026-12-18T10:20:30Z",
            "metadata":{"private":"not shown"}
        }"""))
        val label = TaskStatusPresentation.eventLabels(events).single()
        org.junit.Assert.assertTrue(label.contains("action outcome unknown"))
        org.junit.Assert.assertTrue(label.contains("owner review required"))
        org.junit.Assert.assertEquals(false, label.contains("not shown"))
    }

    @Test fun eventTimelineOmitsRawMetadataAndSanitizesLabels() {
        val events = org.json.JSONArray().put(JSONObject("""{
            "event_type":"step_approved",
            "step_id":"step-1",
            "occurred_at":"2026-12-18T10:20:30+00:00",
            "metadata":{"secret":"must-not-be-rendered"}
        }"""))
        val labels = TaskStatusPresentation.eventLabels(events)
        assertEquals(1, labels.size)
        org.junit.Assert.assertTrue(labels[0].contains("step approved"))
        org.junit.Assert.assertTrue(labels[0].contains("step-1"))
        org.junit.Assert.assertEquals(false, labels[0].contains("must-not-be-rendered"))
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
