# VOSI Android Companion

Starter native Android project for the VOSI desktop companion.

## Target device
- Redmi A7 Pro
- Xiaomi HyperOS 3.0.2.0.WBVINXM
- Android 16

## Current starter milestone
- Native Kotlin Android app structure.
- Runtime permission request for contacts.
- Local contact lookup by display name.
- Phone call action only after an explicit in-app confirmation.
- No cloud upload of contacts or phone numbers.

## Open and build
1. Install Android Studio.
2. Open the `android` folder in Android Studio.
3. Allow Gradle sync to finish.
4. Connect the Redmi phone with USB debugging enabled, or use Android Studio's wireless debugging.
5. Run the `app` configuration on the phone.

The project uses Android Gradle Plugin 8.9.2, Kotlin 2.1.20, Java 17, compile SDK 36 and minimum SDK 26. Android Studio may ask to install Android SDK Platform 36.

## Pair the phone with VOSI

The app now supports one-time device pairing and stores its device credential encrypted with an AES key held by Android Keystore.

1. Configure `VOSI_AGENT_TOKEN` in the backend environment and start the backend.
2. Open `http://127.0.0.1:8001/docs`, authorize with the VOSI agent token, and call `POST /agent/devices/pairing` using platform `android` and a label such as `My Android phone`.
3. Copy the returned single-use pairing code (expires after five minutes).
4. Connect the phone over USB and forward the backend port from your computer:
   ```powershell
   adb reverse tcp:8001 tcp:8001
   ```
5. Open VOSI Companion, leave the backend URL as `http://127.0.0.1:8001`, paste the code, and tap **Pair this phone with VOSI**.
6. Use **Check VOSI connection** to send an authenticated heartbeat. **Disconnect this phone** revokes the device credential on the backend and clears the encrypted local credential.

For a different trusted network or a remote backend, enter its HTTPS base URL instead. Do not expose the development backend to the public internet.

## HyperOS setup (after installing)
- Allow Contacts and Phone permissions only when prompted.
- While VOSI Companion is open, it checks the paired-device heartbeat and task queue every 20 seconds. Android background/force-stopped execution is not guaranteed.
- Do not enable Accessibility until the feature and its exact purpose are presented in the app.
- Keep the phone and desktop on a trusted local network for local development pairing.

## Security boundaries
VOSI Companion must not request or collect banking credentials, payment PINs, lock-screen credentials, passwords or OTPs. It must not attempt to bypass Android or HyperOS security controls. Pairing must use authentication and encrypted transport before remote commands are enabled.


## Personal WhatsApp notification integration (first milestone)

This milestone connects the Android companion to the user's existing WhatsApp installation without the WhatsApp Business API or AI credits.

### What it supports
- Reads notification previews posted by the official WhatsApp Android package (`com.whatsapp`).
- Keeps up to 30 recent previews in private app-local preferences on the phone.
- Shows recent previews in VOSI Companion.
- Offers a reply button when the active WhatsApp notification exposes an Android `RemoteInput` reply action.
- Opens a new WhatsApp chat using a `wa.me` link; the user reviews the recipient and taps Send inside WhatsApp.
- Provides a button to clear locally saved notification previews.

### Enable on the Redmi phone
1. Build and install the updated `android` project.
2. Open VOSI Companion.
3. Tap **Enable WhatsApp notification access**.
4. Android Settings opens. Find **VOSI WhatsApp notification access** / **VOSI Companion** and enable it.
5. Return to VOSI Companion and tap **Refresh recent WhatsApp messages**.
6. Send a test message to the phone from another WhatsApp account. Ensure WhatsApp notification previews are enabled.
7. Tap **Reply** on a message to test notification quick reply, if WhatsApp exposes that action.

HyperOS menu wording can vary. If notification access is not shown, look under Settings > Notifications > Device & app notifications / Notification access.

### Important limitations and privacy
- This is notification access, not full WhatsApp account or chat-database access. Messages hidden by notification privacy settings, muted chats, or notifications that WhatsApp does not post cannot be read this way.
- Quick reply works only while the matching notification is still active and exposes a reply action.
- Starting a new chat opens WhatsApp with a prefilled message; the user must review and tap Send.
- Notification previews are stored locally on the phone (up to 30). Use the in-app clear button to erase them.
- No WhatsApp message content is uploaded to VOSI's backend in this milestone.
- Phone-originated task requests are authenticated and restricted to explicitly supported low-risk capabilities, plus Windows shutdown/restart requests that require confirmation on the paired PC. WhatsApp message sends and phone calls are not silently dispatched by the task queue.
- The listener does not use Accessibility Service and does not request payment, PIN, password, or OTP access.

