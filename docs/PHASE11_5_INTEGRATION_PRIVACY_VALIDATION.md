# CHERRY AI Phase 11.5 — Integration and Privacy/Security Regression

## Automated regression matrix

The regression suite exercises the Phase 11 handoff boundary as a matrix of independently required gates:

- Source freshness/context usability must be affirmative.
- No-screenshot-retention disclosure must be explicit (`false`).
- User intent confirmation is required to propose a task handoff.
- Explicit action approval is required separately to authorize dispatch.
- Visual content remains untrusted evidence in every state.
- Verification remains required after authorized dispatch; an observation/handoff receipt does not claim an action is verified.

Tests additionally cover fail-closed behavior for stale/unusable context, missing disclosure, and disclosure indicating screenshot retention. Phase 11.1–11.4 unit tests remain in the full repository suite.

## CI validation

Phase 11.4 head commit `769f0a143062d781153dfbceea0c26ab06d2a0d9` passed both GitHub Actions workflows:

- CHERRY AI Full Repository Validation — run 440, success.
- VOSI autonomous agent foundation — run 690, success.

Phase 11.5 is still in progress until its new regression tests and the full repository validation pass on the updated PR head.

## Manual platform validation still required

Automated CI cannot establish behavior on a user's physical Windows desktop or Android device. Before declaring Phase 11 fully validated, perform and record these checks on supported environments:

- Windows: sensitive credential/password/payment windows are refused before capture; ordinary productivity app capture only proceeds with explicit approval.
- Windows: source timestamps/freshness correctly withhold stale OCR/UIA and observation sessions expire/clear as specified.
- Windows: a screen-derived proposed task requires user intent confirmation and a separate action approval; the result is independently verified or clearly marked unverified.
- Android: debug APK builds and installs/launches on a supported device; verify screen-context features remain unavailable or gated when desktop-only adapters are absent.
- Web/Tauri: frontend build and desktop app launch smoke check; no visual observation data is exposed beyond the intended local boundary.

Do not treat CI success as a substitute for these manual device/platform checks.
