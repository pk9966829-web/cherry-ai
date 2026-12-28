# Running CHERRY AI SelfTest locally

Run these commands from the repository root after installing the project's normal development dependencies.

```powershell
py -3.12 scripts/selftest.py --profile backend --report artifacts/selftest/backend.json
py -3.12 scripts/selftest.py --profile desktop --report artifacts/selftest/desktop.json
py -3.12 scripts/selftest.py --profile desktop-safety --report artifacts/selftest/desktop-safety.json
py -3.12 scripts/selftest.py --profile voice --report artifacts/selftest/voice.json
py -3.12 scripts/selftest.py --profile calls --report artifacts/selftest/calls.json
py -3.12 scripts/selftest.py --profile frontend --report artifacts/selftest/frontend.json
py -3.12 scripts/selftest.py --profile android --report artifacts/selftest/android.json
py -3.12 scripts/selftest.py --profile android-companion --report artifacts/selftest/android-companion.json
py -3.12 scripts/selftest.py --profile full --report artifacts/selftest/full.json
```

For a connected Android emulator/device, run `--profile android-instrumentation`.

The runner only exposes named, hard-coded profiles. It does not accept shell commands, scripts, file paths to execute or arbitrary test arguments. Optional `--report` output is restricted to JSON files under the ignored `artifacts/selftest/` directory; paths that escape it (including symlinks) are rejected. A missing tool or timed-out environment is **BLOCKED**, not PASS.

Before running the complete suite, you can validate the SelfTest runner and its report-path safeguards with `py -3.12 -m pytest tests/test_selftest_runner.py -q` from the repository root.

## What is not automatically proven

- Physical microphone capture and speech-to-text quality.
- Acoustic barge-in latency, real-world echo cancellation and output-device switching.
- Speaker playback, voice naturalness and acoustic latency.
- Real Android OEM background behavior and permissions.
- Actual QR pairing with a physical phone and a reachable backend.
- Windows-to-Android LAN connectivity.
- External provider availability, billing, quotas and real credentials.
- Full user-perceived correctness of every possible AI response.

These require dedicated hardware/provider tests and should be recorded as **MANUAL REQUIRED** or **BLOCKED** until executed. Never infer their success from unit tests or a successful build.

## CI

The GitHub Actions workflow `.github/workflows/cherry-ai-selftest.yml` runs the main automated suites on pull requests. Direct pushes do not create a duplicate SelfTest run. Active validation jobs are allowed to finish; GitHub retains only the newest pending run in each workflow concurrency group. Review each job independently; a green build is not a substitute for physical-device verification.

## Focused test profiles

Use one profile to isolate a subsystem:

| Profile | Coverage |
|---|---|
| `backend` | Root application and backend API test suites |
| `agents` | Planner, runtime, specialist workers, delegation and skills |
| `browser` | Browser agent, approvals, authentication and cloud browser |
| `memory` | Personal memory APIs, consent and lifecycle |
| `connectors` | Gmail, Calendar, Drive, OAuth, MCP and connector dispatch |
| `models` | Provider routing, fallback and planner model selection |
| `voice` | Voice API and account-scoped transcript pipeline contracts |
| `calls` | Telephony receptionist consent flow, call summaries and follow-up API contracts (no real calls) |
| `pairing` | QR pairing, device authentication and capability registration |
| `security` | Account isolation, approvals, secrets, audit, privacy and receipt security |
| `desktop` | Complete desktop execution and screen/UI verification suite |
| `desktop-safety` | Focused desktop action allowlists, file access, screen privacy and execution verification regression suite |
| `frontend` | Frontend typecheck and production build |
| `android` | Android unit tests and debug APK |
| `android-companion` | Android manifest, permission gates, screen privacy, credential storage, URL policy and background recovery source-contract regression checks |
| `android-instrumentation` | Connected emulator/device instrumentation tests |
| `android-device` | Non-invasive ADB preflight; passes only for exactly one authorized target |
| `e2e` | Durable agent-runtime acceptance using inert synthetic executors |
| `integration` | Local FastAPI, paired-device, browser-worker and desktop contract integration |
| `full` | Backend, desktop, call contracts, agent end-to-end acceptance, frontend and Android unit/build suites |

Example:

```powershell
py -3.12 scripts/selftest.py --profile agents
py -3.12 scripts/selftest.py --profile browser
py -3.12 scripts/selftest.py --profile desktop-safety
py -3.12 scripts/selftest.py --profile calls
py -3.12 scripts/selftest.py --profile memory
py -3.12 scripts/selftest.py --profile connectors
py -3.12 scripts/selftest.py --profile models
py -3.12 scripts/selftest.py --profile security
py -3.12 scripts/selftest.py --profile pairing
py -3.12 scripts/selftest.py --profile android-companion
```

Each profile is an allowlisted fixed command. The profile list is also validated by `tests/test_selftest_runner.py` so renamed or missing test files are caught by CI.

## Capability inventory