## Phone task execution and completion alerts

After pairing, the Companion can execute these phone-local tasks while the app is open:

- Set media volume to a percentage, e.g. `set phone volume to 70%`.
- Schedule an alarm, e.g. `set an alarm for 6:30 AM on my phone`.

The Android alarm uses AlarmManager's inexact idle-compatible scheduling. Android may delay it under power-saving conditions. The alarm receiver posts an alarm notification; enable VOSI notifications in Android settings for the visible alert and sound.

The phone can also send commands to paired devices:
- `set an alarm for 5 PM on my PC`
- `mute PC`, `volume up`, `volume down`, `unmute PC`
- `start a timer for 20 minutes on my PC`
- `search body spray under 1000 on Flipkart`

Task completion updates are fetched from the backend using the phone's own device credential. Completed/failed tasks create Android notifications when notification permission is granted. The task update endpoint returns only tasks originally requested by that paired phone.

When a Flipkart search completes, the Companion can optionally speak a short top-three product summary. Enable **Speak browser recommendations** in the Companion screen. Speech is off by default and runs only while the Companion is open; it uses Android's built-in text-to-speech engine. Ranking is a transparent heuristic based on visible ratings, review counts, and then price—not an AI quality guarantee. The completion notification remains available even when speech is disabled.

If the Windows PC was paired before these desktop capabilities were added, disconnect and pair the PC again. The Android phone can keep its existing pairing because its task-request capability is unchanged. Foreground polling remains active while the Companion is open. WorkManager now provides best-effort background polling for low-risk Android phone tasks; see BACKGROUND_EXECUTION.md for supported actions and platform limits.


## Windows settings and power requests from the phone

The phone can request `open Bluetooth settings on PC` or `open Wi-Fi settings on PC`. VOSI opens the matching Windows Settings page; the user operates the switch there. VOSI does not silently toggle radios. Commands `shut down my PC` and `restart my PC` create approval-gated tasks. The paired Windows app shows a confirmation dialog; only accepting on the PC releases the action, while declining cancels it. The phone cannot approve its own power request. Keep the Windows VOSI app open. Re-pair the Windows PC if it was paired before these capabilities were added; the phone does not need to be re-paired.


## Chrome browser commands from the phone

The paired phone can now send these browser tasks to Chrome:
- `open https://google.com in Chrome` — opens a new HTTPS tab.
- `read this page` — reads rendered text from the active Chrome tab and returns a completion notification with the page title.

For page reading on a website other than the built-in Flipkart integration, open that website in Chrome, click the VOSI Browser Companion icon, and choose **Enable current website**. Chrome asks permission for that one HTTPS origin. The extension does not request blanket website access at install time. If Chrome was paired before this feature was added, disconnect and pair Chrome again to register `browser.read_visible_page`. Page content is treated as untrusted text; VOSI does not follow instructions embedded in web pages. This milestone does not click arbitrary controls, sign in, submit forms, or purchase items.


## VOSI native mobile app (0.2.0)

The launcher now opens a native Jetpack Compose experience with five destinations:
- **Home** — VOSI companion welcome, voice entry point, and shortcuts.
- **Chat** — entry into the existing voice/companion workspace.
- **Tasks** — activity and approval overview, with live task timeline integration planned next.
- **Devices** — phone, Windows and browser connection overview plus a shortcut to existing pairing controls.
- **Profile** — VOSI identity registration, six-digit email verification, sign-in and sign-out against the shared `/identity` API.

The account session token is encrypted with an AES-GCM key held by Android Keystore. The account API uses the backend URL configured under Profile > Advanced server settings. For a phone connected to a development PC over USB, run `adb reverse tcp:8001 tcp:8001` and keep the development URL as `http://127.0.0.1:8001`. For normal use, configure the deployed HTTPS API URL. Registration remains unavailable until the backend identity challenge secret and SMTP settings are configured.

The older native companion activity remains in the app and is opened from the new Chat and Devices destinations. Existing device pairing, voice, task polling, phone tools and WhatsApp notification features are retained; the Compose screens are the new app shell, not a replacement for those capabilities.

