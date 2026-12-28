package com.vosi.companion

import android.content.Context
import android.util.Base64
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class DeviceCredentialStoreRecoveryTest {
    private lateinit var context: Context

    @Before
    fun setUp() {
        context = InstrumentationRegistry.getInstrumentation().targetContext
        DeviceCredentialStore.clear(context)
    }

    @After
    fun tearDown() {
        DeviceCredentialStore.clear(context)
    }

    private fun saveReceipt(receiptId: String = "receipt-1234567890123456") {
        val body = JSONObject()
            .put("success", true)
            .put("verified", true)
            .put("claim_attempt", 3)
            .put("receipt", JSONObject().put("receipt_id", receiptId))
        DeviceCredentialStore.savePendingReceipt(
            context = context,
            path = "/agent/tasks/task-123/steps/step-456/result",
            body = body,
            accountId = "account-1",
            deviceId = "device-1",
            taskId = "task-123",
            stepId = "step-456",
            claimAttempt = 3,
            receiptId = receiptId
        )
    }

    @Test
    fun pendingReceiptIsEncryptedAndDurablyReloadable() {
        saveReceipt()
        val preferences = context.getSharedPreferences("vosi_device_secure_state", Context.MODE_PRIVATE)
        val ciphertext = preferences.getString("pending_receipt_ciphertext", null)

        assertNotNull("Encrypted pending receipt must be committed", ciphertext)
        assertFalse("Preferences must not contain the plaintext receipt", ciphertext!!.contains("receipt_id"))

        val restored = DeviceCredentialStore.loadPendingReceipt(context, "account-1", "device-1")
        assertNotNull(restored)
        assertEquals("task-123", restored!!.getString("task_id"))
        assertEquals("step-456", restored.getString("step_id"))
        assertEquals(3, restored.getInt("claim_attempt"))
        assertEquals("receipt-1234567890123456", restored.getString("receipt_id"))
        assertEquals("receipt-1234567890123456",
            restored.getJSONObject("body").getJSONObject("receipt").getString("receipt_id"))
    }

    @Test
    fun pendingReceiptIsDiscardedWhenPairingIdentityChanges() {
        saveReceipt()

        val restored = DeviceCredentialStore.loadPendingReceipt(context, "another-account", "device-1")

        assertNull(restored)
        val preferences = context.getSharedPreferences("vosi_device_secure_state", Context.MODE_PRIVATE)
        assertNull(preferences.getString("pending_receipt_iv", null))
        assertNull(preferences.getString("pending_receipt_ciphertext", null))
    }

    @Test
    fun acknowledgementClearsOnlyTheExactReceiptId() {
        saveReceipt()

        DeviceCredentialStore.clearPendingReceipt(context, "different-receipt-123456")

        assertNotNull(DeviceCredentialStore.loadPendingReceipt(context, "account-1", "device-1"))
        DeviceCredentialStore.clearPendingReceipt(context, "receipt-1234567890123456")
        assertNull(DeviceCredentialStore.loadPendingReceipt(context, "account-1", "device-1"))
    }

    @Test
    fun authenticatedDecryptionRejectsTamperedCiphertext() {
        saveReceipt()
        val preferences = context.getSharedPreferences("vosi_device_secure_state", Context.MODE_PRIVATE)
        val tampered = Base64.encodeToString(byteArrayOf(1, 2, 3, 4, 5), Base64.NO_WRAP)
        check(preferences.edit().putString("pending_receipt_ciphertext", tampered).commit())

        assertThrows(IllegalStateException::class.java) {
            DeviceCredentialStore.loadPendingReceipt(context, "account-1", "device-1")
        }
    }
}