The machine-readable inventory lives at `screen ai/public/capability-inventory.json`. It maps each SelfTest profile to a CHERRY AI capability, states what evidence is required, and lists hardware/provider checks that cannot be proven by hosted CI. The test suite validates that every named profile is represented and that all hardware checks remain explicitly `MANUAL REQUIRED` until real evidence is recorded.

Do not mark a capability complete from a successful build alone. Record the exact build/commit, environment, test steps, result status and relevant sanitized evidence. Never attach API keys, OAuth tokens, personal recordings or production user data.


## Structured local evidence (schema v2)

Every run receives a unique run ID, UTC start/finish timestamps, profile, overall status, per-step status/exit code/duration, platform and Python runtime metadata. When Git is available, the current commit SHA is recorded. JSON reports are validated and written with an atomic replace so interrupted writes do not leave a partially written final report.

Example:

```powershell
py -3.12 scripts/selftest.py --profile backend --report artifacts/selftest/backend.json
```

Evidence deliberately excludes the process environment, credentials, raw stdout/stderr, recordings and user data. A failed command points to the live console or CI logs rather than copying potentially sensitive output into a report. Keep `artifacts/selftest/` local and do not commit raw run artifacts.

The SelfTest dashboard now includes a local evidence viewer. Open `screen ai/selftest.html` from the running frontend, run a profile using its displayed `--report artifacts/selftest/<profile>.json` command, then choose that JSON file in **Inspect a SelfTest evidence report**. The viewer checks the schema, product, overall/step statuses and duplicate step names before displaying the result table. It reads the selected file in the browser only; it does not upload it or persist a pass/fail claim. Imported JSON is not cryptographically authenticated, so compare the recorded commit SHA and corresponding GitHub Actions run before using it as release evidence.


## Opt-in voice hardware smoke tests

Install the optional audio backend:

```powershell
py -3.12 -m pip install sounddevice numpy
py -3.12 scripts/voice_hardware_selftest.py --list-devices
```

Microphone capture is never automatic. Ask the device owner to grant OS microphone permission, then run:

```powershell
py -3.12 scripts/voice_hardware_selftest.py --allow-microphone --seconds 2 --report artifacts/selftest/microphone.json
```

The sample is held in memory only; the script stores no recording and prints only an RMS level. A quiet/zero sample fails and may indicate muted input, wrong device or missing permission. Hardware runs write a schema-v2 evidence report to `artifacts/selftest/voice-hardware.json` by default; use `--report` to choose a different local path. The report contains only status, a microphone RMS metric, timestamps and non-secret runtime metadata—never audio bytes, device names, credentials or raw logs. Failure codes distinguish missing audio dependencies, unavailable/denied devices, low input level and required human confirmation. Speaker test:

```powershell
py -3.12 scripts/voice_hardware_selftest.py --allow-speaker --seconds 2 --report artifacts/selftest/speaker.json
```

This plays a low-amplitude synthetic 440 Hz tone. The result remains `MANUAL REQUIRED` until a person confirms audibility. Run on a safe volume setting. The utility does not initiate calls, upload audio, or change system audio settings.


## Failure diagnosis codes

Each SelfTest command step now includes a stable `failure_code` when it does not pass:

| Code | Meaning | First safe diagnostic |
|---|---|---|
| `MISSING_EXECUTABLE` | Required program is not installed or not on PATH | Install the documented project tool and reopen the terminal |
| `TIMEOUT` | The configured test deadline was reached | Inspect live test output and environment load; do not blindly increase timeouts |
| `NONZERO_EXIT` | The test process ran but failed | Review the corresponding local console or GitHub Actions log |
| `PROCESS_START_ERROR` | The operating system could not start the process | Check permissions, working directory and executable availability |
| `AUDIO_BACKEND_MISSING` | Optional audio dependencies are unavailable | Install the documented optional audio packages |
| `MICROPHONE_PERMISSION_OR_DEVICE` | Audio device access failed | Check OS permission, device selection and whether another app owns it |
| `LOW_INPUT_LEVEL` | Captured microphone signal was effectively silent | Check mute, input gain and selected microphone |
| `MANUAL_CONFIRMATION_REQUIRED` | Software cannot prove physical speaker audibility | Confirm the synthetic tone was heard in person |

Evidence validation rejects unrecognized failure codes. Codes are diagnostic labels, not repair instructions; SelfTest never runs commands suggested by a failure code.


## End-to-end agent acceptance

Run the deterministic acceptance profile:

```powershell
py -3.12 scripts/selftest.py --profile e2e --report artifacts/selftest/e2e.json
```

The acceptance tests exercise CHERRY AI's real persisted agent runtime: task planning, capability grants, platform-bound claims, independent verification, dependency-gated owner approval, execution receipts, restart persistence and audit-chain integrity. External action adapters are inert synthetic fixtures. In particular, the email scenario verifies the approval and receipt contract but never sends a message. This profile is not evidence that a real model provider, browser session, email account, Windows UI, Android device, microphone or speaker works. Those remain separate provider/hardware/manual checks.

The `full` profile also runs this acceptance suite as a dedicated step.


## Cross-component local integration

Run the focused integration suite:

```powershell
py -3.12 scripts/selftest.py --profile integration --report artifacts/selftest/integration.json
```

