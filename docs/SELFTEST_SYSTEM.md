# CHERRY AI SelfTest System

## Purpose

This repository-level quality system validates CHERRY AI across its backend, browser frontend, desktop executor, Android companion and integration contracts. It is deliberately separate from production task execution: test runs must not use production accounts, production credentials or real user data.

## Automated checks

The `.github/workflows/cherry-ai-selftest.yml` workflow runs on pull requests to `main` and `integration/open-source-agent-upgrades`, pushes to the dedicated `feature/cherry-ai-selftest` validation branch, and manual workflow dispatch. The full repository validation workflow also runs on pushes to that branch so each repair commit receives fresh platform checks.

| Area | Automated coverage | What it proves |
|---|---|---|
| Backend/API | Root, backend and desktop Python pytest suites | Unit and integration contracts, API behavior, account isolation, task lifecycle, model routing, connectors and voice transcript pipeline |
| Python source | compileall | Python modules compile |
| Frontend | npm ci + npm run build | TypeScript typecheck and production Vite build |
| Android | Gradle unit tests + debug APK | Android source compiles and local JVM tests pass |
| Android UI | Connected instrumentation tests on API 34 Google APIs emulator | Instrumented Android UI tests execute in an emulator |
| Windows desktop | Windows pytest suite + Tauri cargo check | Desktop Python behavior and Rust/Tauri compile check on Windows |
| Repository hygiene | JSON parsing, inline JS syntax and git diff check | Selected manifests and inline scripts are syntactically valid |

## Test classifications

Every future SelfTest result must use one of these statuses:

- **PASS**: the exact test executed and all assertions passed.
- **FAIL**: the test executed and one or more assertions failed.
- **BLOCKED**: a required service, device, permission, credential or environment was unavailable.
- **NOT RUN**: no execution evidence exists.
- **MANUAL REQUIRED**: the test needs a physical device, human observation or hardware unavailable in CI.

Never translate BLOCKED, NOT RUN or MANUAL REQUIRED into PASS.

## Failure diagnosis

SelfTest evidence uses stable, validated failure codes such as `MISSING_EXECUTABLE`, `TIMEOUT`, `NONZERO_EXIT` and `PROCESS_START_ERROR`. Voice hardware checks add explicit dependency, device/permission, low-input and human-confirmation categories. These codes help operators locate the relevant logs or environment issue; they never trigger automatic repair or arbitrary command execution.

## Voice and multimodal testing boundary

CI currently verifies the backend voice transcript contract and related account-scoped behavior. It does not prove microphone capture, acoustic speech recognition quality, speaker output, latency, interruption handling or audio quality on a physical machine. Those require a dedicated local hardware test harness and explicit microphone/speaker permission.

## Physical device testing boundary

Android emulator tests do not prove pairing and behavior on the owner's actual phone, OEM background restrictions, Bluetooth/audio routing, cellular calling, camera/microphone hardware or Windows-to-phone LAN connectivity. Keep these as explicit manual/device-lab tests until a controlled device runner is configured.

## Safety requirements

- Use synthetic test accounts and disposable test data.
- Do not store provider keys, OAuth tokens, phone numbers or recordings in test artifacts.
- Do not run destructive computer actions against the developer's daily-use desktop.
- Do not allow the test dashboard to accept arbitrary shell commands.
- Keep test execution allowlisted and isolated.
- Do not automatically merge code repaired by an AI agent.
- Preserve the CHERRY AI name, existing UI, branding and Android application ID.

## Next implementation stages

1. **Implemented:** machine-readable capability inventory at `screen ai/public/capability-inventory.json`, validated against every named SelfTest profile. Hardware/provider checks remain explicitly `MANUAL REQUIRED`.
2. **Implemented:** local CLI runner with named, allowlisted test profiles and optional JSON result reports.
3. **Implemented:** SelfTest dashboard and CI status display; the dashboard does not execute arbitrary commands or claim local tests ran.
4. **Implemented:** opt-in microphone/speaker smoke utility. Microphone capture requires an explicit flag, is limited to 1–5 seconds, stays in memory and stores only an RMS metric. Speaker test plays a quiet synthetic tone and remains `MANUAL REQUIRED` until a person confirms audibility.
5. **Implemented:** schema-v2 structured local evidence with validation and atomic writes, including voice hardware reports that omit recordings, device names, credentials and raw logs.
6. **Implemented:** stable, schema-validated failure categories for missing executables, timeouts, non-zero exits, process-start errors and voice hardware conditions. Categories guide diagnosis only; the SelfTest runner never executes repair commands.


