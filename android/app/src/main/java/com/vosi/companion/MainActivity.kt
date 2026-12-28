package com.vosi.companion

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.app.AlarmManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import android.os.Build
import android.media.AudioManager
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.provider.ContactsContract
import android.provider.Settings
import android.speech.RecognizerIntent
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.text.InputType
import android.view.Gravity
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Switch
import android.widget.TextView
import java.util.Calendar
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.Locale
import java.util.UUID
import kotlin.concurrent.thread

class MainActivity : Activity() {
    private lateinit var status: TextView
    private lateinit var contactName: EditText
    private lateinit var phoneNumber: EditText
    private lateinit var whatsappMessage: EditText
    private lateinit var companionToken: EditText
    private lateinit var syncButton: Button
    private lateinit var messagesContainer: LinearLayout
    private lateinit var deviceBackendUrl: EditText
    private lateinit var devicePairingCode: EditText
    private lateinit var deviceStatus: TextView
    private lateinit var pairDeviceButton: Button
    private lateinit var heartbeatDeviceButton: Button
    private lateinit var disconnectDeviceButton: Button
    private lateinit var deviceCommandInput: EditText
    private lateinit var sendDeviceCommandButton: Button
    private lateinit var cancelDeviceTaskButton: Button
    private lateinit var reviewTaskApprovalsButton: Button
    private lateinit var voiceConversationButton: Button
    private lateinit var speakResponseButton: Button
    private lateinit var dismissSpeechButton: Button
    private var pendingSpeechText: String? = null
    @Volatile private var activityResumed = false
    @Volatile private var textToSpeechReady = false
    private var textToSpeech: TextToSpeech? = null
    private var speechAudioFocusRequest: AudioFocusRequest? = null
    private var activeSpeechUtteranceId: String? = null
    private val speechAudioFocusListener = AudioManager.OnAudioFocusChangeListener { focusChange ->
        if (focusChange == AudioManager.AUDIOFOCUS_LOSS ||
            focusChange == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT
        ) {
            runOnUiThread { stopCompanionSpeech() }
        }
    }
    private val contactsPermission = 100
    private val callPermission = 101
    private val voicePermission = 103
    private val voiceRequest = 104
    @Volatile private var voiceRecognitionPending = false
    @Volatile private var voiceTurnInProgress = false
    @Volatile private var voiceSessionGeneration = 0

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(28, 28, 28, 28)
            gravity = Gravity.TOP
        }
        val heading = TextView(this).apply {
            text = "CHERRY AI Companion"
            textSize = 26f
        }
        val subtitle = TextView(this).apply {
            text = "Phone tools and your personal WhatsApp, with permissions you control."
            textSize = 15f
            setPadding(0, 10, 0, 18)
        }
        contactName = EditText(this).apply {
            hint = "Contact name (for example, Dad)"
            isSingleLine = true
        }
        phoneNumber = EditText(this).apply {
            hint = "Phone number with country code (e.g. 919876543210)"
            isSingleLine = true
            inputType = 3
        }
        status = TextView(this).apply {
            text = "Contacts are only read after you grant permission."
            textSize = 14f
            setPadding(0, 14, 0, 14)
        }

        val findButton = Button(this).apply {
            text = "Find contact"
            setOnClickListener { findContact() }
        }
        val callButton = Button(this).apply {
            text = "Call this number"
            setOnClickListener { confirmAndCall() }
        }

        root.addView(heading)
        root.addView(subtitle)

        root.addView(TextView(this).apply {
            text = "ANDROID SCREEN UNDERSTANDING"
            textSize = 13f
            setPadding(0, 18, 0, 4)
        })
        root.addView(TextView(this).apply {
            text = "Optional accessibility access reads visible non-editable labels only. Password screens clear the observation. Screen labels remain local on this phone and are not sent to the backend."
            textSize = 13f
            setPadding(0, 4, 0, 8)
        })
        root.addView(Button(this).apply {
            text = if (CherryScreenUnderstandingService.isEnabled(this@MainActivity)) {
                "Manage screen understanding access"
            } else {
                "Enable screen understanding (Accessibility)"
            }
            setOnClickListener {
                startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
            }
        }, matchWidth())
        root.addView(Button(this).apply {
            text = "View latest locally observed screen labels"
            setOnClickListener { showLatestScreenObservation() }
        }, matchWidth())

        root.addView(TextView(this).apply {
            text = "ANDROID APP CONTROL"
            textSize = 13f
            setPadding(0, 18, 0, 4)
        })
        root.addView(TextView(this).apply {
            text = "Browse launchable apps on this phone. CHERRY AI only opens an app after you review and confirm the selection."
            textSize = 13f
            setPadding(0, 4, 0, 8)
        })
        root.addView(Button(this).apply {
            text = "Browse installed apps"
            setOnClickListener { showLaunchableApps() }
        }, matchWidth())

        root.addView(TextView(this).apply {
            text = "PHONE SETTINGS & SYSTEM CONTROL"
            textSize = 13f
            setPadding(0, 18, 0, 4)
        })
        root.addView(Button(this).apply {
            text = "Phone battery and device status"
            setOnClickListener { showPhoneBatteryStatus() }
        }, matchWidth())
        root.addView(Button(this).apply {
            text = "Media volume up"
            setOnClickListener { adjustPhoneMediaVolume(AudioManager.ADJUST_RAISE) }
        }, matchWidth())
        root.addView(Button(this).apply {
            text = "Media volume down"
            setOnClickListener { adjustPhoneMediaVolume(AudioManager.ADJUST_LOWER) }
        }, matchWidth())
        root.addView(Button(this).apply {
            text = "Mute / unmute media"
            setOnClickListener { togglePhoneMediaMute() }
        }, matchWidth())
        root.addView(Button(this).apply {
            text = "Open brightness settings"
            setOnClickListener { openPhoneDisplaySettings() }
        }, matchWidth())
        root.addView(Button(this).apply {
            text = "Open internet / Wi-Fi controls"
            setOnClickListener { openPhoneInternetPanel() }
        }, matchWidth())
        root.addView(Button(this).apply {
            text = "Open Bluetooth controls"
            setOnClickListener { openPhoneBluetoothPanel() }
        }, matchWidth())

        root.addView(TextView(this).apply {
            text = "CONNECT THIS PHONE TO CHERRY AI"
            textSize = 13f
            setPadding(0, 8, 0, 4)
        })
        deviceBackendUrl = EditText(this).apply {
            hint = "CHERRY AI backend URL (USB ADB reverse: http://127.0.0.1:8001)"
            isSingleLine = true
            setText(
                getSharedPreferences("vosi_companion_settings", MODE_PRIVATE)
                    .getString("device_backend_url", "http://127.0.0.1:8001")
            )
        }
        devicePairingCode = EditText(this).apply {
            hint = "One-time CHERRY AI phone pairing code"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            isSingleLine = true
        }
        pairDeviceButton = Button(this).apply {
            text = "Pair this phone with CHERRY AI"
            setOnClickListener { pairPhoneDevice() }
        }
        deviceStatus = TextView(this).apply {
            textSize = 13f
            setPadding(0, 8, 0, 8)
        }
        deviceCommandInput = EditText(this).apply {
            hint = "Tell CHERRY AI: set an alarm for 5 PM on my PC, or search body spray on Flipkart"
            minLines = 2
        }
        sendDeviceCommandButton = Button(this).apply {
            text = "Send command to my CHERRY AI devices"
            setOnClickListener { sendDeviceTaskRequest() }
        }
        cancelDeviceTaskButton = Button(this).apply {
            text = "Cancel an active CHERRY AI task"
            setOnClickListener { cancelOriginTask() }
        }
        reviewTaskApprovalsButton = Button(this).apply {
            text = "Review pending CHERRY AI approvals"
            setOnClickListener { reviewOriginTaskApprovals() }
        }
        voiceConversationButton = Button(this).apply {
            text = "Talk to CHERRY AI"
            setOnClickListener { startVoiceConversation() }
        }
        speakResponseButton = Button(this).apply {
            text = "Speak"
            isEnabled = false
            setOnClickListener {
                if (text == "Stop") {
                    stopCompanionSpeech()
                    pendingSpeechText = null
                    text = "Speak"
                    isEnabled = false
                    dismissSpeechButton.isEnabled = false
                    return@setOnClickListener
                }
                val pending = pendingSpeechText ?: return@setOnClickListener
                isEnabled = false
                speakCompanionSpeech(pending, "vosi-approved-${System.currentTimeMillis()}")
                text = "Stop"
                isEnabled = true
            }
        }
        dismissSpeechButton = Button(this).apply {
            text = "Not now"
            isEnabled = false
            setOnClickListener {
                pendingSpeechText = null
                stopCompanionSpeech()
                isEnabled = false
                speakResponseButton.isEnabled = false
                speakResponseButton.text = "Speak"
            }
        }
        heartbeatDeviceButton = Button(this).apply {
            text = "Check CHERRY AI connection"
            setOnClickListener { heartbeatPhoneDevice() }
        }
        disconnectDeviceButton = Button(this).apply {
            text = "Disconnect this phone"
            setOnClickListener { disconnectPhoneDevice() }
        }
        root.addView(deviceBackendUrl, matchWidth())
        root.addView(devicePairingCode, matchWidth())
        root.addView(pairDeviceButton, matchWidth())
        root.addView(heartbeatDeviceButton, matchWidth())
        root.addView(disconnectDeviceButton, matchWidth())
        root.addView(deviceStatus)
        root.addView(Button(this).apply {
            text = "View cross-device task dashboard"
            setOnClickListener {
                val credential = DeviceCredentialStore.load(this@MainActivity)
                if (credential == null) {
                    deviceStatus.text = "Pair this phone with CHERRY AI first to view cross-device tasks."
                } else {
                    CrossDeviceTaskDashboard.show(this@MainActivity, credential)
                }
            }
        }, matchWidth())
        root.addView(deviceCommandInput, matchWidth())
        root.addView(sendDeviceCommandButton, matchWidth())
        root.addView(cancelDeviceTaskButton, matchWidth())
        root.addView(reviewTaskApprovalsButton, matchWidth())
        root.addView(voiceConversationButton, matchWidth())
        root.addView(speakResponseButton, matchWidth())
        root.addView(dismissSpeechButton, matchWidth())
        root.addView(Switch(this).apply {
            text = "Ask before speaking browser results"
            isChecked = true
            isEnabled = false
        }, matchWidth())

        root.addView(TextView(this).apply {
            text = "PHONE"
            textSize = 13f
            setPadding(0, 12, 0, 4)
        })
        root.addView(contactName, matchWidth())
        root.addView(findButton, matchWidth())
        root.addView(phoneNumber, matchWidth())
        root.addView(callButton, matchWidth())

        root.addView(TextView(this).apply {
            text = "WHATSAPP"
            textSize = 13f
            setPadding(0, 24, 0, 4)
        })
        root.addView(TextView(this).apply {
            text = "CHERRY AI reads WhatsApp notification previews. They stay on this phone unless you tap Sync with Desktop CHERRY AI. It does not access WhatsApp's private chat database."
            textSize = 13f
            setPadding(0, 4, 0, 8)
        })
        root.addView(Button(this).apply {
            text = "Enable WhatsApp notification access"
            setOnClickListener { openNotificationAccessSettings() }
        }, matchWidth())
        root.addView(Button(this).apply {
            text = "Refresh recent WhatsApp messages"
            setOnClickListener { refreshWhatsAppMessages() }
        }, matchWidth())

        companionToken = EditText(this).apply {
            hint = "Paste your private desktop pairing token"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            isSingleLine = true
            setText(
                getSharedPreferences("vosi_companion_settings", MODE_PRIVATE)
                    .getString("pairing_token", "")
            )
        }
        root.addView(companionToken, matchWidth())

        syncButton = Button(this).apply {
            text = "Sync WhatsApp with Desktop CHERRY AI"
            setOnClickListener { syncWhatsAppWithDesktop() }
        }
        root.addView(syncButton, matchWidth())
        root.addView(TextView(this).apply {
            text = "Send a new WhatsApp message"
            textSize = 14f
            setPadding(0, 12, 0, 2)
        })
        whatsappMessage = EditText(this).apply {
            hint = "Type the message to compose"
            minLines = 2
            gravity = Gravity.TOP
        }
        root.addView(whatsappMessage, matchWidth())
        root.addView(Button(this).apply {
            text = "Open WhatsApp chat"
            setOnClickListener { openWhatsAppChat() }
        }, matchWidth())
        root.addView(Button(this).apply {
            text = "Clear locally saved notification previews"
            setOnClickListener {
                WhatsAppNotificationListener.clearMessages(this@MainActivity)
                refreshWhatsAppMessages()
                status.text = "Saved WhatsApp notification previews cleared from this phone."
            }
        }, matchWidth())

        root.addView(Button(this).apply {
            text = "Manage notification preview retention"
            setOnClickListener { showNotificationRetentionOptions() }
        }, matchWidth())

        messagesContainer = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, 8, 0, 8)
        }
        root.addView(messagesContainer, matchWidth())
        root.addView(status)

        val scroll = ScrollView(this).apply {
            isFillViewport = true
            addView(root)
        }
        VosiLegacyTheme.apply(root, scroll)
        setContentView(scroll)
        textToSpeech = TextToSpeech(this) { result ->
            if (result == TextToSpeech.SUCCESS) {
                val speechAttributes = AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ASSISTANT)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build()
                textToSpeech?.setAudioAttributes(speechAttributes)
                val languageResult = textToSpeech?.setLanguage(Locale.getDefault())
                textToSpeechReady = languageResult != TextToSpeech.LANG_MISSING_DATA &&
                    languageResult != TextToSpeech.LANG_NOT_SUPPORTED
                textToSpeech?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                    override fun onStart(utteranceId: String?) {
                        AndroidActivityReporter.report(this@MainActivity, "android.tts.started", "STARTED", "Android speech playback started")
                    }
                    override fun onDone(utteranceId: String?) {
                        AndroidActivityReporter.report(this@MainActivity, "android.tts.completed", "COMPLETED", "Android speech playback finished")
                        runOnUiThread { finishCompanionSpeech(utteranceId) }
                    }
                    override fun onError(utteranceId: String?) {
                        AndroidActivityReporter.report(this@MainActivity, "android.tts.completed", "FAILED", "Android speech playback failed")
                        runOnUiThread { finishCompanionSpeech(utteranceId) }
                    }
                    override fun onStop(utteranceId: String?, interrupted: Boolean) {
                        runOnUiThread { finishCompanionSpeech(utteranceId) }
                    }
                })
            }
        }
        refreshPairedDeviceStatus()
        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 102)
        }
    }

    private val devicePollHandler = android.os.Handler(android.os.Looper.getMainLooper())
    private val devicePollRunnable = object : Runnable {
        override fun run() {
            if (::deviceStatus.isInitialized && DeviceCredentialStore.load(this@MainActivity) != null) {
                heartbeatPhoneDevice()
                devicePollHandler.postDelayed(this, 20000L)
            }
        }
    }

    override fun onResume() {
        super.onResume()
        activityResumed = true
        refreshWhatsAppMessages()
        if (::deviceStatus.isInitialized) {
            refreshPairedDeviceStatus()
            devicePollHandler.removeCallbacks(devicePollRunnable)
            devicePollHandler.post(devicePollRunnable)
        }
    }

    override fun onPause() {
        activityResumed = false
        stopCompanionSpeech()
        devicePollHandler.removeCallbacks(devicePollRunnable)
        super.onPause()
    }

    private fun showPhoneBatteryStatus() {
        val manager = getSystemService(Context.BATTERY_SERVICE) as android.os.BatteryManager
        val level = manager.getIntProperty(android.os.BatteryManager.BATTERY_PROPERTY_CAPACITY)
        val batteryIntent = registerReceiver(null, android.content.IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val statusValue = batteryIntent?.getIntExtra(android.os.BatteryManager.EXTRA_STATUS, -1) ?: -1
        val charging = statusValue == android.os.BatteryManager.BATTERY_STATUS_CHARGING ||
            statusValue == android.os.BatteryManager.BATTERY_STATUS_FULL
        val plugged = batteryIntent?.getIntExtra(android.os.BatteryManager.EXTRA_PLUGGED, 0) ?: 0
        val plugText = when (plugged) {
            android.os.BatteryManager.BATTERY_PLUGGED_AC -> "AC power"
            android.os.BatteryManager.BATTERY_PLUGGED_USB -> "USB power"
            android.os.BatteryManager.BATTERY_PLUGGED_WIRELESS -> "wireless charging"
            else -> if (charging) "charging" else "not plugged in"
        }
        AlertDialog.Builder(this)
            .setTitle("Phone status")
            .setMessage("Battery: ${if (level in 0..100) "$level%" else "unavailable"}\nCharging: ${if (charging) "yes" else "no"}\nPower source: $plugText\nAndroid API: ${Build.VERSION.SDK_INT}")
            .setPositiveButton("OK", null)
            .show()
    }

    private fun adjustPhoneMediaVolume(direction: Int) {
        val audio = getSystemService(Context.AUDIO_SERVICE) as AudioManager
        try {
            audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, direction, AudioManager.FLAG_SHOW_UI)
            deviceStatus.text = "Media volume adjusted using Android's system volume UI."
            AndroidActivityReporter.report(this, "android.operation.completed", "COMPLETED", "Android media volume adjusted")
        } catch (_: SecurityException) {
            deviceStatus.text = "Android denied media volume adjustment."
        }
    }

    private fun togglePhoneMediaMute() {
        val audio = getSystemService(Context.AUDIO_SERVICE) as AudioManager
        try {
            val current = audio.getStreamVolume(AudioManager.STREAM_MUSIC)
            if (current > 0) {
                audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_MUTE, AudioManager.FLAG_SHOW_UI)
            } else {
                audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_UNMUTE, AudioManager.FLAG_SHOW_UI)
            }
            deviceStatus.text = "Media mute state changed with a direct button action."
            AndroidActivityReporter.report(this, "android.operation.completed", "COMPLETED", "Android media mute changed")
        } catch (_: SecurityException) {
            deviceStatus.text = "Android denied media mute adjustment."
        }
    }

    private fun openPhoneDisplaySettings() {
        try {
            startActivity(Intent(Settings.ACTION_DISPLAY_SETTINGS))
            AndroidActivityReporter.report(this, "android.operation.completed", "COMPLETED", "Opened Android display settings")
        } catch (_: Exception) {
            startActivity(Intent(Settings.ACTION_SETTINGS))
        }
    }

    private fun openPhoneInternetPanel() {
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startActivity(Intent(Settings.Panel.ACTION_INTERNET_CONNECTIVITY))
            } else {
                startActivity(Intent(Settings.ACTION_WIFI_SETTINGS))
            }
            AndroidActivityReporter.report(this, "android.operation.completed", "COMPLETED", "Opened Android internet settings")
        } catch (_: Exception) {
            startActivity(Intent(Settings.ACTION_WIFI_SETTINGS))
        }
    }

    private fun openPhoneBluetoothPanel() {
        // Android does not define Settings.Panel.ACTION_BLUETOOTH.
        // Use the standard Bluetooth settings screen, where the user controls the radio.
        try {
            startActivity(Intent(Settings.ACTION_BLUETOOTH_SETTINGS))
            AndroidActivityReporter.report(this, "android.operation.completed", "COMPLETED", "Opened Android Bluetooth settings")
        } catch (_: Exception) {
            startActivity(Intent(Settings.ACTION_SETTINGS))
        }
    }

    private fun showLaunchableApps() {
        val apps = AndroidAppControl.launchableApps(this)
        if (apps.isEmpty()) {
            AlertDialog.Builder(this)
                .setTitle("No launchable apps found")
                .setMessage("Android did not return any apps that CHERRY AI can safely launch.")
                .setPositiveButton("OK", null)
                .show()
            return
        }
        val labels = apps.map { it.label }.toTypedArray()
        AlertDialog.Builder(this)
            .setTitle("Choose an app to open")
            .setItems(labels) { _, index ->
                val selected = apps[index]
                AlertDialog.Builder(this)
                    .setTitle("Open ${selected.label}?")
                    .setMessage("CHERRY AI will launch this app (${selected.packageName}). It will not operate inside the app or submit anything.")
                    .setNegativeButton("Cancel", null)
                    .setPositiveButton("Open app") { _, _ ->
                        val launched = AndroidAppControl.launch(this, selected.packageName)
                        deviceStatus.text = if (launched) {
                            AndroidActivityReporter.report(this, "android.operation.completed", "COMPLETED", "Opened an installed Android app")
                            "Opened ${selected.label}. Any further actions remain under your control."
                        } else {
                            AndroidActivityReporter.report(this, "android.operation.failed", "FAILED", "Could not open the selected Android app")
                            "Could not launch ${selected.label}. The app may no longer be available."
                        }
                    }
                    .show()
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun refreshPairedDeviceStatus() {
        val credential = DeviceCredentialStore.load(this)
        deviceStatus.text = if (credential == null) {
            "Phone is not paired with CHERRY AI yet."
        } else {
            "Paired: ${credential.optString("label", "Android phone")}  •  Device ID: ${credential.optString("device_id")}"
        }
    }

    private fun backendBaseUrl(): String =
        DeviceBackendEndpoint.validate(deviceBackendUrl.text.toString())

    private fun requestDeviceApi(
        baseUrl: String,
        path: String,
        method: String,
        token: String? = null,
        accountToken: String? = null,
        body: JSONObject? = null,
        readTimeoutMs: Int = 15000
    ): Pair<Int, String> {
        val safeBaseUrl = DeviceBackendEndpoint.validate(baseUrl)
        val connection = (URL(safeBaseUrl + path).openConnection() as HttpURLConnection)
        try {
            connection.requestMethod = method
            connection.connectTimeout = 10000
            connection.readTimeout = readTimeoutMs
            if (token != null) connection.setRequestProperty("Authorization", "Bearer $token")
            if (!accountToken.isNullOrBlank()) connection.setRequestProperty("X-VOSI-Account-Token", accountToken)
            if (body != null) {
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                connection.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            }
            val code = connection.responseCode
            val stream = if (code in 200..299) connection.inputStream else connection.errorStream
            val text = stream?.bufferedReader()?.use { it.readText() } ?: "HTTP $code"
            return Pair(code, text)
        } finally {
            connection.disconnect()
        }
    }

    private fun pairPhoneDevice() {
        val code = devicePairingCode.text.toString().trim()
        if (code.length < 20) {
            deviceStatus.text = "Paste the one-time pairing code generated by CHERRY AI."
            return
        }
        val baseUrl = try {
            backendBaseUrl()
        } catch (error: Exception) {
            deviceStatus.text = error.message ?: "Invalid backend URL."
            return
        }
        pairDeviceButton.isEnabled = false
        deviceStatus.text = "Pairing this phone securely…"
        thread {
            try {
                // Advertise only Android capabilities whose APIs and permission gates are available.
                val capabilities = AndroidDeviceFoundation.capabilityArray(this)
                val payload = JSONObject()
                    .put("pairing_code", code)
                    .put("capabilities", capabilities)
                    .put("public_key_pem", DeviceCredentialStore.signingPublicKeyPem())
                val (responseCode, responseText) = requestDeviceApi(
                    baseUrl, "/agent/devices/pair", "POST", body = payload
                )
                val response = JSONObject(responseText)
                if (responseCode !in 200..299 || !response.optBoolean("success")) {
                    throw IllegalStateException(response.optString("detail", "Pairing failed. Generate a new code in CHERRY AI."))
                }
                val device = response.getJSONObject("device")
                val credential = JSONObject()
                    .put("backend_url", baseUrl)
                    .put("device_id", device.getString("device_id"))
                    .put("device_token", device.getString("device_token"))
                    .put("platform", device.getString("platform"))
                    .put("label", device.optString("label", "Android phone"))
                    .put("capabilities", device.optJSONArray("capabilities") ?: JSONArray())
                    .put("paired_at", device.optString("paired_at"))
                DeviceCredentialStore.save(this, credential.toString())
                AndroidActivityReporter.report(this, "android.device.connected", "COMPLETED", "Android phone connected")
                getSharedPreferences("vosi_companion_settings", MODE_PRIVATE)
                    .edit().putString("device_backend_url", baseUrl).apply()
                runOnUiThread {
                    devicePairingCode.text.clear()
                    val capabilityCount = device.optJSONArray("capabilities")?.length() ?: 0
                    deviceStatus.text =
                        "Phone paired securely. $capabilityCount capabilities detected; credential protected by Android Keystore."
                    refreshPairedDeviceStatus()
                    pairDeviceButton.isEnabled = true
                    heartbeatPhoneDevice()
                    devicePollHandler.removeCallbacks(devicePollRunnable)
                    devicePollHandler.postDelayed(devicePollRunnable, 20000L)
                }
            } catch (error: Exception) {
                runOnUiThread {
                    deviceStatus.text = "Could not pair phone: ${error.message ?: "backend unavailable"}"
                    pairDeviceButton.isEnabled = true
                }
            }
        }
    }

    private fun startVoiceConversation() {
        stopCompanionSpeech()
        if (voiceRecognitionPending || voiceTurnInProgress) {
            deviceStatus.text = "A CHERRY AI voice session is already in progress."
            return
        }
        if (DeviceCredentialStore.load(this) == null) {
            deviceStatus.text = "Pair this phone with CHERRY AI before starting a voice conversation."
            return
        }
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            voiceConversationButton.isEnabled = false
            try {
                requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), voicePermission)
            } catch (_: Exception) {
                voiceConversationButton.isEnabled = true
                deviceStatus.text = "Android could not request microphone permission. Check app permissions in Settings."
            }
            return
        }
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, Locale.getDefault())
            putExtra(RecognizerIntent.EXTRA_PROMPT, "Speak to CHERRY AI")
            putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
        }
        if (intent.resolveActivity(packageManager) == null) {
            deviceStatus.text = "No speech recognition service is installed or available on this phone."
            return
        }
        try {
            voiceRecognitionPending = true
            voiceConversationButton.isEnabled = false
            deviceStatus.text = "Listening…"
            startActivityForResult(intent, voiceRequest)
            AndroidActivityReporter.report(this, "android.voice.started", "STARTED", "Android voice interaction started")
        } catch (_: Exception) {
            voiceRecognitionPending = false
            voiceConversationButton.isEnabled = true
            deviceStatus.text = "Could not start Android speech recognition. Check microphone permission and try again."
        }
    }

    @Deprecated("Android system speech-recognition activity")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != voiceRequest) return
        voiceRecognitionPending = false
        if (!isFinishing) voiceConversationButton.isEnabled = true
        if (resultCode != RESULT_OK) {
            deviceStatus.text = "Voice input was cancelled or unavailable. Tap Talk to CHERRY AI to try again."
            AndroidActivityReporter.report(this, "android.speech.cancelled", "CANCELLED", "Android speech recognition cancelled")
            return
        }
        val transcript = data?.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)
            ?.firstOrNull()?.trim().orEmpty()
        if (transcript.isBlank()) {
            deviceStatus.text = "I did not catch that. Please try speaking again."
            return
        }
        deviceCommandInput.setText(transcript)
        AndroidActivityReporter.report(this, "android.speech.completed", "COMPLETED", "Android speech recognition finished")
        sendVoiceTurn(transcript)
    }

    private fun sendVoiceTurn(transcript: String) {
        val credential = DeviceCredentialStore.load(this)
        if (credential == null) {
            deviceStatus.text = "Your phone is no longer paired with CHERRY AI."
            return
        }
        if (voiceTurnInProgress) return
        val accountToken = AccountSessionStore.load()
        voiceTurnInProgress = true
        voiceConversationButton.isEnabled = false
        val sessionGeneration = voiceSessionGeneration
        deviceStatus.text = "CHERRY AI is thinking…"
        thread {
            try {
                val voicePreferences = getSharedPreferences("vosi_companion_settings", MODE_PRIVATE)
                val savedTranscript = voicePreferences.getString("pending_voice_transcript", null)
                val savedRequestId = voicePreferences.getString("pending_voice_request_id", null)
                val requestId = if (savedTranscript == transcript && !savedRequestId.isNullOrBlank()) {
                    savedRequestId
                } else {
                    UUID.randomUUID().toString().also { newId ->
                        val saved = voicePreferences.edit()
                            .putString("pending_voice_transcript", transcript)
                            .putString("pending_voice_request_id", newId)
                            .commit()
                        if (!saved) throw IllegalStateException("Could not safely save the voice retry ID.")
                    }
                }
                val payload = JSONObject()
                    .put("transcript", transcript)
                    .put("request_id", requestId)
                val (code, body) = requestDeviceApi(
                    credential.getString("backend_url"),
                    "/companion/voice",
                    "POST",
                    token = credential.getString("device_token"),
                    accountToken = accountToken,
                    body = payload,
                    readTimeoutMs = 45000
                )
                val response = JSONObject(body)
                if (code !in 200..299 || !response.optBoolean("success")) {
                    throw IllegalStateException(response.optString("detail",
                        response.optString("response", "CHERRY AI could not answer this voice turn.")))
                }
                val answer = response.optString("response", "I am here.")
                voicePreferences.edit()
                    .remove("pending_voice_transcript")
                    .remove("pending_voice_request_id")
                    .commit()
                runOnUiThread {
                    if (sessionGeneration != voiceSessionGeneration || isFinishing) return@runOnUiThread
                    voiceTurnInProgress = false
                    deviceStatus.text = "You: $transcript\nCHERRY AI: $answer"
                    voiceConversationButton.isEnabled = true
                    offerCompanionSpeech(answer)
                }
            } catch (_: Exception) {
                runOnUiThread {
                    if (sessionGeneration != voiceSessionGeneration || isFinishing) return@runOnUiThread
                    voiceTurnInProgress = false
                    deviceStatus.text = "Voice conversation failed. Check your connection and pairing, then try again."
                    voiceConversationButton.isEnabled = true
                }
            }
        }
    }

    private fun reviewOriginTaskApprovals() {
        val credential = DeviceCredentialStore.load(this)
        if (credential == null) {
            deviceStatus.text = "Pair this phone with CHERRY AI first."
            return
        }
        val baseUrl = credential.optString("backend_url")
        val token = credential.optString("device_token")
        reviewTaskApprovalsButton.isEnabled = false
        thread {
            try {
                val (code, body) = requestDeviceApi(baseUrl, "/agent/tasks/pending-approvals", "GET", token)
                if (code !in 200..299) throw IllegalStateException("Could not load pending approvals (HTTP $code).")
                val approvals = JSONObject(body).optJSONArray("approvals") ?: JSONArray()
                val pending = (0 until approvals.length()).mapNotNull { approvals.optJSONObject(it) }
                runOnUiThread {
                    reviewTaskApprovalsButton.isEnabled = true
                    if (pending.isEmpty()) {
                        deviceStatus.text = "There are no pending CHERRY AI approvals."
                        return@runOnUiThread
                    }
                    val labels = pending.map { item ->
                        val goal = item.optString("goal", "CHERRY AI task")
                        val title = item.optString("title", "Requested action")
                        val capability = item.optString("capability")
                        "$goal • $title • $capability"
                    }.toTypedArray()
                    AlertDialog.Builder(this)
                        .setTitle("Review pending approvals")
                        .setItems(labels) { _, index ->
                            val selected = pending[index]
                            val arguments = selected.optJSONObject("arguments")?.toString(2) ?: "{}"
                            val message =
                                "Task: " + selected.optString("goal", "CHERRY AI task") +
                                    "\nAction: " + selected.optString("title", "Requested action") +
                                    "\nCapability: " + selected.optString("capability") +
                                    "\nExact arguments:\n" + arguments +
                                    "\n\nApprove only if you requested this exact action."
                            AlertDialog.Builder(this)
                                .setTitle("Review exact action")
                                .setMessage(message)
                                .setPositiveButton("Approve action") { _, _ ->
                                    submitOriginTaskApproval(baseUrl, token, selected, true)
                                }
                                .setNegativeButton("Reject action") { _, _ ->
                                    submitOriginTaskApproval(baseUrl, token, selected, false)
                                }
                                .setNeutralButton("Close", null)
                                .show()
                        }
                        .setNegativeButton("Close", null)
                        .show()
                }
            } catch (error: Exception) {
                runOnUiThread {
                    reviewTaskApprovalsButton.isEnabled = true
                    deviceStatus.text = "Could not load approvals: " + (error.message ?: "connection error")
                }
            }
        }
    }

    private fun submitOriginTaskApproval(
        baseUrl: String,
        token: String,
        approval: JSONObject,
        approve: Boolean,
    ) {
        reviewTaskApprovalsButton.isEnabled = false
        thread {
            try {
                val taskId = approval.optString("task_id")
                val stepId = approval.optString("step_id")
                val action = if (approve) "approve-origin" else "reject-origin"
                val path = "/agent/tasks/" + Uri.encode(taskId) +
                    "/steps/" + Uri.encode(stepId) + "/" + action
                val requestBody = if (approve) {
                    JSONObject().put("confirmation_digest", approval.optString("confirmation_digest"))
                } else null
                val (code, body) = requestDeviceApi(baseUrl, path, "POST", token, body = requestBody)
                if (code !in 200..299) {
                    val detail = JSONObject(body).optString("detail", "HTTP $code")
                    throw IllegalStateException(detail)
                }
                val response = JSONObject(body)
                val task = response.optJSONObject("task")
                val actualState = task?.optString("state", if (approve) "ready" else "cancelled")
                    ?: if (approve) "ready" else "cancelled"
                val goal = approval.optString("goal", "CHERRY AI task")
                val title = approval.optString("title", "Requested action")
                if (!approve) {
                    getSharedPreferences("vosi_task_notifications", MODE_PRIVATE).edit()
                        .putString(taskId, actualState)
                        .remove("progress:$taskId")
                        .apply()
                } else {
                    refreshOriginTaskUpdates(baseUrl, token)
                }
                runOnUiThread {
                    reviewTaskApprovalsButton.isEnabled = true
                    deviceStatus.text = if (approve) {
                        "Approval granted for: $title"
                    } else {
                        "You rejected: $title • task $actualState"
                    }
                    if (!approve) {
                        notifyVosiTaskUpdate(
                            taskId,
                            goal,
                            "You rejected the requested action. The task was cancelled.",
                            actualState,
                        )
                    }
                }
            } catch (error: Exception) {
                runOnUiThread {
                    reviewTaskApprovalsButton.isEnabled = true
                    deviceStatus.text = "Approval action failed: " + (error.message ?: "connection error")
                }
            }
        }
    }

    private fun cancelOriginTask() {
        val credential = DeviceCredentialStore.load(this)
        if (credential == null) {
            deviceStatus.text = "Pair this phone with CHERRY AI first."
            return
        }
        val baseUrl = credential.getString("backend_url")
        val token = credential.getString("device_token")
        val deviceId = credential.getString("device_id")
        cancelDeviceTaskButton.isEnabled = false
        thread {
            try {
                val (code, body) = requestDeviceApi(baseUrl, "/agent/tasks/updates", "GET", token)
                if (code !in 200..299) throw IllegalStateException("Could not load your active CHERRY AI tasks (HTTP $code).")
                val updates = JSONObject(body).optJSONArray("updates") ?: JSONArray()
                val terminalStates = setOf("completed", "failed", "cancelled")
                val activeTasks = (0 until updates.length())
                    .mapNotNull { updates.optJSONObject(it) }
                    .filter {
                        it.optString("origin_device_id") == deviceId &&
                            it.optString("state") !in terminalStates &&
                            it.optString("task_id").isNotBlank()
                    }
                runOnUiThread {
                    cancelDeviceTaskButton.isEnabled = true
                    if (activeTasks.isEmpty()) {
                        deviceStatus.text = "There are no active CHERRY AI tasks to cancel."
                        return@runOnUiThread
                    }
                    val labels = activeTasks.map { task ->
                        val goal = task.optString("goal", "CHERRY AI task")
                        val state = task.optString("state")
                        val shortId = task.optString("task_id").take(8)
                        "$goal • $state • $shortId"
                    }.toTypedArray()
                    AlertDialog.Builder(this)
                        .setTitle("Choose a task to cancel")
                        .setItems(labels) { _, index ->
                            val selected = activeTasks[index]
                            val selectedGoal = selected.optString("goal", "CHERRY AI task")
                            AlertDialog.Builder(this)
                                .setTitle("Cancel this task?")
                                .setMessage(
                                    "$selectedGoal\n\nThis cancels pending steps and approvals. " +
                                        "An action already dispatched on a paired PC may continue until that action returns."
                                )
                                .setPositiveButton("Cancel task") { _, _ ->
                                    submitOriginTaskCancellation(
                                        baseUrl,
                                        token,
                                        selected.optString("task_id"),
                                        selectedGoal,
                                    )
                                }
                                .setNegativeButton("Keep running", null)
                                .show()
                        }
                        .setNegativeButton("Close", null)
                        .show()
                }
            } catch (error: Exception) {
                runOnUiThread {
                    cancelDeviceTaskButton.isEnabled = true
                    deviceStatus.text = "Could not load active tasks: " + (error.message ?: "connection error")
                }
            }
        }
    }

    private fun submitOriginTaskCancellation(baseUrl: String, token: String, taskId: String, goal: String) {
        cancelDeviceTaskButton.isEnabled = false
        thread {
            try {
                val path = "/agent/tasks/" + Uri.encode(taskId) + "/cancel/origin"
                val (code, body) = requestDeviceApi(baseUrl, path, "POST", token)
                if (code !in 200..299) {
                    val detail = JSONObject(body).optString("detail", "HTTP $code")
                    throw IllegalStateException(detail)
                }
                val response = JSONObject(body)
                val task = response.optJSONObject("task")
                val actualState = task?.optString("state", "cancelled") ?: "cancelled"
                val detail = when (actualState) {
                    "cancelled" -> "Pending steps and approvals were cancelled. An already-dispatched PC action may still finish."
                    "completed" -> "The task completed before cancellation could be applied."
                    "failed" -> "The task failed before cancellation could be applied."
                    else -> "Task state: $actualState."
                }
                getSharedPreferences("vosi_task_notifications", MODE_PRIVATE).edit()
                    .putString(taskId, actualState)
                    .remove("progress:$taskId")
                    .apply()
                runOnUiThread {
                    cancelDeviceTaskButton.isEnabled = true
                    deviceStatus.text = "CHERRY AI task $actualState: $goal"
                    notifyVosiTaskUpdate(taskId, goal, detail, actualState)
                }
            } catch (error: Exception) {
                runOnUiThread {
                    cancelDeviceTaskButton.isEnabled = true
                    deviceStatus.text = "Task cancellation failed: " + (error.message ?: "connection error")
                }
            }
        }
    }

    private fun sendDeviceTaskRequest() {
        val query = deviceCommandInput.text.toString().trim()
        if (query.isBlank()) {
            deviceStatus.text = "Type a command for your paired CHERRY AI devices first."
            return
        }
        val credential = DeviceCredentialStore.load(this)
        if (credential == null) {
            deviceStatus.text = "Pair this phone with CHERRY AI first."
            return
        }

        val steps = JSONArray()
        val normalized = query.lowercase()
        val goal: String
        val alarmMatch = Regex(
            """(?:set|create)\s+(?:an?\s+)?alarm\s+(?:for\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?""",
            RegexOption.IGNORE_CASE
        ).find(query)

        if (alarmMatch != null) {
            var hour = alarmMatch.groupValues[1].toIntOrNull() ?: -1
            val minute = alarmMatch.groupValues[2].ifBlank { "0" }.toIntOrNull() ?: -1
            val meridiem = alarmMatch.groupValues[3].lowercase()
            if (meridiem == "pm" && hour in 1..11) hour += 12
            if (meridiem == "am" && hour == 12) hour = 0
            if (hour !in 0..23 || minute !in 0..59) {
                deviceStatus.text = "Use a valid alarm time, for example 5 PM."
                return
            }
            val target = if (normalized.contains("phone") || normalized.contains("mobile")) "android" else "desktop"
            goal = "Set a CHERRY AI alarm for $query"
            steps.put(
                JSONObject()
                    .put("step_id", "set-device-alarm")
                    .put("capability", "device.alarm.create")
                    .put("target_platform", target)
                    .put("title", "Set an alarm on the paired $target device")
                    .put("arguments", JSONObject().put("hour", hour).put("minute", minute))
            )
        } else {
            val volumePercent = Regex(
                """(?:set|change)\s+(?:my\s+)?(?:phone|mobile)\s+volume\s+(?:to\s+)?(\d{1,3})\s*%?""",
                RegexOption.IGNORE_CASE
            ).find(query)
            val desktopVolume = Regex(
                """(?:set\s+(?:my\s+)?pc\s+volume\s+to\s+)?(?:volume\s+)?(up|down|mute|unmute)(?:\s+on\s+(?:my\s+)?pc)?""",
                RegexOption.IGNORE_CASE
            ).find(query)
            val timerMatch = Regex(
                """(?:set|start)\s+(?:a\s+)?timer\s+(?:for\s+)?(\d{1,5})\s*(seconds?|secs?|minutes?|mins?|hours?|hrs?)(?:\s+on\s+(?:my\s+)?pc)?""",
                RegexOption.IGNORE_CASE
            ).find(query)
            val searchMatch = Regex(
                """^(?:search|find)\s+(.+?)\s+on\s+flipkart\s*$""",
                RegexOption.IGNORE_CASE
            ).find(query)
            val openPageMatch = Regex(
                """^(?:open|go to|navigate to)\s+(https://\S+|[A-Za-z0-9.-]+\.[A-Za-z]{2,})(?:\s+(?:in|on)\s+chrome)?\s*$""",
                RegexOption.IGNORE_CASE
            ).find(query)
            val readPageMatch = Regex(
                """^read\s+(?:this|the current|current)\s+page(?:\s+in\s+chrome)?\s*$""",
                RegexOption.IGNORE_CASE
            ).find(query)
            val powerAction = Regex("""\b(shut\s*down|shutdown|restart|reboot)\b.*\b(?:pc|computer|windows|desktop)\b|\b(?:pc|computer|windows|desktop)\b.*\b(shut\s*down|shutdown|restart|reboot)\b""", RegexOption.IGNORE_CASE).find(query)
            val settingsAction = when {
                Regex("""\bbluetooth\b.*\b(?:settings|on|off|enable|disable|open)\b""", RegexOption.IGNORE_CASE).containsMatchIn(query) -> "device.bluetooth.settings.open"
                Regex("""\bwi[ -]?fi\b.*\b(?:settings|on|off|enable|disable|open)\b""", RegexOption.IGNORE_CASE).containsMatchIn(query) -> "device.wifi.settings.open"
                else -> null
            }

            when {
                powerAction != null -> {
                    val requested = powerAction.groupValues[1].ifBlank { powerAction.groupValues[2] }.lowercase().replace(" ", "")
                    val capability = if (requested in setOf("shutdown", "shut down")) "device.pc.shutdown" else "device.pc.restart"
                    goal = if (capability == "device.pc.shutdown") "Request Windows PC shutdown" else "Request Windows PC restart"
                    steps.put(JSONObject().put("step_id", "windows-power-action").put("capability", capability)
                        .put("target_platform", "desktop")
                        .put("title", if (capability == "device.pc.shutdown") "Shut down Windows after PC confirmation" else "Restart Windows after PC confirmation")
                        .put("arguments", JSONObject()))
                }
                settingsAction != null -> {
                    goal = if (settingsAction.contains("bluetooth")) "Open Windows Bluetooth settings" else "Open Windows Wi-Fi settings"
                    steps.put(JSONObject().put("step_id", "open-windows-radio-settings").put("capability", settingsAction)
                        .put("target_platform", "desktop").put("title", goal).put("arguments", JSONObject()))
                }
                volumePercent != null -> {
                    val percent = volumePercent.groupValues[1].toIntOrNull() ?: -1
                    if (percent !in 0..100) {
                        deviceStatus.text = "Phone volume must be between 0% and 100%."
                        return
                    }
                    goal = "Set phone volume to $percent percent"
                    steps.put(
                        JSONObject()
                            .put("step_id", "set-phone-volume")
                            .put("capability", "device.volume.set")
                            .put("target_platform", "android")
                            .put("title", "Set this phone's media volume")
                            .put("arguments", JSONObject().put("volume", percent))
                    )
                }
                desktopVolume != null -> {
                    val action = desktopVolume.groupValues[1].lowercase()
                    goal = "Adjust Windows PC volume: $action"
                    steps.put(
                        JSONObject()
                            .put("step_id", "adjust-pc-volume")
                            .put("capability", "device.volume.action")
                            .put("target_platform", "desktop")
                            .put("title", "Adjust Windows PC volume")
                            .put("arguments", JSONObject().put("action", action))
                    )
                }
                timerMatch != null -> {
                    val amount = timerMatch.groupValues[1].toLongOrNull() ?: -1L
                    val unit = timerMatch.groupValues[2].lowercase()
                    val multiplier = when {
                        unit.startsWith("hour") || unit.startsWith("hr") -> 3600L
                        unit.startsWith("min") -> 60L
                        else -> 1L
                    }
                    val seconds = amount * multiplier
                    if (amount <= 0 || seconds !in 1..86400) {
                        deviceStatus.text = "Choose a PC timer between 1 second and 24 hours."
                        return
                    }
                    goal = "Start a Windows timer for $query"
                    steps.put(
                        JSONObject()
                            .put("step_id", "start-pc-timer")
                            .put("capability", "device.timer.create")
                            .put("target_platform", "desktop")
                            .put("title", "Start a timer on the Windows PC")
                            .put("arguments", JSONObject().put("seconds", seconds))
                    )
                }
                openPageMatch != null -> {
                    val rawAddress = openPageMatch.groupValues[1].trim().trimEnd('.', ',', ')')
                    val address = if (rawAddress.startsWith("https://", true)) rawAddress else "https://$rawAddress"
                    val parsed = try { java.net.URI(address) } catch (_: Exception) { null }
                    if (address.length > 2048 || parsed?.scheme != "https" || parsed.host.isNullOrBlank() || parsed.userInfo != null) {
                        deviceStatus.text = "Use a valid HTTPS website address, such as https://google.com."
                        return
                    }
                    goal = "Open $address in Chrome"
                    steps.put(JSONObject().put("step_id", "open-browser-tab").put("capability", "browser.open_tab")
                        .put("target_platform", "browser").put("title", "Open the requested website in Chrome")
                        .put("arguments", JSONObject().put("url", address)))
                }
                readPageMatch != null -> {
                    goal = "Read the currently active Chrome page"
                    steps.put(JSONObject().put("step_id", "read-active-browser-page").put("capability", "browser.read_visible_page")
                        .put("target_platform", "browser").put("title", "Read visible text from the active, user-authorized Chrome page")
                        .put("arguments", JSONObject()))
                }
                searchMatch != null -> {
                    val productQuery = searchMatch.groupValues[1].trim().take(200)
                    if (productQuery.isBlank()) {
                        deviceStatus.text = "Tell CHERRY AI what product to search for."
                        return
                    }
                    goal = "Search Flipkart for $productQuery"
                    steps.put(
                        JSONObject()
                            .put("step_id", "search-flipkart-products")
                            .put("capability", "browser.search_products")
                            .put("target_platform", "browser")
                            .put("title", "Search Flipkart product listings")
                            .put("arguments", JSONObject().put("query", productQuery))
                    )
                }
                else -> {
                    deviceStatus.text = "Try: alarm for 5 PM on my PC/phone, set phone volume to 70%, mute PC, timer for 20 minutes, open https://google.com in Chrome, read this page, or search body spray on Flipkart."
                    return
                }
            }
        }

        sendDeviceCommandButton.isEnabled = false
        deviceStatus.text = "Sending your command to CHERRY AI…"
        thread {
            try {
                val baseUrl = credential.getString("backend_url")
                val token = credential.getString("device_token")
                val payload = JSONObject()
                    .put("goal", goal)
                    .put("steps", steps)
                    .put("idempotency_key", java.util.UUID.randomUUID().toString())
                val (code, body) = requestDeviceApi(
                    baseUrl,
                    "/agent/tasks/request",
                    "POST",
                    token = token,
                    body = payload
                )
                val response = JSONObject(body)
                if (code !in 200..299 || !response.optBoolean("success")) {
                    throw IllegalStateException(response.optString("detail", "CHERRY AI could not accept this command."))
                }
                val task = response.getJSONObject("task")
                runOnUiThread {
                    deviceCommandInput.text.clear()
                    deviceStatus.text = "Command queued for CHERRY AI • Task " + task.optString("task_id").take(8) + ". Waiting for the target device to execute and confirm it."
                    sendDeviceCommandButton.isEnabled = true
                }
            } catch (error: Exception) {
                runOnUiThread {
                    deviceStatus.text = "Could not send command: " + (error.message ?: "backend unavailable")
                    sendDeviceCommandButton.isEnabled = true
                }
            }
        }
    }

    private fun heartbeatPhoneDevice() {
        val credential = DeviceCredentialStore.load(this)
        if (credential == null) {
            deviceStatus.text = "Pair this phone with CHERRY AI first."
            return
        }
        heartbeatDeviceButton.isEnabled = false
        thread {
            try {
                val baseUrl = credential.getString("backend_url")
                val deviceId = credential.getString("device_id")
                val token = credential.getString("device_token")

                // Reconcile permission-sensitive capability claims on each explicit heartbeat.
                val capabilityPayload = JSONObject()
                    .put("capabilities", AndroidDeviceFoundation.capabilityArray(this))
                val (capabilityCode, capabilityBody) = requestDeviceApi(
                    baseUrl,
                    "/agent/devices/${Uri.encode(deviceId)}/capabilities",
                    "PUT",
                    token = token,
                    body = capabilityPayload
                )
                if (capabilityCode !in 200..299) {
                    val detail = JSONObject(capabilityBody).optString("detail", "Capability refresh failed (HTTP $capabilityCode).")
                    throw IllegalStateException(detail)
                }

                val (code, body) = requestDeviceApi(
                    baseUrl,
                    "/agent/devices/${Uri.encode(deviceId)}/heartbeat",
                    "POST",
                    token = token
                )
                val response = JSONObject(body)
                if (code in 200..299 && response.optBoolean("success")) {
                    pollPhoneAgentTasks(baseUrl, token)
                    refreshOriginTaskUpdates(baseUrl, token)
                }
                runOnUiThread {
                    if (code in 200..299 && response.optBoolean("success")) {
                        val report = AndroidDeviceFoundation.diagnostics(this)
                        val capabilityCount = (report["capabilities"] as? List<*>)?.size ?: 0
                        val sdk = report["sdk_int"] ?: Build.VERSION.SDK_INT
                        deviceStatus.text =
                            "CHERRY AI connected • Android API $sdk • $capabilityCount capabilities detected • phone task executor active."
                    } else {
                        deviceStatus.text = response.optString("detail", "CHERRY AI connection failed (HTTP $code).")
                    }
                    heartbeatDeviceButton.isEnabled = true
                }
            } catch (error: Exception) {
                runOnUiThread {
                    deviceStatus.text = "CHERRY AI is unreachable: ${error.message ?: "check backend URL and USB forwarding"}"
                    heartbeatDeviceButton.isEnabled = true
                }
            }
        }
    }

    private fun pollPhoneAgentTasks(baseUrl: String, token: String) {
        val (queueCode, queueBody) = requestDeviceApi(baseUrl, "/agent/tasks/available", "GET", token)
        if (queueCode !in 200..299) return
        val tasks = JSONObject(queueBody).optJSONArray("tasks") ?: JSONArray()
        for (index in 0 until minOf(tasks.length(), 3)) {
            val task = tasks.optJSONObject(index) ?: continue
            val capability = task.optString("capability")
            if (capability !in setOf("device.alarm.create", "device.volume.set")) continue
            val taskId = task.optString("task_id")
            val (claimCode, claimBody) = requestDeviceApi(
                baseUrl,
                "/agent/tasks/${Uri.encode(taskId)}/claim",
                "POST",
                token
            )
            if (claimCode !in 200..299) continue
            val step = JSONObject(claimBody).optJSONObject("step") ?: continue
            val stepId = step.optString("step_id")
            try {
                val args = step.optJSONObject("arguments") ?: JSONObject()
                val confirmation: String
                when (step.optString("capability")) {
                    "device.volume.set" -> {
                        val percent = args.optInt("volume", -1)
                        if (percent !in 0..100) throw IllegalArgumentException("Phone volume must be between 0 and 100.")
                        val audio = getSystemService(Context.AUDIO_SERVICE) as AudioManager
                        val maxVolume = audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
                        val target = (maxVolume * percent / 100.0).toInt()
                        audio.setStreamVolume(AudioManager.STREAM_MUSIC, target, 0)
                        val actual = audio.getStreamVolume(AudioManager.STREAM_MUSIC)
                        if (actual != target) throw IllegalStateException("Android did not apply the requested volume.")
                        confirmation = "Phone media volume set to $percent%."
                    }
                    "device.alarm.create" -> {
                        val hour = args.optInt("hour", -1)
                        val minute = args.optInt("minute", 0)
                        if (hour !in 0..23 || minute !in 0..59) throw IllegalArgumentException("Use a valid 24-hour alarm time.")
                        val alarmTime = Calendar.getInstance().apply {
                            set(Calendar.HOUR_OF_DAY, hour)
                            set(Calendar.MINUTE, minute)
                            set(Calendar.SECOND, 0)
                            set(Calendar.MILLISECOND, 0)
                            if (timeInMillis <= System.currentTimeMillis()) add(Calendar.DAY_OF_YEAR, 1)
                        }
                        val alarmIntent = Intent(this, VosiAlarmReceiver::class.java)
                            .putExtra("title", "CHERRY AI alarm")
                        val pending = PendingIntent.getBroadcast(
                            this,
                            taskId.hashCode(),
                            alarmIntent,
                            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
                        )
                        val manager = getSystemService(Context.ALARM_SERVICE) as AlarmManager
                        manager.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, alarmTime.timeInMillis, pending)
                        confirmation = "Phone alarm scheduled for ${String.format("%02d:%02d", hour, minute)}."
                    }
                    else -> throw IllegalArgumentException("Unsupported Android task capability.")
                }
                val issuedAt = System.currentTimeMillis() / 1000L
                val storedCredential = DeviceCredentialStore.load(this)
                    ?: throw IllegalStateException("Android device credential is unavailable.")
                val receipt = JSONObject()
                    .put("version", 1)
                    .put("receipt_id", java.util.UUID.randomUUID().toString())
                    .put("account_id", step.optJSONObject("receipt_context")?.optString("account_id", "") ?: "")
                    .put("device_id", storedCredential.optString("device_id"))
                    .put("task_id", taskId).put("step_id", stepId)
                    .put("claim_attempt", step.optInt("attempt_count", 0))
                    .put("capability", step.optString("capability"))
                    .put("args_sha256", DeviceCredentialStore.argumentsSha256(args))
                    .put("success", true).put("verified", true)
                    .put("issued_at", issuedAt).put("expires_at", issuedAt + 120L)
                    .put("evidence", JSONObject().put("confirmation", confirmation))
                receipt.put("signature", DeviceCredentialStore.signReceipt(receipt))
                val result = JSONObject().put("success", true).put("verified", true)
                    .put("claim_attempt", step.optInt("attempt_count", 0))
                    .put("receipt", receipt)
                val (resultCode, _) = requestDeviceApi(
                    baseUrl,
                    "/agent/tasks/${Uri.encode(taskId)}/steps/${Uri.encode(stepId)}/result",
                    "POST",
                    token = token,
                    body = result
                )
                if (resultCode !in 200..299) throw IllegalStateException("CHERRY AI could not save the Android execution receipt (HTTP $resultCode).")
            } catch (error: Exception) {
                val failed = JSONObject()
                    .put("success", false)
                    .put("verified", false)
                    .put("claim_attempt", step.optInt("attempt_count", 0))
                    .put("receipt", JSONObject())
                    .put("error", (error.message ?: "Android task failed").take(1500))
                requestDeviceApi(
                    baseUrl,
                    "/agent/tasks/${Uri.encode(taskId)}/steps/${Uri.encode(stepId)}/result",
                    "POST",
                    token = token,
                    body = failed
                )
            }
        }
    }

    private fun browserRecommendationSpeech(task: JSONObject): String? {
        val steps = task.optJSONArray("steps") ?: return null
        val products = mutableListOf<JSONObject>()
        for (index in 0 until steps.length()) {
            val step = steps.optJSONObject(index) ?: continue
            if (step.optString("capability") != "browser.search_products") continue
            val receipt = step.optJSONObject("receipt") ?: continue
            val items = receipt.optJSONArray("products") ?: continue
            for (productIndex in 0 until items.length()) {
                items.optJSONObject(productIndex)?.let { products.add(it) }
            }
        }
        if (products.isEmpty()) return null

        fun rating(product: JSONObject): Double =
            product.optString("rating").toDoubleOrNull() ?: 0.0
        fun reviews(product: JSONObject): Long =
            product.optString("reviews").filter { it.isDigit() }.toLongOrNull() ?: 0L
        fun price(product: JSONObject): Long =
            Regex("[0-9,]+").find(product.optString("price"))?.value
                ?.replace(",", "")?.toLongOrNull() ?: Long.MAX_VALUE

        val ranked = products.distinctBy { it.optString("url").ifBlank { it.optString("name") } }
            .sortedWith(
                compareByDescending<JSONObject> { rating(it) }
                    .thenByDescending { reviews(it) }
                    .thenBy { price(it) }
            )
            .take(3)
        val lines = ranked.mapIndexed { index, product ->
            val name = product.optString("name", "Product").replace(Regex("\\s+"), " ").take(90)
            val shownPrice = product.optString("price").ifBlank { "price not shown" }
            val shownRating = product.optString("rating").takeIf { it.isNotBlank() }
            val ratingText = shownRating?.let { ", rated $it out of 5" } ?: ""
            "${index + 1}. $name, $shownPrice$ratingText"
        }
        return "CHERRY AI found ${products.size} visible products on Flipkart. " +
            "These options are ranked using the ratings, review counts, and prices visible on the page. " +
            lines.joinToString(". ", postfix = ".")
    }

    private fun speakCompanionSpeech(text: String, utteranceId: String) {
        if (!activityResumed || !textToSpeechReady || text.isBlank()) return
        stopCompanionSpeech()
        val audioManager = getSystemService(Context.AUDIO_SERVICE) as AudioManager
        val request = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
            .setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ASSISTANT)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build()
            )
            .setOnAudioFocusChangeListener(speechAudioFocusListener)
            .setWillPauseWhenDucked(false)
            .build()
        if (audioManager.requestAudioFocus(request) != AudioManager.AUDIOFOCUS_REQUEST_GRANTED) {
            return
        }
        speechAudioFocusRequest = request
        activeSpeechUtteranceId = utteranceId
        val result = textToSpeech?.speak(text, TextToSpeech.QUEUE_FLUSH, null, utteranceId)
            ?: TextToSpeech.ERROR
        if (result == TextToSpeech.ERROR) {
            activeSpeechUtteranceId = null
            releaseSpeechAudioFocus()
        }
    }

    private fun finishCompanionSpeech(utteranceId: String?) {
        if (utteranceId.isNullOrBlank() || activeSpeechUtteranceId != utteranceId) return
        activeSpeechUtteranceId = null
        releaseSpeechAudioFocus()
    }

    private fun releaseSpeechAudioFocus() {
        val request = speechAudioFocusRequest ?: return
        val audioManager = getSystemService(Context.AUDIO_SERVICE) as AudioManager
        audioManager.abandonAudioFocusRequest(request)
        speechAudioFocusRequest = null
    }

    private fun stopCompanionSpeech() {
        activeSpeechUtteranceId = null
        textToSpeech?.stop()
        releaseSpeechAudioFocus()
    }

    private fun offerCompanionSpeech(message: String) {
        val text = message.trim()
        stopCompanionSpeech()
        if (text.isEmpty()) {
            pendingSpeechText = null
            speakResponseButton.isEnabled = false
            dismissSpeechButton.isEnabled = false
            return
        }
        val mode = getSharedPreferences("vosi_companion_settings", MODE_PRIVATE)
            .getString("speech_mode", "ask") ?: "ask"
        if (mode == "text") {
            pendingSpeechText = null
            speakResponseButton.isEnabled = false
            dismissSpeechButton.isEnabled = false
            return
        }
        pendingSpeechText = text
        speakResponseButton.text = "Speak"
        speakResponseButton.isEnabled = true
        dismissSpeechButton.isEnabled = mode != "manual"
        deviceStatus.append(if (mode == "manual") "\nPress Speak to hear this response." else "\nWould you like me to speak this response?")
    }

    private fun speakBrowserRecommendation(message: String) {
        if (!activityResumed) return
        offerCompanionSpeech(message)
    }

    private fun refreshOriginTaskUpdates(baseUrl: String, token: String) {
        val (code, body) = requestDeviceApi(baseUrl, "/agent/tasks/updates", "GET", token)
        if (code !in 200..299) return
        val updates = JSONObject(body).optJSONArray("updates") ?: JSONArray()
        val preferences = getSharedPreferences("vosi_task_notifications", MODE_PRIVATE)
        val terminalStates = setOf("completed", "failed", "cancelled")
        for (index in 0 until updates.length()) {
            val task = updates.optJSONObject(index) ?: continue
            val state = task.optString("state")
            val taskId = task.optString("task_id")
            if (taskId.isBlank()) continue

            if (state in terminalStates) {
                if (preferences.getString(taskId, null) == state) continue
                val goal = task.optString("goal", "CHERRY AI task")
                val stepArray = task.optJSONArray("steps") ?: JSONArray()
                var detail = if (state == "completed") "Task completed successfully." else "Task $state."
                for (stepIndex in 0 until stepArray.length()) {
                    val step = stepArray.optJSONObject(stepIndex) ?: continue
                    val receipt = step.optJSONObject("receipt")
                    if (receipt != null && receipt.has("confirmation")) detail = receipt.optString("confirmation")
                    if (step.optString("error").isNotBlank()) detail = step.optString("error")
                }
                notifyVosiTaskUpdate(taskId, goal, detail, state)
                val spokenRecommendation = if (state == "completed") browserRecommendationSpeech(task) else null
                if (!spokenRecommendation.isNullOrBlank()) {
                    runOnUiThread { speakBrowserRecommendation(spokenRecommendation) }
                }
                preferences.edit()
                    .putString(taskId, state)
                    .remove("progress:$taskId")
                    .apply()
                continue
            }

            val progress = task.optJSONObject("progress")
            val completed = progress?.optInt("completed", 0) ?: 0
            val total = progress?.optInt("total", 0) ?: 0
            val percent = progress?.optInt("percent", 0) ?: 0
            val currentStep = task.optJSONObject("current_step")
            val waitingForApproval = task.optBoolean("waiting_for_approval", false)
            if (total <= 0 || (currentStep == null && !waitingForApproval)) continue

            val currentStepState = currentStep?.optString("state").orEmpty()
            val signature = "$state|$completed|$total|$percent|$currentStepState|$waitingForApproval"
            val progressKey = "progress:$taskId"
            if (preferences.getString(progressKey, null) == signature) continue

            val stepNumber = (completed + 1).coerceAtMost(total)
            val detail = when {
                waitingForApproval -> "Step $stepNumber of $total • approval needed on your paired device."
                currentStep != null -> "Step $stepNumber of $total • ${currentStepState.ifBlank { "in progress" }}."
                else -> "$completed of $total steps completed ($percent%)."
            }
            notifyVosiTaskUpdate(
                taskId,
                "Task progress",
                detail,
                if (waitingForApproval) "awaiting_approval" else "progress",
            )
            preferences.edit().putString(progressKey, signature).apply()
        }
    }

    private fun notifyVosiTaskUpdate(taskId: String, title: String, detail: String, state: String) {
        val channelId = "vosi_task_updates"
        val manager = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            manager.createNotificationChannel(
                NotificationChannel(channelId, "CHERRY AI task updates", NotificationManager.IMPORTANCE_DEFAULT)
            )
        }
        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(this, channelId)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(this)
        }
        val notification = builder
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle(
                when (state) {
                    "completed" -> "CHERRY AI task completed"
                    "failed" -> "CHERRY AI task failed"
                    "cancelled" -> "CHERRY AI task cancelled"
                    "awaiting_approval" -> "CHERRY AI needs your approval"
                    "progress" -> "CHERRY AI task progress"
                    else -> "CHERRY AI task $state"
                }
            )
            .setContentText("$title • $detail")
            .setStyle(Notification.BigTextStyle().bigText("$title\n$detail"))
            .setAutoCancel(true)
            .build()
        try {
            manager.notify(taskId.hashCode(), notification)
        } catch (_: SecurityException) {
            runOnUiThread { deviceStatus.text = "CHERRY AI task $state: $title — $detail" }
        }
    }

    override fun onDestroy() {
        voiceSessionGeneration += 1
        voiceRecognitionPending = false
        voiceTurnInProgress = false
        stopCompanionSpeech()
        textToSpeech?.shutdown()
        textToSpeech = null
        textToSpeechReady = false
        super.onDestroy()
    }

    private fun disconnectPhoneDevice() {
        val credential = DeviceCredentialStore.load(this)
        if (credential == null) {
            deviceStatus.text = "This phone is not paired."
            return
        }
        disconnectDeviceButton.isEnabled = false
        thread {
            try {
                AndroidActivityReporter.report(this, "android.device.disconnected", "COMPLETED", "Android phone disconnected", async = false)
                val (code, body) = requestDeviceApi(
                    credential.getString("backend_url"),
                    "/agent/devices/me",
                    "DELETE",
                    token = credential.getString("device_token")
                )
                val response = JSONObject(body)
                if (code !in 200..299 || !response.optBoolean("revoked")) {
                    throw IllegalStateException(response.optString("detail", "Server did not revoke this device."))
                }
                DeviceCredentialStore.clear(this)
                runOnUiThread {
                    deviceStatus.text = "Phone disconnected and its CHERRY AI credential revoked."
                    refreshPairedDeviceStatus()
                    disconnectDeviceButton.isEnabled = true
                }
            } catch (error: Exception) {
                runOnUiThread {
                    deviceStatus.text = "Could not revoke phone: ${error.message ?: "backend unavailable"}"
                    disconnectDeviceButton.isEnabled = true
                }
            }
        }
    }

    private fun showLatestScreenObservation() {
        if (!CherryScreenUnderstandingService.isEnabled(this)) {
            AlertDialog.Builder(this).setTitle("Screen understanding is disabled")
                .setMessage("Enable CHERRY AI screen understanding in Android Accessibility settings first. You control when this service is active.")
                .setPositiveButton("Open settings") { _, _ -> startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)) }
                .setNegativeButton("Cancel", null).show()
            return
        }
        val snapshot = CherryScreenUnderstandingService.latestObservation(this)
        if (snapshot == null) {
            AlertDialog.Builder(this).setTitle("No screen observation yet")
                .setMessage("Open another app after enabling access. Password screens and editable fields are excluded.")
                .setPositiveButton("OK", null).show()
            return
        }
        val elements = snapshot.optJSONArray("elements") ?: JSONArray()
        val clickableLabels = linkedSetOf<String>()
        for (i in 0 until elements.length()) {
            val item = elements.optJSONObject(i) ?: continue
            val label = item.optString("label").trim()
            if (item.optBoolean("clickable") && item.optBoolean("enabled") && label.isNotBlank()) clickableLabels.add(label)
        }
        val preview = buildString {
            append("App: ").append(snapshot.optString("package_name", "unknown")).append("\n")
            append("Observed labels: ").append(elements.length()).append("\n")
            append("Eligible clickable labels: ").append(clickableLabels.size).append("\n\n")
            append("Clicks are local only. Choose a visible label, then confirm before CHERRY AI clicks it.")
        }
        val labels = clickableLabels.toTypedArray()
        val builder = AlertDialog.Builder(this).setTitle("Screen labels & touch actions")
            .setMessage(preview).setPositiveButton("Close", null)
        if (labels.isNotEmpty()) {
            builder.setNeutralButton("Choose clickable label") { _, _ ->
                AlertDialog.Builder(this).setTitle("Select visible UI element")
                    .setItems(labels) { _, which ->
                        val chosen = labels[which]
                        AlertDialog.Builder(this).setTitle("Confirm touch action")
                            .setMessage("Click the visible element labeled “$chosen” in ${snapshot.optString("package_name", "the active app")}? This performs one local click only.")
                            .setNegativeButton("Cancel", null)
                            .setPositiveButton("Click") { _, _ ->
                                val succeeded = CherryScreenUnderstandingService.clickLabel(this, chosen, snapshot.optString("package_name"))
                                deviceStatus.text = if (succeeded) "Local click action performed on: $chosen"
                                else "Click not performed. The label may be ambiguous, no longer visible, disabled, or blocked by a sensitive screen."
                            }.show()
                    }.setNegativeButton("Cancel", null).show()
            }
        }
        builder.show()
    }

    private fun matchWidth(): LinearLayout.LayoutParams =
        LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)

    private fun showNotificationRetentionOptions() {
        val options = arrayOf("Keep up to 5 recent previews", "Keep up to 10 recent previews", "Keep up to 30 recent previews")
        val values = intArrayOf(5, 10, 30)
        val selected = values.indexOf(WhatsAppNotificationListener.retentionLimit(this)).coerceAtLeast(0)
        AlertDialog.Builder(this)
            .setTitle("Notification preview retention")
            .setSingleChoiceItems(options, selected) { dialog, which ->
                WhatsAppNotificationListener.setRetentionLimit(this, values[which])
                refreshWhatsAppMessages()
                status.text = "Notification preview retention set to ${values[which]}. Stored locally on this phone."
                dialog.dismiss()
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun openNotificationAccessSettings() {
        try {
            startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
        } catch (_: Exception) {
            status.text = "Open Android Settings > Notifications > Device & app notifications, then enable CHERRY AI Companion."
        }
    }

    private fun refreshWhatsAppMessages() {
        if (!::messagesContainer.isInitialized) return
        messagesContainer.removeAllViews()
        val enabled = WhatsAppNotificationListener.isNotificationAccessEnabled(this)
        messagesContainer.addView(TextView(this).apply {
            text = if (enabled) "Notification access: ENABLED" else "Notification access: NOT ENABLED"
            textSize = 14f
            setPadding(0, 8, 0, 8)
        })

        val messages = WhatsAppNotificationListener.recentMessages(this)
        if (messages.isEmpty()) {
            messagesContainer.addView(TextView(this).apply {
                text = "No WhatsApp notification previews yet. Enable access, then receive a new WhatsApp message with notification previews turned on."
                textSize = 13f
                setPadding(0, 4, 0, 12)
            })
            return
        }

        messages.take(20).forEach { item ->
            val key = item.optString("key")
            val sender = item.optString("sender", "WhatsApp")
            val message = item.optString("message")
            messagesContainer.addView(TextView(this).apply {
                text = "$sender\n$message"
                textSize = 14f
                setPadding(0, 10, 0, 4)
            })
            messagesContainer.addView(Button(this).apply {
                text = "Reply to $sender"
                setOnClickListener { promptNotificationReply(key, sender) }
            }, matchWidth())
        }
    }

    private fun syncWhatsAppWithDesktop() {
        val token = companionToken.text.toString().trim()
        if (token.isBlank()) {
            status.text = "Enter your private desktop pairing token first."
            return
        }
        if (!WhatsAppNotificationListener.isNotificationAccessEnabled(this)) {
            status.text = "Enable WhatsApp notification access before syncing."
            return
        }

        getSharedPreferences("vosi_companion_settings", MODE_PRIVATE)
            .edit()
            .putString("pairing_token", token)
            .apply()

        syncButton.isEnabled = false
        status.text = "Connecting to desktop CHERRY AI..."

        thread {
            var connection: HttpURLConnection? = null
            try {
                val recent = WhatsAppNotificationListener.recentMessages(this).take(30)
                val messageArray = JSONArray().apply {
                    recent.forEach { put(it) }
                }
                val payload = JSONObject().put("messages", messageArray)

                connection = (URL(
                    "http://127.0.0.1:8001/companion/whatsapp/sync"
                ).openConnection() as HttpURLConnection).apply {
                    requestMethod = "POST"
                    connectTimeout = 10000
                    readTimeout = 15000
                    doOutput = true
                    setRequestProperty("Content-Type", "application/json; charset=utf-8")
                    setRequestProperty("Authorization", "Bearer $token")
                }

                connection.outputStream.use { output ->
                    output.write(payload.toString().toByteArray(Charsets.UTF_8))
                }

                val responseCode = connection.responseCode
                val responseText = if (responseCode in 200..299) {
                    connection.inputStream.bufferedReader().use { it.readText() }
                } else {
                    connection.errorStream?.bufferedReader()?.use { it.readText() }
                        ?: "HTTP $responseCode"
                }

                runOnUiThread {
                    if (responseCode in 200..299) {
                        val result = JSONObject(responseText)
                        status.text =
                            "Sync successful! ${result.optInt("received")} WhatsApp previews sent to desktop CHERRY AI."
                    } else if (responseCode == 401) {
                        status.text = "Sync rejected. Check the desktop pairing token."
                    } else {
                        status.text = "Sync failed (HTTP $responseCode). Check that the CHERRY AI backend is running."
                    }
                    syncButton.isEnabled = true
                }
            } catch (error: Exception) {
                runOnUiThread {
                    status.text =
                        "Could not connect to desktop CHERRY AI. Check USB connection and ADB forwarding. ${error.message ?: ""}"
                    syncButton.isEnabled = true
                }
            } finally {
                connection?.disconnect()
            }
        }
    }

    private fun promptNotificationReply(key: String, sender: String) {
        val input = EditText(this).apply {
            hint = "Write your WhatsApp reply"
            minLines = 2
        }
        AlertDialog.Builder(this)
            .setTitle("Reply to $sender")
            .setView(input)
            .setNegativeButton("Cancel", null)
            .setPositiveButton("Send reply") { _, _ ->
                val reply = input.text.toString().trim()
                if (reply.isBlank()) {
                    status.text = "Type a reply first."
                } else {
                    val sent = WhatsAppNotificationListener.replyToNotification(key, reply)
                    status.text = if (sent) {
                        "Reply action sent to WhatsApp."
                    } else {
                        "This notification no longer has an active quick-reply action. Open the WhatsApp chat to reply instead."
                    }
                }
            }
            .show()
    }

    private fun openWhatsAppChat() {
        val number = phoneNumber.text.toString().filter { it.isDigit() }
        if (number.isBlank()) {
            status.text = "Enter a phone number including its country code first."
            return
        }
        val message = whatsappMessage.text.toString()
        val url = "https://wa.me/$number?text=${Uri.encode(message)}"
        try {
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
            status.text = "WhatsApp chat opened. Review the recipient and tap Send in WhatsApp."
        } catch (error: Exception) {
            status.text = "Could not open WhatsApp: ${error.message ?: "unknown error"}"
        }
    }

    private fun findContact() {
        if (checkSelfPermission(Manifest.permission.READ_CONTACTS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.READ_CONTACTS), contactsPermission)
            return
        }

        val query = contactName.text.toString().trim()
        if (query.isEmpty()) {
            status.text = "Enter a contact name first."
            return
        }

        val projection = arrayOf(
            ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME,
            ContactsContract.CommonDataKinds.Phone.NUMBER
        )
        val selection = "${ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME} LIKE ?"
        val args = arrayOf("%$query%")

        try {
            contentResolver.query(
                ContactsContract.CommonDataKinds.Phone.CONTENT_URI,
                projection,
                selection,
                args,
                ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME + " ASC"
            )?.use { cursor ->
                if (!cursor.moveToFirst()) {
                    status.text = "No matching contact found. Check the name and try again."
                    return
                }
                val name = cursor.getString(0) ?: query
                val number = cursor.getString(1) ?: ""
                phoneNumber.setText(number)
                status.text = "Found $name. Check the number before calling or opening WhatsApp."
            }
        } catch (_: SecurityException) {
            status.text = "Contacts permission was not granted."
        }
    }

    private fun confirmAndCall() {
        val number = phoneNumber.text.toString().trim()
        if (number.isEmpty()) {
            status.text = "Find a contact or enter a phone number first."
            return
        }
        AlertDialog.Builder(this)
            .setTitle("Confirm phone call")
            .setMessage("CHERRY AI is about to call $number. Continue?")
            .setNegativeButton("Cancel", null)
            .setPositiveButton("Call") { _, _ -> placeCall(number) }
            .show()
    }

    private fun placeCall(number: String) {
        if (checkSelfPermission(Manifest.permission.CALL_PHONE) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.CALL_PHONE), callPermission)
            return
        }
        try {
            startActivity(Intent(Intent.ACTION_CALL, Uri.parse("tel:${Uri.encode(number)}")))
        } catch (error: Exception) {
            status.text = "Unable to start the call: ${error.message ?: "unknown error"}"
        }
    }

    @Deprecated("Uses Android's permission callback for broad device compatibility")
    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        val granted = grantResults.isNotEmpty() && grantResults[0] == PackageManager.PERMISSION_GRANTED
        when (requestCode) {
            contactsPermission -> status.text =
                if (granted) "Contacts permission granted. Tap Find contact again."
                else "Contacts permission denied. You can still enter a number manually."
            callPermission -> status.text =
                if (granted) "Call permission granted. Tap Call this number again to confirm."
                else "Call permission denied. Calling is disabled until you grant it."
            voicePermission -> {
                voiceConversationButton.isEnabled = true
                if (granted) {
                    startVoiceConversation()
                } else {
                    deviceStatus.text = "Microphone permission was not granted. You can enable it in Android Settings whenever you want to use voice."
                }
            }
            102 -> deviceStatus.text =
                if (granted) "CHERRY AI task and alarm notifications enabled."
                else "Notifications are disabled. CHERRY AI can still execute tasks, but Android may hide completion alerts."
        }
    }
}