This profile joins the FastAPI agent API, durable agent runtime, paired-device authorization, browser-worker queue, companion API, browser approval policy and device registry. The dedicated end-to-end scenario creates a task through the authenticated phone API, claims it as a same-account browser worker, records a synthetic execution receipt, submits independent verification, checks origin-device updates and trust-summary integrity, and proves a second account cannot see or claim the task. Browser execution is an inert fixture: no browser is launched and no external network request is made. A second scenario exercises role-token-protected specialist work orders, bounded claims and untrusted proposed actions; duplicate/conflicting results cannot overwrite an accepted result, expired leases are reclaimed only within the attempt budget, and cancellation of a parent task invalidates outstanding specialist work and rejects late results. Provider failures and invalid model output release only the active claim generation for a bounded retry, persist sanitized error codes, and become terminal after the attempt budget is exhausted. Long-running provider calls renew their claim through a daemon heartbeat; renewal is atomic, bounded by work-order expiry, and fenced by worker ID plus attempt generation. Expired/replaced workers and terminal parent tasks cannot renew a lease. A restart-recovery test creates a fresh store and supervisor over the same SQLite database, reclaims an expired lease, and completes the order without relying on prior process memory. Provider-backed workers also reload the parent task from the shared runtime database before claiming and immediately before persisting a result, so a stale supervisor snapshot cannot authorize work after a terminal transition. The parent review remains non-executable and no specialist action is run on a real device.

Android app installation, physical LAN reconnect, OEM background behavior and actual desktop UI automation remain separate connected-device/manual checks. The integration profile is not a substitute for those tests.


## Non-invasive Android ADB connectivity probe

Before running connected instrumentation tests, verify that ADB sees exactly one authorized Android target:

```powershell
py -3.12 scripts/android_adb_probe.py --report artifacts/selftest/android-adb.json
```

The probe runs only `adb devices -l`. It does not install or launch the app, read personal files, capture screenshots, or change device settings. It reports **PASS** only when exactly one authorized target is visible; missing ADB, no device, unauthorized/offline devices, and multiple targets are reported as **BLOCKED** with distinct failure codes. Device serials and raw ADB output are never stored.

A passing probe proves ADB connectivity only—not CHERRY AI installation, pairing, microphone, LAN, background execution or OEM behavior. Continue with `android-instrumentation` and the physical-device checklist separately.


## Non-invasive Android device connection probe

Check that ADB can see exactly one authorized Android target without installing, launching, inspecting or changing anything on the phone:

```powershell
py -3.12 scripts/selftest.py --profile android-device
```

The profile writes sanitized evidence to `artifacts/selftest/android-adb.json`. `PASS` means only that one authorized ADB target is visible; no claim is made about CHERRY AI installation, pairing, permissions, network access or background behavior. Missing, unauthorized, offline or ambiguous devices are reported as `BLOCKED`.


## December 18 reliability regression additions
- Agent recovery guidance treats `completed`, `failed`, `cancelled`, and `skipped` as terminal and returns a non-retry outcome even when the reported transient error is a network timeout.
- Android private-network HTTP endpoint validation parses four numeric IPv4 octets before accepting loopback/private ranges. A hostname that merely begins with `127.` is not treated as loopback.
- The Windows executor rejects backend URLs containing embedded credentials, query strings, or fragments, and clears task-bound screen-observation state for skipped tasks as well as other terminal states.
- These are automated source/unit regression checks. Android OEM networking and Windows runtime behavior still require device/host acceptance.


## Execution claim fencing and Android lifecycle hardening
- Every device execution result now carries the attempt generation returned by the claim endpoint. The API requires it, the runtime checks it inside the same SQLite write transaction as the result, and successful device receipts cryptographically bind the same generation. A delayed result from an earlier claim is rejected even when the same device ID later reclaims the step.
- Desktop, Android foreground, and Android WorkManager clients include the generation in both signed receipts and result requests.
- Skipped parent tasks are terminal for claim/result handling. Android background notifications now surface skipped terminal outcomes.
- Android backend URL configuration rejects query strings in addition to credentials/fragments, and private HTTP host validation uses numeric IPv4 parsing.
- Regression tests cover stale same-device result rejection, signed claim-generation binding, desktop request propagation, Android source contracts, and skipped-task terminal behavior. Physical Android/Windows execution remains a separate acceptance requirement.


## Device, browser, and Android recovery hardening
- Device heartbeat and capability refresh now perform a conditional write under `BEGIN IMMEDIATE`, matching the device ID, token hash, and non-revoked state. A concurrent revoke therefore wins cleanly; a request that authenticated just before revocation cannot report a stale online state or refresh capabilities afterward.
- Device-origin revocation and claim checks treat `skipped` as terminal, avoiding a second cancellation attempt against a task that has already reached its final state.
- Android WorkManager background sync has a five-attempt retry budget. Repeated failures surface a reconnect/retry notification and stop that work request rather than retrying indefinitely.
- Browser navigation planning accepts only exact `url` arguments and public HTTPS destinations. It rejects credentials, malformed hosts, local/internal hostnames, and non-global IP literals; product-search plans accept only a bounded, control-character-free `query`.
- Regression coverage includes concurrent-revocation simulation, skipped-origin task claims, Android retry-budget source contracts, and public-host browser URL policy. DNS resolution and real browser navigation remain runtime/device acceptance tests; static policy checks do not prove DNS rebinding resistance.