7. **Implemented:** deterministic end-to-end agent acceptance profile against the real durable AgentRuntime. It verifies task persistence, platform/capability grants, explicit approval for high-risk actions, dependency ordering, independent outcome verification, executor receipts, restart recovery and audit-chain integrity. External executors are inert test fixtures; real provider, browser, email, desktop and Android behavior remains manual/provider validation.


8. **Implemented:** local cross-component integration profile joins authenticated FastAPI task requests, durable task storage, paired-device platform/capability authorization, browser worker claims, synthetic execution receipts, independent verification, origin-device updates, trust summaries and cross-account denial. The integration suite is fixture-only; live browser, desktop, Android network and OEM behavior remain separately required.


9. **Implemented:** dedicated `android-device` profile invokes the non-invasive ADB probe and records sanitized evidence. It proves exactly one authorized ADB target is visible; app installation, pairing, LAN and OEM behavior remain manual.


10. **Implemented:** the dashboard's local evidence viewer validates imported schema-v2 reports and renders sanitized step results without uploading files or treating imported JSON as authenticated CI evidence.


11. **Implemented:** dashboard command regression tests verify every displayed profile exists, each report destination is unique, and each copy button matches its displayed command. This prevents stale or misleading test instructions.


## Android companion contract profile

The `android-companion` profile runs source-contract regression tests for Android manifest permissions and exported service bindings, optional capability gates, password/editable-field screen privacy, bounded accessibility collection, exact unique enabled-target click safeguards, Android Keystore credential encryption/clearing, HTTPS/private-LAN backend URL policy, bounded WorkManager task/retry behavior, and voice-session single-flight, speech-service availability, microphone-permission recovery, cancellation/empty-transcript recovery, bounded network timeouts, stale network-callback suppression, Activity lifecycle cleanup, TTS interruption, transient audio-focus loss handling and audio-focus release on completion/error.

These checks are static integration contracts, not runtime proof. The Android Gradle unit/build and emulator instrumentation jobs remain separate, and physical phone permission prompts, pairing, HyperOS background behavior, LAN reconnect and real screen interaction remain manual/device-lab acceptance items.


## Voice interruption and recovery contracts

The `voice` profile includes browser-side source regression checks for explicit speech cancellation, stale utterance callback invalidation, microphone-button barge-in, recognition startup cancelling playback, hands-free restart only after the active utterance completes, and accurate speaking/listening status. It also checks Windows browser microphone permission denial, microphone-device disconnect handling, stale recognition callback suppression, single pending retry, an eight-attempt cap for exponential reconnects, a manual resume path that resets the retry budget, wake-listening recovery after TTS playback errors, and cleanup/retry after recognition startup errors. Backend paired-device transcript tests remain part of the same profile.

These checks validate control-flow contracts, not actual acoustic performance. Microphone quality, speech recognition accuracy, echo, barge-in latency, speakers, Bluetooth/output routing and noisy-room behavior remain physical-device checks.

The hosted emulator job attempts to grant the ephemeral runner access to /dev/kvm before starting the emulator. If KVM is not exposed by the runner, the job falls back to software emulation and uses an extended boot deadline; a boot timeout is an environment failure, not a passing instrumentation result.


## Voice backend failure recovery

The voice endpoint returns a generic HTTP 503 response when the companion brain raises unexpectedly or returns an invalid result. Provider/database exception text is not returned to the caller, and an unsuccessful provider result is not persisted as a successful conversation turn. The focused `voice` SelfTest profile includes regression coverage for these behaviors alongside account scoping and browser interruption controls. Android voice turns now carry a persisted UUID request ID across retries. The backend atomically reserves each device/account-scoped request, rejects reuse with a different transcript, returns the cached response for completed duplicates, and reports an in-progress duplicate with HTTP 409/Retry-After rather than generating a second answer. Account conversation history and the cached response are committed together. The same request identity is passed into AgentRuntime task creation, so a retry cannot queue the same planned action twice even if the HTTP response is lost after task creation. Legacy desktop clients may omit the optional request ID and retain the existing endpoint behavior. The `voice` profile tests replay, in-progress collision, transcript mismatch, UUID validation and cross-account isolation.

The automated checks do not establish provider uptime or real-world speech recognition quality; those remain staging and physical-device checks.


### Shared-mode voice replay integrity

Replay-safe voice requests in single-tenant shared mode store the completed response and its conversation-history turn in the same SQLite transaction. A retry returns the cached response without writing another turn. Shared-mode context retrieval combines these durable turns with older legacy interaction history in timestamp order. This closes the split-write window where a completed response could be replayed while its history write was duplicated or missing. Covered by the voice replay regression test; CI must pass before this change is considered verified.
