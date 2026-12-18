# CHERRY AI physical-device and telephony acceptance checklist

This checklist is deliberately separate from hosted CI. Mark a check complete only after a person performs it on the intended hardware or a dedicated test account. Do not use production customer data, real customer phone numbers, or secrets in screenshots/logs.

## Windows desktop
- [ ] Run the automated desktop safety profile before physical checks: `py -3.12 scripts/selftest.py --profile desktop-safety`.
- [ ] Install the exact tested CHERRY AI build on a disposable Windows profile.
- [ ] Verify sign-in, account isolation, screen observation permission and explicit approval prompts.
- [ ] Run one harmless allowlisted action (for example, open Calculator), verify the foreground app and resulting state, then inspect the execution receipt.
- [ ] Deny an approval and verify no action occurs.
- [ ] Disconnect/reconnect the backend and verify the task reports a safe blocked/recovery state rather than claiming success.

## Android companion and pairing

- [ ] Run the source-contract regression profile: `py -3.12 scripts/selftest.py --profile android-companion`. This checks manifest declarations and critical privacy/security guards; it does not replace a physical phone test.

- [ ] Run the non-invasive connection preflight: `py -3.12 scripts/selftest.py --profile android-device`; continue only when exactly one authorized target is detected.
- [ ] Record the Android build identifier and run the Android unit/build profile: `py -3.12 scripts/selftest.py --profile android`.
- [ ] Install the current debug/release candidate on the supported physical phone.
- [ ] Pair with the six-digit code; verify the web UI shows the correct device identity.
- [ ] Repeat with QR and owner approval; verify expired/replayed codes are rejected.
- [ ] Revoke the device and verify its old credentials no longer authorize requests.
- [ ] Test lock-screen, app backgrounding, battery optimization and Wi-Fi reconnect; record OS/HyperOS version and observed behavior.
- [ ] Verify permission prompts are understandable and denied permissions do not silently enable a capability.

## Voice hardware
- [ ] Run the opt-in microphone test only after granting OS permission: `py -3.12 scripts/voice_hardware_selftest.py --allow-microphone --seconds 2`.
- [ ] Confirm the evidence contains only the RMS metric and no audio recording or device name.
- [ ] Run the quiet synthetic speaker test at a safe volume: `py -3.12 scripts/voice_hardware_selftest.py --allow-speaker --seconds 2`.
- [ ] Confirm audibility in person; retain status as MANUAL REQUIRED until a human confirms it.
- [ ] Run the voice contract profile: `py -3.12 scripts/selftest.py --profile voice`.
- [ ] While CHERRY AI is speaking, tap the microphone and verify playback stops immediately and listening begins (barge-in).
- [ ] Cancel speech, turn voice replies off, reset settings and verify stale speech callbacks do not restart hands-free listening.
- [ ] Verify hands-free resumes only after normal speech completion and stops after microphone permission denial.
- [ ] Test transcription, naturalness, interruption and latency with non-sensitive phrases; do not upload private conversations as evidence.

## Telephony receptionist
- [ ] Use a dedicated test number and a consenting participant only.
- [ ] Verify the consent prompt is played and no AI conversation starts when consent is denied.
- [ ] Verify consent acceptance starts the intended voice flow and a hang-up terminates it cleanly.
- [ ] Verify provider failure, timeout and unavailable-agent behavior fail safely.
- [ ] Verify the call summary contains only permitted caller information and the follow-up notification reaches the intended owner.
- [ ] Verify emergency/escalation routing and ensure the test never calls emergency services.
- [ ] Confirm call recording/transcript retention follows the configured consent and privacy policy.

## Network and providers
- [ ] Verify Windows-to-phone LAN connectivity using the configured private LAN address, not localhost.
- [ ] Verify reconnect after Wi-Fi loss and that stale sessions/credentials are rejected.
- [ ] Test each configured AI provider with a non-sensitive prompt; verify fallback, quota handling and no secret leakage.
- [ ] Verify outbound email/notifications only against a dedicated test inbox.

## Evidence requirements
For each completed section record: UTC time, CHERRY AI commit/build identifier, OS/device model and version, test profile, result (PASS/FAIL/BLOCKED/MANUAL REQUIRED), and a short sanitized observation. Never include API keys, OAuth tokens, phone numbers, personal recordings, account identifiers or production user data. A build or unit-test result never substitutes for a physical check.


## Android permission and recovery acceptance

- [ ] Deny Contacts permission and verify contact capability is not advertised and no contact data is read.
- [ ] Deny Call Phone permission (or use a device without telephony) and verify call capability is not advertised.
- [ ] Keep notification-listener access disabled and verify notification-derived capabilities remain unavailable.
- [ ] Keep CHERRY AI Accessibility disabled and verify screen observation and semantic-click capabilities are not advertised.
- [ ] Enable Accessibility explicitly; verify password-containing screens clear the last observation and editable/password/PIN/OTP/secret fields are never included.
- [ ] Verify the service cannot perform gestures or capture key events; test exact-label clicks only against a disposable app and confirm ambiguous, stale, disabled or changed-foreground targets are rejected.
- [ ] Pair the phone and verify credential storage is app-private and Android Keystore-backed; disconnect/revoke and verify local credential/signing material is cleared.
- [ ] Verify HTTPS is accepted for hosted backends and plain HTTP is rejected for public hosts; only loopback/private LAN HTTP is accepted for local development.
- [ ] Verify background heartbeat handles revoked credentials by asking the owner to reconnect, retries transient network failures, and does not process more than the configured small task batch.
- [ ] Repeat after force-stop, reboot, battery optimization and Wi-Fi changes; record the OS/OEM outcome without assuming WorkManager can override Android force-stop or OEM restrictions.