## Multi-device execution and task-state consistency follow-up
- Task progress accounting treats cancelled step rows as terminal, so they are not counted as unfinished work in progress and summary totals.
- The Windows executor now treats the server's successful claim response as authoritative when the earlier available-task snapshot becomes stale. This avoids abandoning a valid, already-acquired claim solely because another worker or state transition changed the next eligible step between listing and claiming.
- Android background task notifications, reconnect prompts, alarm labels and notification channel names use the CHERRY AI product identity consistently.
- Regression coverage was added for cancelled-step progress, desktop stale-snapshot/authoritative-claim handling, and Android notification branding.
- These are source-level regression tests. They do not establish a physical Windows/Android acceptance pass; GitHub Actions for the resulting commit must complete before this batch is considered CI-validated.


## Browser, Android claim, and task queue hardening follow-up
- The Windows desktop executor now independently validates browser destinations at the final local dispatch boundary, blocking private/non-global IPs, local/internal names, ambiguous numeric host forms, embedded credentials, control characters and malformed hosts. This is defense in depth; it does not solve DNS rebinding after validation.
- Android WorkManager now validates the actual server claim response (step ID, attempt generation, Android platform and background-supported capability) before dispatching a side effect. A foreground-only claim is not incorrectly executed or reported as a completed background action; it is surfaced for foreground continuation and allowed to expire for the appropriate client.
- AgentRuntime candidate selection explicitly excludes cancelled rows, preventing cancelled work from entering the candidate scan.
- Added regression coverage for private/link-local/shared IPv4, IPv6 local ranges, legacy numeric hosts, Android claim validation, and cancelled-step selection.
- These tests require GitHub Actions confirmation; Android/Windows runtime and DNS-level behavior still require physical/runtime acceptance.


## Multi-area lifecycle and resource-boundary follow-up
- Specialist failure handling and expired-work recovery now re-check the parent task's account and terminal state inside the same SQLite write transaction. A completed, failed, cancelled, skipped, missing, or mismatched parent causes queued/claimed specialist work to be cancelled rather than requeued.
- Device pairing labels reject control characters and device bearer-token inputs are length-bounded before hashing.
- AgentRuntime now checks the conditional claim update's affected-row count before changing task state or writing claim audit events.
- Windows browser process evidence now requires the exact requested URL as a complete command-line argument; a hostname substring such as `example.com.evil.test` cannot produce a false verification.
- Android background HTTP response bodies are capped at 1 MiB before JSON parsing to avoid unbounded response allocation.
- Added regression coverage for terminal-parent specialist recovery, exact browser destination evidence, and Android response-size bounds. CI must complete on the resulting commit; these source tests do not establish physical Windows/Android acceptance.


## Authenticated transport and specialist-claim race follow-up
- Android background HTTP calls explicitly disable automatic redirects and fail on 3xx responses before parsing a body. The paired-device bearer token is therefore not reused on an unexpected redirect.
- Windows desktop API calls also disable automatic redirects for every authenticated request; redirect responses remain non-successful API errors.
- Specialist work-order claim now re-reads the parent task's owner and state inside the same SQLite write transaction as the claim. Missing, cross-account, completed, failed, cancelled, or skipped parents cause the order to be cancelled before provider work can start, even if the dispatcher passed an earlier live snapshot.
- Regression coverage checks Android source contracts, desktop redirect behavior, and specialist parent-state/account races. CI must validate this batch; source-contract tests do not replace physical Android/Windows network testing.


## Terminal task-state consistency follow-up
- Added `skipped` to the runtime's declared task-state set so persisted skipped tasks are recognized consistently by state validation and audit transitions.
- Owner cancellation and expiry cleanup now preserve `skipped` as terminal rather than rewriting it to `cancelled` or `failed`.
- Task summaries now report the explicit `skipped` outcome instead of incorrectly falling through to `in_progress`; progress remains terminal with no remaining work.
- Regression tests cover cancellation, expiry, summary outcome and the declared state set. CI must validate these changes before merge.


## Long-running device execution claim leases

Device execution claims expire after the runtime's fixed five-minute lease. A paired executor may renew only its own currently running claim by sending the exact claim attempt generation to `POST /agent/tasks/{task_id}/steps/{step_id}/renew`. The backend performs the renewal under a SQLite write transaction and rejects wrong devices, replaced attempts, expired leases, expired/terminal tasks and paused tasks; renewal cannot resurrect a stale worker. The Windows executor renews during long local actions and treats a lost renewal as an uncertain, unsuccessful outcome rather than reporting success. Authenticated requests do not follow redirects. Android background actions currently rely on the fixed lease and should remain bounded; Android long-running foreground execution requires the same renewal loop before being considered fully covered. CI/source tests do not replace physical Windows or Android acceptance.


