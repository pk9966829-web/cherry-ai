# Running CHERRY AI SelfTest locally

Run these commands from the repository root after installing the project's normal development dependencies.

```powershell
py -3.12 scripts/selftest.py --profile backend --report artifacts/selftest/backend.json
py -3.12 scripts/selftest.py --profile desktop --report artifacts/selftest/desktop.json
py -3.12 scripts/selftest.py --profile voice --report artifacts/selftest/voice.json
py -3.12 scripts/selftest.py --profile frontend --report artifacts/selftest/frontend.json
py -3.12 scripts/selftest.py --profile android --report artifacts/selftest/android.json
py -3.12 scripts/selftest.py --profile full --report artifacts/selftest/full.json
```

For a connected Android emulator/device, run `--profile android-instrumentation`.

The runner only exposes named, hard-coded profiles. It does not accept shell commands, scripts, file paths to execute or arbitrary test arguments. A missing tool or timed-out environment is **BLOCKED**, not PASS.

## What is not automatically proven

- Physical microphone capture and speech-to-text quality.
- Speaker playback, voice naturalness and acoustic latency.
- Real Android OEM background behavior and permissions.
- Actual QR pairing with a physical phone and a reachable backend.
- Windows-to-Android LAN connectivity.
- External provider availability, billing, quotas and real credentials.
- Full user-perceived correctness of every possible AI response.

These require dedicated hardware/provider tests and should be recorded as **MANUAL REQUIRED** or **BLOCKED** until executed. Never infer their success from unit tests or a successful build.

## CI

The GitHub Actions workflow `.github/workflows/cherry-ai-selftest.yml` runs the main automated suites on pull requests and pushes. Review each job independently; a green build is not a substitute for physical-device verification.
