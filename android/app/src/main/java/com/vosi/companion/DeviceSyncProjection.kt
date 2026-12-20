package com.vosi.companion

import org.json.JSONArray
import org.json.JSONObject

internal data class DeviceSyncSnapshot(
    val cursor: Long,
    val profileRevision: Int,
    val linkedDevices: JSONObject
)

/** Strict, replay-safe metadata projection. It never executes commands or handles credentials. */
internal object DeviceSyncProjection {
    fun applyPage(
        events: JSONArray,
        initialCursor: Long,
        initialProfileRevision: Int,
        initialLinkedDevices: JSONObject
    ): DeviceSyncSnapshot {
        require(initialCursor >= 0L && initialProfileRevision >= 0) { "Invalid local synchronization checkpoint." }
        var cursor = initialCursor
        var revision = initialProfileRevision
        val devices = JSONObject(initialLinkedDevices.toString())

        for (index in 0 until events.length()) {
            val event = events.optJSONObject(index)
                ?: throw IllegalArgumentException("Synchronization event must be an object.")
            val eventCursor = exactLong(event.opt("cursor"))
                ?: throw IllegalArgumentException("Synchronization event cursor is invalid.")
            require(eventCursor > cursor) { "Synchronization events must have strictly increasing cursors." }
            require(keys(event) == setOf("cursor", "event_id", "event_type", "entity_id", "payload", "created_at")) {
                "Synchronization event schema is invalid."
            }
            val eventId = event.opt("event_id") as? String
            val createdAt = event.opt("created_at") as? String
            require(!eventId.isNullOrBlank() && eventId.length <= 64) { "Synchronization event ID is invalid." }
            require(!createdAt.isNullOrBlank() && createdAt.length <= 40) { "Synchronization event timestamp is invalid." }
            require(eventId.matches(Regex("[a-fA-F0-9]{32}"))) { "Synchronization event ID is invalid." }
            val eventType = event.opt("event_type") as? String
                ?: throw IllegalArgumentException("Synchronization event type is invalid.")
            val entityId = event.opt("entity_id") as? String
                ?: throw IllegalArgumentException("Synchronization entity ID is invalid.")
            require(entityId.isNotBlank() && entityId.length <= 128) { "Synchronization entity ID is invalid." }
            val payload = event.optJSONObject("payload")
                ?: throw IllegalArgumentException("Synchronization event payload is missing.")

            when (eventType) {
                "profile.updated" -> {
                    require(keys(payload) == setOf("revision")) { "Profile event schema is invalid." }
                    val nextRevision = exactLong(payload.opt("revision"))
                        ?: throw IllegalArgumentException("Profile revision is invalid.")
                    require(nextRevision in 1..Int.MAX_VALUE.toLong() && nextRevision >= revision) {
                        "Profile revision moved backwards or exceeded its limit."
                    }
                    revision = nextRevision.toInt()
                }
                "device.linked" -> {
                    validateDevicePayload(payload)
                    devices.put(entityId, JSONObject()
                        .put("platform", payload.getString("platform"))
                        .put("label", payload.getString("label")))
                }
                "device.unlinked" -> {
                    validateDevicePayload(payload)
                    devices.remove(entityId)
                }
                else -> throw IllegalArgumentException("Unsupported synchronization event type.")
            }
            cursor = eventCursor
        }
        return DeviceSyncSnapshot(cursor, revision, devices)
    }

    private fun validateDevicePayload(payload: JSONObject) {
        require(keys(payload) == setOf("platform", "label")) { "Device event schema is invalid." }
        val platform = payload.optString("platform")
        val label = payload.optString("label")
        require(platform in setOf("android", "desktop", "browser")) { "Device platform is invalid." }
        require(label.isNotBlank() && label.length <= 80) { "Device label is invalid." }
    }

    private fun keys(value: JSONObject): Set<String> {
        val result = mutableSetOf<String>()
        val iterator = value.keys()
        while (iterator.hasNext()) result.add(iterator.next())
        return result
    }

    private fun exactLong(value: Any?): Long? {
        if (value !is Number) return null
        val doubleValue = value.toDouble()
        if (!doubleValue.isFinite() || doubleValue % 1.0 != 0.0) return null
        val longValue = value.toLong()
        return if (longValue.toDouble() == doubleValue) longValue else null
    }
}