Lease renewal is also refused after the task's originating paired device has been revoked; the API cancels the still-active parent task and invalidates its specialist work before returning a conflict. The desktop waits for any in-flight bounded renewal request to finish before submitting the step result, avoiding a renewal/result race at the end of a long action.


### Device claim renewal coverage follow-up

- Fixed a Python syntax error in specialist work-order expiry recovery (`for row in rows`) that prevented 18 backend test modules from being collected.
- Android WorkManager now renews a live device claim every 60 seconds during long background actions, using the exact step ID and claim-attempt generation. It stops and joins the heartbeat thread before reporting a result; a lost/mismatched renewal produces an uncertain unsuccessful result.
- Desktop heartbeat shutdown now has a bounded join matching the HTTP request timeout, so shutdown cannot wait forever on a stuck renewal request.
- Added Android source-contract assertions and a terminal-task renewal rejection regression test. CI must verify compilation and runtime behavior; source-contract tests are not physical Android acceptance.

## Interpreting CI run state

Treat each GitHub Actions job independently. `success` means that job completed; `failure` means inspect its job log and fix the reported cause; `cancelled`, `skipped`, `queued` or `in_progress` is not a passing result. A cancelled run with no jobs has produced no test evidence and must be replaced by a fresh push or workflow dispatch before the commit is considered validated. Record the exact commit SHA for every result. Physical hardware/provider checks remain MANUAL REQUIRED even when every hosted CI job succeeds.

CI concurrency note: PR branches are validated by pull_request runs (not duplicate push runs); direct push validation is limited to shared branches. Runs use branch/PR-level latest-run-wins concurrency. This prevents new commits from adding a second validation stream, but does not retroactively cancel runs created under older commit-specific groups. Always judge results against the exact head SHA; `cancelled`, `queued`, and `in_progress` are not passing results.

Cloud browser worker result contract: every success or failure report must include the `attempt_count` returned with its claim as `claim_attempt`. A worker must not submit a result when the claim response has no positive attempt generation.


### Imported evidence validation hardening

Schema-v2 evidence is limited to 100 steps. Timestamp pairs must be timezone-aware and ordered, process exit codes must agree with PASS/FAIL, and the environment object accepts only non-secret platform/runtime fields plus a validated Git commit SHA. The browser importer applies the same checks and continues to reject files larger than 1 MB.


### Specialist supervisor and parent-review safeguards

The supervisor reports recovered and exhausted leases separately from dispatcher-level worker failures and infrastructure errors. Malformed pending scopes are isolated so one bad queue row does not prevent later account scopes from being processed. Parent review rejects duplicate work-order IDs, oversized review batches, excessive proposed-action lists, and oversized deliverables. Specialist proposals remain untrusted and never receive execution authority from review.


### Terminal verification and Android background-claim recovery
- Cancellation and task expiry now terminalize steps that had already executed but were still awaiting independent outcome verification. These steps are recorded as failed/unknown rather than skipped or left pending, and an append-only audit event records why verification was abandoned.
- Late verification evidence remains rejected after the parent task becomes terminal.
- Execution receipts cannot claim an outcome was verified when the execution itself failed.
- Android background sync treats stale-queue claim conflicts (404/409) as benign races, but sends other non-success claim responses through WorkManager's bounded retry path. Malformed successful claim responses fail closed.
- Regression coverage is source/runtime-level. Android compilation, WorkManager scheduling and physical-device recovery still require their dedicated SelfTest/manual checks.


## Windows desktop signing-key and receipt safeguards
- Desktop pairing verifies that the credential store can persist and read back a P-256 private signing key before consuming the one-time pairing code. If exchange or credential commit fails, the local token/key set is cleared rather than leaving a partial credential.
- A paired desktop cannot silently overwrite its existing credential set; revoke/disconnect first, then start a fresh pairing flow.
- Startup rejects incomplete token/device/key triples and malformed or non-P-256 private keys. Successful result submission requires a non-empty account-bound receipt context, exact claimed step ID, valid attempt generation, capability and argument mapping before signing.
- Pairing responses are validated before persistence: the server must explicitly confirm both exchanges, return a 32-character lowercase UUID-hex device ID, a bounded URL-safe bearer token, the exact desktop platform and the exact unique desktop capability set. No malformed values are string-coerced into credentials.
- Credential Manager read-back verifies both token and device ID. Any malformed response or partial credential commit clears the staged signing key and all device credentials.
- Regression tests cover key-store preflight, malformed/missing response fields, unexpected/duplicate capabilities, wrong platform, failure cleanup, re-pair refusal and malformed claim context. They require CI confirmation and do not prove Windows Credential Manager behavior on a physical PC.


