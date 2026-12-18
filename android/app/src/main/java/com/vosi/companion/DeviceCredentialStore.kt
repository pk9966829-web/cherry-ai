package com.vosi.companion

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONArray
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
internal fun hasCompleteCredentialEnvelope(ivText: String?, encryptedText: String?): Boolean =
    !ivText.isNullOrBlank() && !encryptedText.isNullOrBlank()

object DeviceCredentialStore {
    private const val KEY_ALIAS = "vosi_device_credential_v1"
    private const val PREFS = "vosi_device_secure_state"
    private const val CIPHERTEXT = "credential_ciphertext"
    private const val IV = "credential_iv"
    private const val SIGNING_ALIAS = "cherry_device_receipt_p256_v1"

    fun save(context: Context, credentialJson: String) {
        val credential = JSONObject(credentialJson)
        require(credential.optString("backend_url").isNotBlank() &&
            credential.optString("device_id").isNotBlank() &&
            credential.optString("device_token").isNotBlank()) {
            "A complete paired-device credential is required."
        }
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey())
        val encrypted = cipher.doFinal(credentialJson.toByteArray(Charsets.UTF_8))
        val saved = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .putString(IV, Base64.encodeToString(cipher.iv, Base64.NO_WRAP))
            .putString(CIPHERTEXT, Base64.encodeToString(encrypted, Base64.NO_WRAP))
            .commit()
        if (!saved) {
            clear(context)
            throw IllegalStateException("Android could not persist the encrypted device credential.")
        }
        VosiBackgroundTaskScheduler.ensureScheduled(context)
    }

    fun load(context: Context): JSONObject? {
        val preferences = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val ivText = preferences.getString(IV, null)
        val encryptedText = preferences.getString(CIPHERTEXT, null)
        if (ivText == null && encryptedText == null) return null
        if (!hasCompleteCredentialEnvelope(ivText, encryptedText)) {
            clear(context)
            return null
        }
        return try {
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            val iv = Base64.decode(ivText, Base64.NO_WRAP)
            val encrypted = Base64.decode(encryptedText, Base64.NO_WRAP)
            cipher.init(Cipher.DECRYPT_MODE, getOrCreateKey(), GCMParameterSpec(128, iv))
            val credential = JSONObject(String(cipher.doFinal(encrypted), Charsets.UTF_8))
            require(credential.optString("backend_url").isNotBlank() &&
                credential.optString("device_id").isNotBlank() &&
                credential.optString("device_token").isNotBlank()) {
                "Stored paired-device credential is incomplete."
            }
            credential
        } catch (_: Exception) {
            // Do not keep retrying with corrupt ciphertext or an orphaned key.
            // A fresh pairing creates a new encrypted credential and signing key.
            clear(context)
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


    fun signingPublicKeyPem(): String {
        val body = Base64.encodeToString(getOrCreateSigningKeyPair().public.encoded, Base64.NO_WRAP)
        return "-----BEGIN PUBLIC KEY-----\n$body\n-----END PUBLIC KEY-----\n"
    }

    fun signReceipt(payload: JSONObject): String {
        val signer = Signature.getInstance("SHA256withECDSA")
        signer.initSign(getOrCreateSigningKeyPair().private)
        signer.update(canonicalJson(payload).toByteArray(Charsets.UTF_8))
        return Base64.encodeToString(signer.sign(), Base64.NO_WRAP)
    }

    fun argumentsSha256(arguments: JSONObject): String = sha256(canonicalJson(arguments))

    private fun canonicalJson(value: JSONObject): String {
        val keys = value.keys().asSequence().toList().sorted()
        return keys.joinToString(prefix = "{", postfix = "}", separator = ",") { key ->
            JSONObject.quote(key) + ":" + canonicalValue(value.get(key))
        }
    }

    private fun canonicalValue(value: Any?): String = when (value) {
        null, JSONObject.NULL -> "null"
        is JSONObject -> canonicalJson(value)
        is JSONArray -> (0 until value.length()).joinToString(prefix = "[", postfix = "]", separator = ",") {
            canonicalValue(value.get(it))
        }
        is String -> JSONObject.quote(value)
        is Number, is Boolean -> value.toString()
        else -> JSONObject.quote(value.toString())
    }

    private fun sha256(value: String): String {
        val digest = java.security.MessageDigest.getInstance("SHA-256")
            .digest(value.toByteArray(Charsets.UTF_8))
        return digest.joinToString("") { "%02x".format(it) }
    }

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
