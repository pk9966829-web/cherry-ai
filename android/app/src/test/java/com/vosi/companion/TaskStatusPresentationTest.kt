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
}