### Claim expiry, device revocation and malformed-client recovery
- Backend execution-result submission now rechecks the active claim lease timestamp inside the same SQLite write transaction. A worker whose lease expired cannot submit a late result merely because no replacement worker has claimed the step yet.
- Independent outcome verification is bound to the same live claim lease and rejects evidence submitted after lease expiry.
- Result, verification and renewal writes recheck paired-device registration/revocation inside the write transaction, closing the authenticate-then-revoke race for these state transitions.
- Device result and claim-renewal API models use strict JSON booleans/integers; values such as string booleans or boolean-as-integer claim generations are rejected instead of coerced.
- Windows desktop execution fails closed if task ID, step ID or claim generation is malformed. It no longer falls back to executing the action without claim heartbeat protection.
- Android WorkManager rejects malformed, missing or oversized task-queue payloads and queue items instead of treating them as an empty queue or silently skipping malformed identity.
- Regression coverage added for stale result/verification claims, revocation after initial authentication, strict request types, desktop invalid-claim fail-closed behavior and Android queue-shape validation.
- These tests are committed but must run in CI. Source-contract tests do not replace an Android build or physical Windows/Android acceptance.


## Windows WebView execution trust boundary
- The WebView device panel is intentionally status/disconnect-only. It must not call the device pairing completion endpoint, claim desktop work, invoke native device actions, or submit unsigned step results.
- Secure pairing and task execution use `py -3.12 -m desktop.executor --pair` and `py -3.12 -m desktop.executor` from the repository root.
- Tauri reads only device ID/token metadata from the same Windows Credential Manager service/accounts as the Python executor; it never returns the private signing key to JavaScript. Disconnect clears token, device ID and signing-key entries together.
- This is a fail-closed interim boundary, not a completed native in-app executor. The WebView must remain unable to execute tasks until it delegates to the native signed-receipt implementation.


## Android background task protocol hardening
- Queue, claim, lease-renewal, heartbeat and task-update responses are validated with strict JSON types before any device-side action or successful receipt.
- A claim must match the exact queued task step and capability, target Android, include a bounded integer attempt generation, a JSON arguments object, and a non-empty account ID from the server's receipt context.
- Android signs receipts using the exact validated claim arguments and account context; it does not substitute empty defaults for malformed fields.
- Malformed task updates trigger bounded WorkManager retry rather than being silently ignored.
- JVM regression tests cover malformed envelopes, duplicate queue steps, mismatched claims, coerced attempt numbers, missing arguments/context, invalid renewal data and malformed task updates.


### Android task-update payload and notification integrity
- Validate each task-update step's exact string identity, title, capability and lifecycle state before the worker consumes it.
- Reject duplicate step IDs, malformed receipt types, oversized receipt confirmations, and malformed/oversized task or step error text.
- Bound task-update step counts and retain the existing task-level identity/state checks.
- The notification consumer now uses strict JSON getters for validated task identity, goal and steps; it no longer silently skips malformed entries or invents a fallback task title.
- JVM protocol tests and a Python source-contract test cover the rejection paths. These checks still require the Android Gradle unit-test/build workflow and physical-device notification acceptance; no runtime pass is inferred from source tests.


## Android receipt signing compatibility
- Android receipt hashing/signing uses a shared canonical JSON implementation aligned with the backend's Python JSON rules: sorted Unicode keys, UTF-8 output, unescaped Unicode, strict JSON escaping, finite numeric values and normalized floating-point exponent notation.
- Android validates the exact signed receipt field set, identity bounds, attempt generation, SHA-256 argument digest, success/verification flags, evidence object and receipt lifetime before signing.
- Receipt payloads are capped before signing with room reserved for the signature; the complete signed receipt is checked against the backend's 10 KB limit.
- Android now requires an explicit successful JSON envelope from the receipt-result endpoint rather than treating any HTTP 2xx body as an acknowledgement.
- JVM regression coverage includes canonical JSON vectors, Unicode, floating-point values, digest parity, receipt schema failures, oversized receipts and expiry bounds.


### Android background notification and worker lifecycle recovery
- Terminal task notifications use a stable task-scoped Android notification tag, so a WorkManager retry updates the same visible notification instead of creating a second one or colliding on task-title hashes.
- Notification delivery is deduplicated by task ID and terminal state. The persisted ledger is committed only after notification posting succeeds; denied notification permission does not falsely record delivery, allowing a later periodic sync to retry.
- Notification detail selection preserves explicit task/step failure messages and uses receipt confirmation only as a fallback.
- Immediate sync requests use unique-work `KEEP` rather than `REPLACE`, so a new trigger cannot cancel an already-running worker in the middle of a local device action.
- Six source-contract tests cover stable notification identity, task-scoped dedupe, ledger ordering, permission-denial recovery, error-detail precedence and non-replacement of active work.
- These source tests do not prove process-death recovery, OEM scheduling, or notification permission behavior on a physical Android device. Run Android JVM/Gradle tests and the physical-device checklist before treating this lifecycle batch as verified.


### Android capability argument contracts
- Before an Android task can perform a device-side action, the worker validates an exact per-capability argument schema: volume is an integer percentage, alarms accept an integer hour and optional integer minute, app launch accepts one exact app label, UI click accepts one exact element name, and screen observation accepts no arguments.
- Fractional/coerced values and unexpected fields are rejected and reported against the active claim rather than being silently truncated by Android JSON accessors.
- Screen-observation evidence is bounded to 7 KB before inclusion in a signed receipt so the signed payload remains within its reserved signing budget.


