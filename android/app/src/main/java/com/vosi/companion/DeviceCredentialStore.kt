package com.vosi.companion

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONObject
import java.security.KeyStore
import java.security.KeyPair
import java.security.KeyPairGenerator
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Encrypts the VOSI device credential with an AES key held by Android Keystore.
 * Only ciphertext and the GCM IV are stored in app-private preferences.
 */
object DeviceCredentialStore {
    private const val KEY_ALIAS = "vosi_device_credential_v1"
    private const val PREFS = "vosi_device_secure_state"
    private const val CIPHERTEXT = "credential_ciphertext"
    private const val IV = "credential_iv"
    private const val SIGNING_ALIAS = "cherry_device_receipt_p256_v1"

    fun save(context: Context, credentialJson: String) {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey())
        val encrypted = cipher.doFinal(credentialJson.toByteArray(Charsets.UTF_8))
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .putString(IV, Base64.encodeToString(cipher.iv, Base64.NO_WRAP))
            .putString(CIPHERTEXT, Base64.encodeToString(encrypted, Base64.NO_WRAP))
            .apply()
        VosiBackgroundTaskScheduler.ensureScheduled(context)
    }

    fun load(context: Context): JSONObject? {
        val preferences = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val ivText = preferences.getString(IV, null) ?: return null
        val encryptedText = preferences.getString(CIPHERTEXT, null) ?: return null
        return try {
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            val iv = Base64.decode(ivText, Base64.NO_WRAP)
            val encrypted = Base64.decode(encryptedText, Base64.NO_WRAP)
            cipher.init(Cipher.DECRYPT_MODE, getOrCreateKey(), GCMParameterSpec(128, iv))
            JSONObject(String(cipher.doFinal(encrypted), Charsets.UTF_8))
        } catch (_: Exception) {
            null
        }
    }

    fun clear(context: Context) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().clear().apply()
        // Revoke local signing identity on disconnect so the next pairing gets a fresh key.
        try {
            val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
            if (keyStore.containsAlias(SIGNING_ALIAS)) keyStore.deleteEntry(SIGNING_ALIAS)
            if (keyStore.containsAlias(KEY_ALIAS)) keyStore.deleteEntry(KEY_ALIAS)
        } catch (_: Exception) {
            // The backend credential has already been cleared locally; stale aliases
            // cannot authenticate without a newly issued device token.
        }
    }


    private const val PENDING_IV = "pending_receipt_iv"
    private const val PENDING_CIPHERTEXT = "pending_receipt_ciphertext"
    private const val PENDING_AAD = "cherry-ai-pending-receipt-v1"

    /** Persist the exact signed result before network submission using Android Keystore AES-GCM. */
    fun savePendingReceipt(context: Context, path: String, body: JSONObject, accountId: String,
        deviceId: String, taskId: String, stepId: String, claimAttempt: Int, receiptId: String) {
        require(path == "/agent/tasks/$taskId/steps/$stepId/result")
        require(accountId.length <= 128 && deviceId.isNotBlank() && deviceId.length <= 128)
        require(taskId.isNotBlank() && taskId.length <= 128 && stepId.isNotBlank() && stepId.length <= 128)
        require(claimAttempt in 1..2_147_483_647 && receiptId.length in 16..128)
        require(body.toString().toByteArray(Charsets.UTF_8).size <= 16_384)
        val record = JSONObject().put("version", 1).put("path", path).put("body", body)
            .put("account_id", accountId).put("device_id", deviceId).put("task_id", taskId)
            .put("step_id", stepId).put("claim_attempt", claimAttempt).put("receipt_id", receiptId)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey())
        cipher.updateAAD(PENDING_AAD.toByteArray(Charsets.UTF_8))
        val encrypted = cipher.doFinal(record.toString().toByteArray(Charsets.UTF_8))
        check(context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .putString(PENDING_IV, Base64.encodeToString(cipher.iv, Base64.NO_WRAP))
            .putString(PENDING_CIPHERTEXT, Base64.encodeToString(encrypted, Base64.NO_WRAP))
            .commit()) { "Could not durably store the pending Android receipt." }
    }

    /** Return only a record bound to this exact pairing identity. */
    fun loadPendingReceipt(context: Context, accountId: String, deviceId: String): JSONObject? {
        val preferences = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val ivText = preferences.getString(PENDING_IV, null) ?: return null
        val encryptedText = preferences.getString(PENDING_CIPHERTEXT, null) ?: return null
        val record = try {
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, getOrCreateKey(), GCMParameterSpec(128, Base64.decode(ivText, Base64.NO_WRAP)))
            cipher.updateAAD(PENDING_AAD.toByteArray(Charsets.UTF_8))
            JSONObject(String(cipher.doFinal(Base64.decode(encryptedText, Base64.NO_WRAP)), Charsets.UTF_8))
        } catch (error: Exception) {
            throw IllegalStateException("Pending Android receipt failed authenticated decryption.", error)
        }
        require(record.optInt("version", -1) == 1)
        val body = record.optJSONObject("body") ?: throw IllegalStateException("Pending Android receipt body is malformed.")
        require(body.toString().toByteArray(Charsets.UTF_8).size <= 16_384)
        if (record.optString("account_id") != accountId || record.optString("device_id") != deviceId) {
            clearPendingReceipt(context, record.optString("receipt_id"))
            return null
        }
        val taskId = record.getString("task_id")
        val stepId = record.getString("step_id")
        require(record.getString("path") == "/agent/tasks/$taskId/steps/$stepId/result")
        require(record.getInt("claim_attempt") in 1..2_147_483_647)
        require(body.optInt("claim_attempt", -1) == record.getInt("claim_attempt"))
        require(body.optJSONObject("receipt")?.optString("receipt_id") == record.getString("receipt_id"))
        return record
    }

    /** Clear only the exact receipt that received a valid backend acknowledgement. */
    fun clearPendingReceipt(context: Context, receiptId: String) {
        val pending = loadPendingReceiptWithoutIdentity(context) ?: return
        if (pending.optString("receipt_id") != receiptId) return
        check(context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .remove(PENDING_IV).remove(PENDING_CIPHERTEXT).commit()) {
            "Could not clear the acknowledged Android receipt."
        }
    }

    private fun loadPendingReceiptWithoutIdentity(context: Context): JSONObject? {
        val preferences = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val ivText = preferences.getString(PENDING_IV, null) ?: return null
        val encryptedText = preferences.getString(PENDING_CIPHERTEXT, null) ?: return null
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, getOrCreateKey(), GCMParameterSpec(128, Base64.decode(ivText, Base64.NO_WRAP)))
        cipher.updateAAD(PENDING_AAD.toByteArray(Charsets.UTF_8))
        return JSONObject(String(cipher.doFinal(Base64.decode(encryptedText, Base64.NO_WRAP)), Charsets.UTF_8))
    }

    fun signingPublicKeyPem(): String {
        val body = Base64.encodeToString(getOrCreateSigningKeyPair().public.encoded, Base64.NO_WRAP)
        return "-----BEGIN PUBLIC KEY-----\n$body\n-----END PUBLIC KEY-----\n"
    }

    fun signReceipt(payload: JSONObject): String {
        val signer = Signature.getInstance("SHA256withECDSA")
        signer.initSign(getOrCreateSigningKeyPair().private)
        val canonical = AndroidReceiptProtocol.signingBytes(payload)
        signer.update(canonical)
        val signature = Base64.encodeToString(signer.sign(), Base64.NO_WRAP)
        val completeReceipt = JSONObject(payload.toString()).put("signature", signature)
        require(AndroidReceiptProtocol.canonicalBytes(completeReceipt).size <= 10_000) {
            "Signed execution receipt exceeds the backend's 10 KB limit."
        }
        return signature
    }

    fun argumentsSha256(arguments: JSONObject): String =
        AndroidReceiptProtocol.argumentsSha256(arguments)

    private fun getOrCreateSigningKeyPair(): KeyPair {
        val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        val privateKey = keyStore.getKey(SIGNING_ALIAS, null) as? java.security.PrivateKey
        val certificate = keyStore.getCertificate(SIGNING_ALIAS)
        if (privateKey != null && certificate != null) return KeyPair(certificate.publicKey, privateKey)
        val generator = KeyPairGenerator.getInstance("EC", "AndroidKeyStore")
        val spec = KeyGenParameterSpec.Builder(
            SIGNING_ALIAS, KeyProperties.PURPOSE_SIGN or KeyProperties.PURPOSE_VERIFY
        )
            .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
            .setDigests(KeyProperties.DIGEST_SHA256)
            .build()
        generator.initialize(spec)
        return generator.generateKeyPair()
    }

    private fun getOrCreateKey(): SecretKey {
        val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        val existing = keyStore.getKey(KEY_ALIAS, null) as? SecretKey
        if (existing != null) return existing

        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        val specification = KeyGenParameterSpec.Builder(
            KEY_ALIAS,
            KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT
        )
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setRandomizedEncryptionRequired(true)
            .build()
        generator.init(specification)
        return generator.generateKey()
    }
}