### Current scope and limitations
- The Tasks screen is currently an app overview; live task history and approvals still need their dedicated API/UI integration.
- Chat currently opens the existing voice companion workspace; a fully native chat transcript/composer is a follow-up.
- The Devices screen opens the existing pairing controls; richer device inventory and account linking UI is a follow-up.
- The backend profile endpoint accepts only encrypted profile envelopes. The existing local profile key is device-local, so profile sync is intentionally not enabled until cross-device key recovery is designed.
- This branch has not been tested on a physical Android phone. CI APK build status should be checked on the pull request.


## Shared AI chat (0.3.0 integration)

The native Compose **Chat** tab now uses the authenticated companion API with this phone's existing encrypted device credential:
- Loads the latest shared conversation from `GET /companion/chat/history?limit=50`.
- Sends messages to `POST /companion/chat` and appends VOSI's reply in the chat view.
- Keeps the existing voice companion workspace available from the Home/Devices entry points.
- Uses the backend URL and device token created during phone pairing; no token copy/paste is required in Chat.
- Passes the currently active workflow state into the companion brain so a chat turn can retain the active task context.

Pair the phone with VOSI and keep the backend running before using Chat. The Android build and companion API tests are checked in GitHub Actions. The current SQLite interaction and memory stores are still single-backend-instance stores; do not expose this shared chat backend to unrelated accounts until conversation and memory records are scoped to linked VOSI account IDs.


## Phase 8.1 — Android Device Foundation

The Android companion now starts its device bridge from a permission-aware capability inventory rather than advertising a fixed capability list:

- Contact lookup is advertised only after Android Contacts permission is granted.
- Phone-call capability is advertised only when telephony hardware and call permission are both available.
- WhatsApp quick-reply capability is advertised only when notification-listener access is enabled.
- Alarm, media-volume, and cross-device task-request capabilities are advertised only when the corresponding Android APIs are available.
- The inventory reports Android API level and permission/API availability booleans; it does not collect IMEI, phone number, contacts, or other personal identifiers.
- A connection heartbeat refreshes the backend's registered capabilities using the paired device bearer token, then performs the authenticated heartbeat. Revoked permissions therefore remove the corresponding capability claim from task routing.
- Device credentials remain encrypted using Android Keystore AES-GCM; backend storage keeps a token hash and pairing codes remain single-use and short-lived.

### Backend URL transport policy

- Hosted/non-local backends must use HTTPS.
- Cleartext HTTP is allowed only for loopback (for example, `http://127.0.0.1:8001` for USB `adb reverse`) or RFC1918 private IPv4 LAN addresses (10/8, 172.16/12, 192.168/16).
- Public hosts over HTTP, URL-embedded credentials, and URL fragments are rejected by the Android client.
- The backend endpoint is validated both when configuring the URL and whenever the authenticated device bridge sends a request.

Phase 8.1 is a software foundation; physical-device validation on Android/HyperOS and the paired Windows PC is still required before declaring acceptance.


## Phase 8.2 — Android Screen Understanding

Adds a read-only Android AccessibilityService that the phone owner must explicitly enable in Android Accessibility settings. The service observes active-window and content-change events and keeps only the latest bounded label snapshot in CHERRY AI's private app storage.

- Collects up to 100 visible labels with bounded depth and label length; includes class, enabled/clickable state and on-screen bounds for contextual UI understanding.
- Excludes editable controls and fails closed by clearing the latest snapshot if a password field is detected anywhere in the active window. Sensitive-looking resource IDs (password, PIN, OTP, secret) are also excluded.
- Does not capture screenshots, record keystrokes, perform gestures, or send the screen snapshot to the backend.
- User-facing controls open Android's Accessibility settings and provide a local-only preview of the current observation. The service can be disabled at any time by the phone owner in system settings.
- Service interruption or teardown clears the stored latest observation. The latest snapshot is bounded and overwritten as the screen changes.

This subpart establishes screen-context acquisition only. Remote screen streaming, UI manipulation, and action execution are deliberately left to later Phase 8 parts, with additional approval gates.


## Phase 8.3 — Android Touch & UI Interaction

The opt-in screen-understanding accessibility service now supports a narrowly scoped local click bridge:

- CHERRY AI presents only labels already observed as enabled and clickable in the current bounded local snapshot.
- The phone owner selects a label and confirms a separate click dialog before one click is attempted.
- The service rechecks the active window at action time, blocks password-containing windows, excludes editable and sensitive-ID nodes, and requires an exact unique label match. Ambiguous, stale, disabled, or unavailable targets fail closed.
- Actions are initiated from the companion app locally; this milestone does not add remote screen control, text entry, arbitrary coordinate taps, gesture dispatch, form submission, or approval bypasses.
- Android Accessibility access remains owner-enabled in system settings and can be turned off there.

Physical-device acceptance on Android/HyperOS is still required to confirm target app accessibility trees expose reliable clickable labels.


## Phase 8.4 — Android App Control

Adds a local-only app launcher in the companion:
- Android's launcher-intent query surfaces apps that declare a standard launcher activity; the list is bounded and sorted by app display name.
- CHERRY AI shows the selected app name and package identifier in a separate confirmation dialog before launching it.
- Launch is re-resolved at action time using the package manager. If the package is no longer installed or has no launch intent, the action fails safely.
- The capability only opens an app. It does not click inside apps, read app data, enter text, or perform transactions; those are distinct later steps and remain owner-confirmed.
- This UI does not require broad package inventory permission and does not send the installed-app list to the backend.

This subpart is a user-driven local app-launch foundation. Physical Android/HyperOS validation remains required.


## Phase 8.5 — Notifications & Communication

The WhatsApp notification integration now lets the owner select a local preview retention cap (5, 10, or 30 items). Changing the cap immediately trims saved previews; the listener applies it to new notifications. The clear-all control remains.

- Notification listener remains scoped to official WhatsApp package notifications; it does not expand to reading all phone notifications.
- Preview content remains in private local app preferences and is not sent to the backend by this feature.
- Quick replies only occur on explicit user action and only when the active notification exposes Android RemoteInput.
- New WhatsApp messages require user review inside WhatsApp; CHERRY AI does not silently send.
- Notification access can be disabled by the owner in Android settings.


## Phase 8.6 — Phone Settings & System Control

The Android companion adds a user-operated phone settings dashboard:
- Reads battery percentage, charging state, current power source, and Android API level for a local status dialog.
- Media volume up/down and mute/unmute controls execute only on direct in-app button taps and request Android's standard volume UI.
- Brightness control opens Android Display settings; CHERRY AI does not silently alter display brightness or request WRITE_SETTINGS.
- Internet/Wi-Fi and Bluetooth actions open Android system panels/settings. The user remains responsible for changing radio state.
- No privileged setting changes, permission bypasses, or background toggles are added. HyperOS may use different panel layouts and must be device-tested.

## Phase 8.7 — Cross-Device Task Execution

The Android companion now exposes a Cross-device task dashboard backed by the authenticated agent task updates endpoint. It lists recent task state and bounded progress, then opens a detail view with per-step state, owner-approval waiting state, execution receipt confirmations, and failure summaries.

- Task updates are fetched over the paired backend connection with the device bearer credential; credentials are never displayed.
- The dashboard is read-only: it does not approve, dispatch, or cancel tasks from the detail screen. Existing explicit approval and cancellation controls remain the owner action points.
- Display is bounded to 50 task entries, 10 steps per task, and truncated summaries. Raw task arguments and payloads are omitted.
- A refresh action requests the latest server task state. Physical Android/HyperOS acceptance testing remains required.

## Phase 8.8 — Security, Reliability & Final Validation

The cross-device task dashboard now validates the paired backend origin before attaching the phone's bearer credential:

- HTTPS is accepted for hosted/remote backend origins.
- HTTP is restricted to localhost, `.localhost`, `.local` hostnames, and literal private, loopback, or link-local IP addresses for the trusted LAN/USB development workflow.
- URL user-info (embedded username/password), query strings, fragments, and non-origin path components are rejected.
- Task-update response bodies are capped at 512 KiB to limit memory use on unexpected or oversized server responses.
- Android JVM unit tests cover HTTPS, loopback and private-LAN HTTP, public-host cleartext rejection, credential-in-URL rejection, unsupported schemes, and malformed/origin URLs.
- Full repository CI now runs `testDebugUnitTest` before assembling the Android debug APK, in addition to the Python and web/Tauri checks.

This subpart's automated checks do not substitute for physical phone acceptance. Confirm on the Redmi/HyperOS handset that its configured backend URL is HTTPS remotely or local/private HTTP for LAN/USB, that paired task history loads, and that notification/accessibility/settings flows behave as expected. Phase 8 PRs remain draft/unmerged until all Phase 8 subparts are complete and the overall final review is accepted.