## SelfTest evidence validation boundary (2026-12-19)

Schema-v2 evidence is validated consistently by the Python writer and the browser-only dashboard importer. Run/profile identifiers and step names reject control characters and enforce their documented lengths; descriptions and limitations are bounded; command metadata is an argument array of bounded plain strings; step durations cannot exceed 24 hours; and step timestamps must remain inside the enclosing report timeline. The dashboard treats imported evidence as untrusted local data and renders it as text only. These checks improve evidence integrity but do not authenticate a report: always compare its commit SHA with the corresponding GitHub Actions run.


### Closed SelfTest evidence schema and parser parity
- Schema version 2 accepts only documented report and step keys; unexpected keys are rejected rather than silently carried through the evidence pipeline.
- Timestamps must use the same explicit timezone-aware ISO-8601 shape in Python and the browser importer, with at most six fractional-second digits.
- Environment metadata and displayed step text reject control characters. Environment keys remain allowlisted and must not contain credentials or raw process environment data.
- A `NONZERO_EXIT` failure cannot be paired with a successful zero exit code.
- These constraints protect the integrity and privacy of imported reports; they do not cryptographically authenticate a report or prove that its claimed test process ran. Verify the report commit SHA against the actual CI run.

- An empty command array is accepted only for a `BLOCKED` step carrying `INVALID_TEST_CONFIGURATION`, matching the runner's intentional representation when it refuses malformed local configuration. Empty commands remain invalid for all other evidence.
- The browser importer validates real calendar dates, clock ranges and timezone-offset ranges rather than relying on permissive JavaScript date normalization. It also distinguishes an absent optional field from an explicitly supplied `null`, matching Python validation.
- Timeline comparisons retain all six fractional-second digits in the browser importer, so sub-millisecond ordering is not lost to JavaScript's millisecond-only `Date.parse` result.


### Signed receipt verifier strictness follow-up
- Backend receipt verification now requires the exact signed field set and a complete server-derived execution context; extra signed fields and partial expected-context callers fail closed.
- JSON canonicalization rejects non-string object keys, malformed Unicode and excessive nesting as receipt-domain errors rather than leaking encoder exceptions into an HTTP 500.
- Receipt version validation rejects booleans even though Python treats True as equal to integer 1; receipt IDs also reject control characters.
- Python and Android regression tests cover strict version typing and Unicode code-point ordering. GitHub Actions must run before this change is treated as CI-verified.


### Signed execution receipt hardening follow-up (2026-12-20)
- Canonical JSON traversal now detects cyclic structures, limits nesting and node count before encoding, rejects unsupported Python values/non-finite numbers/oversized integers, and caps encoded canonical data at 64 KiB.
- Receipt verification validates exact primitive types for server-expected context, including rejecting booleans masquerading as integer claim generations.
- Receipt time-policy inputs are range-checked and reject booleans, negative skew, and unsafe maximum-age values.
- Signature text must be canonical Base64 with a bounded DER ECDSA signature length; receipt identity/context strings and argument digests are validated before cryptographic verification.
- Private signing-key input is bounded before PEM parsing. Regression tests cover cycles, width/size/depth, unsupported values, boolean context and invalid time policy.
- Changes are committed to PR #103; CI has not run for the resulting commit in this session. No test pass is claimed.


### Android signed receipt acknowledgement and retry contract
- Android now reuses the exact same signed receipt body for up to three bounded submissions when the result request encounters a network exception, HTTP 408/425/429, or a 5xx response. It does not regenerate the receipt ID or signature between attempts.
- Receipt validity is extended to 300 seconds, matching the backend verifier's maximum accepted lifetime and giving bounded delivery retries room to complete.
- The backend verifies the signature and server-known claim context before treating a settled-step submission as an acknowledgement replay. Only the same receipt ID, device, step, and claim attempt in an already successful completed or awaiting_verification state is acknowledged.
- A different valid receipt for a settled claim is rejected with HTTP 409. Duplicate acknowledgement does not call the runtime transition again or consume the receipt ID twice.
- The API regression test checks both exact replay acknowledgement and replacement-receipt rejection; the worker source-contract tests cover bounded retries and acknowledgement validation.
- This is bounded in-process retry, not durable offline receipt storage: process death before the acknowledgement is received can still lose the locally generated result. Physical Android/network-fault testing remains required.


### Mission plan quality evaluation (2026-12-20)
- Added deterministic goal-term coverage scoring so proposed steps can be checked against the requested objective.
- Flagged vague expected outcomes that cannot be meaningfully verified.
- Detected repeated identical capability/platform/argument actions without assuming all repeated-looking actions are invalid.
- Identified high-risk or irreversible approval-gated steps that lack an explicit checkpoint or verification requirement.
- Returned a bounded 0–100 score, a readable quality band, and machine-readable issue codes.
- Exposed the advisory quality report on successful planner results without modifying the action plan or changing authorization. The evaluator explicitly reports `execution_authorized=false`; runtime permission checks, live device grants, approvals and signed execution receipts remain authoritative.
- Added regression tests for strong plans, vague outcomes, duplicate actions, high-risk checkpoint gaps and bounded scoring.
- Verification status: source and tests committed; no local Python execution or fresh GitHub Actions run is available in this session. Do not treat the tests as passed until CI runs on the exact head.


