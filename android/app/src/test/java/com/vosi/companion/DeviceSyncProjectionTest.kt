package com.vosi.companion

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class DeviceSyncProjectionTest {
    @Test
    fun appliesProfileAndDeviceMetadataInCursorOrder() {
        val events = JSONArray()
            .put(JSONObject().put("cursor", 2).put("event_id", "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa").put("created_at", "2026-12-20T00:00:00+00:00").put("event_type", "device.linked")
                .put("entity_id", "device-a")
                .put("payload", JSONObject().put("platform", "android").put("label", "Phone")))
            .put(JSONObject().put("cursor", 4).put("event_id", "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb").put("created_at", "2026-12-20T00:00:00+00:00").put("event_type", "profile.updated")
                .put("entity_id", "profile").put("payload", JSONObject().put("revision", 3)))
        val result = DeviceSyncProjection.applyPage(events, 1, 2, JSONObject())
        assertEquals(4L, result.cursor)
        assertEquals(3, result.profileRevision)
        assertEquals("Phone", result.linkedDevices.getJSONObject("device-a").getString("label"))
    }

    @Test
    fun unlinkTombstoneRemovesDevice() {
        val initial = JSONObject().put("device-a",
            JSONObject().put("platform", "desktop").put("label", "PC"))
        val event = JSONArray().put(JSONObject().put("cursor", 8).put("event_id", "cccccccccccccccccccccccccccccccc").put("created_at", "2026-12-20T00:00:00+00:00").put("event_type", "device.unlinked")
            .put("entity_id", "device-a")
            .put("payload", JSONObject().put("platform", "desktop").put("label", "PC")))
        val result = DeviceSyncProjection.applyPage(event, 7, 0, initial)
        assertEquals(false, result.linkedDevices.has("device-a"))
    }

    @Test
    fun rejectsDuplicateOrOutOfOrderCursor() {
        val events = JSONArray()
            .put(JSONObject().put("cursor", 2).put("event_id", "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa").put("created_at", "2026-12-20T00:00:00+00:00").put("event_type", "profile.updated")
                .put("entity_id", "profile").put("payload", JSONObject().put("revision", 1)))
            .put(JSONObject().put("cursor", 2).put("event_id", "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee")
                .put("created_at", "2026-12-20T00:00:00+00:00").put("event_type", "profile.updated")
                .put("entity_id", "profile").put("payload", JSONObject().put("revision", 2)))
        assertThrows(IllegalArgumentException::class.java) {
            DeviceSyncProjection.applyPage(events, 1, 0, JSONObject())
        }
    }

    @Test
    fun rejectsSecretFieldsAndUnknownEvents() {
        val secret = JSONArray().put(JSONObject().put("cursor", 1).put("event_id", "dddddddddddddddddddddddddddddddd").put("created_at", "2026-12-20T00:00:00+00:00").put("event_type", "profile.updated")
            .put("entity_id", "profile")
            .put("payload", JSONObject().put("revision", 1).put("ciphertext", "secret")))
        assertThrows(IllegalArgumentException::class.java) {
            DeviceSyncProjection.applyPage(secret, 0, 0, JSONObject())
        }
        val unknown = JSONArray().put(JSONObject().put("cursor", 1).put("event_id", "dddddddddddddddddddddddddddddddd").put("created_at", "2026-12-20T00:00:00+00:00").put("event_type", "task.execute")
            .put("entity_id", "task").put("payload", JSONObject()))
        assertThrows(IllegalArgumentException::class.java) {
            DeviceSyncProjection.applyPage(unknown, 0, 0, JSONObject())
        }
    }
}