### Desktop execution receipt acknowledgement hardening
- The Windows executor now requires literal boolean success and verified values from its local execution result; truthy strings, integers and nulls cannot be coerced into an execution outcome.
- A successful HTTP response is not treated as a completed submission by itself. The acknowledgement must explicitly state success=true, identify the exact task, include exactly one matching step, and report a recognized step state.
- Optional duplicate-replay metadata must be a real boolean. Malformed or mismatched acknowledgements raise a bounded API error so the polling loop retries rather than recording a false completion.
- Added regression coverage for missing/false acknowledgement, task/step mismatch, duplicate step IDs, unknown states, malformed duplicate markers and coerced local outcome flags.
- These are committed source changes; execute the desktop test workflow on the resulting commit before treating them as validated.

- Follow-up: aligned the acknowledgement state allowlist exactly with the backend `STEP_STATES` contract (`pending`, `awaiting_approval`, `awaiting_verification`, `ready`, `running`, `completed`, `failed`, `skipped`). Non-string state values are rejected without raising an unhandled type error.


### Evidence-aware mission continuation
- Task snapshots include a bounded `mission_resume` brief derived from the existing task ledger; no parallel mission database is introduced.
- Only completed steps with successful execution receipts are carried forward as verified progress. Steps requiring independent verification additionally require an explicit verified result.
- Running or awaiting-verification work is treated as ambiguous and must be checked before continuation; approval waits, paused checkpoints, failures and terminal states receive distinct continuation modes.
- The brief omits action arguments, raw receipts, audit payloads and free-form errors, and is capped at 20 steps by default (30 maximum).
- The field is advisory only: it never resumes, retries, approves or dispatches work. The caller must re-read live state and preserve existing device permission, approval and signed-receipt gates.
- Regression tests cover receipt-backed progress, verification-required steps, ambiguous outcomes, terminal tasks, bounded context and sensitive-field omission. Run backend tests/CI on the exact commit before treating these tests as passed.


- A failed terminal mission is reported as `terminal_failure_review`, distinct from ordinary completed/cancelled/skipped missions. It is not automatically resumed or retried; recovery must be planned as a new, reviewed operation after inspecting the failure evidence.


### Android durable signed-receipt recovery
- Successful Android execution results are written before POST as AES-GCM ciphertext using the non-exportable Android Keystore credential-encryption key. The authenticated record binds account/device/task/step/claim-attempt identity, exact result body, endpoint path and receipt ID.
- The write uses synchronous SharedPreferences `commit()`; the exact signed body is then submitted with the bounded retry policy. A pending record is drained at worker startup before any new task is claimed.
- The record is cleared only after a valid backend success envelope and only when the acknowledged receipt ID still matches. Pairing identity mismatch discards the old record rather than submitting it with a replacement device credential.
- Source-contract tests cover encryption/AAD, write-before-POST ordering, identity binding, recovery-before-claim and acknowledgement-before-clear ordering. Android Keystore, process-death/reboot recovery and real backend duplicate acknowledgement still require Gradle/device integration tests; source checks are not runtime verification.

- On first receipt creation, the worker persists the account ID from the server-validated claim context into the encrypted device credential before writing the pending receipt. This supplies the expected account scope for subsequent restart recovery; the device ID and bearer credential remain the pairing identity.


### Late receipt acknowledgement reconciliation
- The backend now permits freshness expiry to be bypassed only for a receipt already committed to the same step when the device, claim attempt, receipt ID and exact ECDSA signature all match the stored receipt.
- The signature still undergoes full cryptographic verification and all server-derived account/device/task/step/capability/argument checks. The receipt's original lifetime must remain structurally valid and its issue time cannot be in the future.
- Expired receipts that were never committed still fail normal freshness verification; they cannot settle a stale/replaced claim or trigger an action.
- Android restart recovery resubmits the exact persisted body. A successful normal or duplicate acknowledgement is validated before the matching local record is cleared.
- Regression coverage simulates a receipt arriving after its freshness window and a correctly signed altered payload reusing the receipt ID. These tests are added but have not yet been executed in this environment.


- Android Keystore instrumentation coverage: `DeviceCredentialStoreRecoveryTest` exercises encrypted persistence/reload, pairing-identity mismatch cleanup, exact receipt-ID acknowledgement clearing, and authenticated-decryption failure after ciphertext tampering. These run through `:app:connectedDebugAndroidTest` on the Android emulator; a source-contract test alone is not a substitute for this runtime coverage.

- Late acknowledgement replay binds to the immutable, server-stored signed receipt context rather than the active `claimed_by` pointer. The runtime clears that pointer when a step completes, so requiring it would reject the exact delayed retry this recovery path is intended to acknowledge. The backend regression now asserts the completed step has no active claimant before replaying the exact receipt.
