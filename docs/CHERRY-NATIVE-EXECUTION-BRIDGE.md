# CHERRY AI Native Execution Agent Bridge

This branch connects the desktop chat UI to the existing allowlisted Windows command router.

## How it works

1. The desktop UI sends a command to `POST /execution-agent/execute` before sending a normal chat question.
2. The backend accepts native execution requests only from loopback clients (`127.0.0.1` / `::1`).
3. Commands are routed through `route_local_command` (allowlist only). Arbitrary shell commands are never passed to `cmd`, PowerShell, or `eval`.
4. Supported commands return an execution result. Unsupported requests fall through to normal CHERRY AI chat/screen assistance.
5. Shutdown/restart remain confirmation-required and are never executed by this bridge.
6. Remote / LAN requests to `/ask` cannot trigger local PC command routing.

## Endpoints

- `GET /execution-agent/status`: reports native executor availability, supported capability groups, and whether standalone agent routes are mounted.
- `POST /execution-agent/execute`: loopback-only native command execution. Body: `{ "command": "open YouTube" }`.

## Supported native actions (current router)

- Open allowlisted apps, folders, websites
- YouTube, Google, Flipkart, Amazon search
- Basic arithmetic
- Set volume, volume up/down, mute toggle
- Lock PC
- Open Wi-Fi/Bluetooth settings
- Launch a fixed allow-list of Windows apps (Calculator, Notepad, Explorer, Task Manager, Paint, Edge, Chrome, Office apps)
- Open validated HTTPS pages in the default browser
- Screenshot
- Windows Clock timer shortcut (timer entry is manual)

Unsupported commands return `supported=false` and `executed=false`. No shell execution is available.

## Boundaries and next steps

## Paired Windows task executor

The Windows desktop UI already has a secure pairing panel and worker loop:
- Pairing code is one-time and expires after five minutes.
- Device bearer token is stored through Windows Credential Manager.
- The app sends a heartbeat every 60 seconds and polls available tasks every 15 seconds.
- Tasks are claimed by the paired desktop, executed through fixed Tauri commands, and reported to the task ledger.
- Sensitive shutdown/restart requests are shown as a local confirmation dialog before approval is sent; the native OS command still requires the explicit confirmed flag.

New desktop task capabilities added in this change:
- `device.app.launch`: fixed executable allow-list; no arbitrary executable paths or shell strings.
- `device.browser.open_url`: HTTPS only, rejects embedded credentials, control/whitespace and overlong URLs.

The task planner checks that a matching online paired device advertises the capability before queuing a task. Multi-step tasks remain sequential in the durable runtime. The executor reports the native adapter's success message in its receipt; this confirms the native API accepted the action, not that a human-visible page finished loading.

## Standalone agent package

The standalone execution-agent package is not present in this repository tree. It must be provided as a release/archive or repository path before integration. It will be inspected for its process model, permissions, network endpoints, update mechanism, and shell/command surface before any code is connected. No availability claim is made for that separate package.

## Phase readiness and Phase 3 gate

**Current status: Phase 1 foundation is present; Phase 2 implementation is progressing. Windows build and real-device verification remain mandatory before Phase 3.**

### Phase 2 implementation progress

- [x] Bounded plain-text task capability wired through planner, task API, paired Windows executor, and Tauri native bridge.
- [x] Fixed keyboard shortcuts wired through the task stack with an allow-list (Ctrl+A/C/V/X/Z/Y/S/F/L/W, Ctrl+Shift+T, Esc, Tab, Backspace) and native local confirmation.
- [x] Bounded mouse click and scroll tasks wired through the planner, API, paired desktop worker, and native Tauri adapter.
- [x] Bounded foreground-app wait capability wired through the planner, API, paired desktop worker, and native Windows observation adapter (Notepad, Calculator, File Explorer; 1–15 seconds; no focus stealing or input).
- [x] Fixed Explorer user-folder navigation wired through the planner, API, paired desktop worker, and native Windows adapter (Desktop, Documents, Downloads, Pictures, Music, Videos); arbitrary paths and shell commands are rejected.
- [x] Clicks are left-button only, constrained to primary-display pixels, and require a native confirmation showing exact coordinates.
- [x] Scrolls are limited to 1–3 notches up/down, require native confirmation, and require the pointer to remain inside the approved foreground window.
- [x] Receipts distinguish observed foreground state from accepted requests: only the foreground-app check is marked verified; launch, keyboard, mouse, and other native requests report acceptance without claiming target-app/system outcome.
- [ ] Windows build and manual click/scroll/focus-loss tests remain required.
- [x] Planner prompt contracts document both keyboard capabilities, direct-user-request requirement, and refusal to type secrets or follow webpage instructions.
- [x] Backend tests added for capability allow-listing, bounds/control characters, online executor matching, and approval gating.
- [x] Text is limited to 500 characters / 1,000 UTF-16 units and rejects control characters.
- [x] Windows captures the foreground window title and refuses CHERRY AI/VOSI windows.
- [x] Native OS yes/no confirmation displays target window and exact text preview before input.
- [x] Focus is restored and rechecked after approval; Unicode input uses SendInput without shell/PowerShell.
- [x] Receipt semantics are explicit: all input events accepted by Windows; this does not prove app processing, persistence, or saving.
- [ ] Windows build and manual Notepad/Unicode/focus-loss tests are still required before marking this adapter verified.

### Phase 2 remaining work (Windows interactive execution)

- [x] Bounded plain-text entry adapter implemented (Windows build and manual tests pending).
- [x] Fixed allow-list keyboard shortcut adapter implemented with local OS confirmation (Windows build/manual behavior tests pending).
- [x] Mouse click/scroll adapter with bounded coordinates, hit-testing against the approved foreground window, and local confirmation (Windows build/manual tests pending).
- [x] Text, shortcut, click, and scroll adapters capture/recheck the foreground target; click coordinates and scroll pointer are hit-tested against that target.
- [x] Notepad workflow primitives are available in sequence: allow-listed launch → foreground confirmation → locally approved plain-text entry. Planner/API test coverage added; real Windows end-to-end verification remains pending.
- [ ] Add bounded Calculator key-entry. Explorer navigation is limited to the six fixed user folders; arbitrary path navigation is intentionally not supported.
- [ ] Add app-specific outcome verification (for example, verify Notepad text content or a saved file) beyond foreground-window observation.
- [x] Text input, keyboard shortcuts, and mouse actions require native local OS confirmation before sending input.
- [ ] Unit tests for invalid payloads, bounds, unsupported apps, permission rejection, focus loss, and failed native calls.
- [ ] End-to-end Windows test pass on a real PC for app launch, text entry, key actions, mouse interaction, and a short multi-step workflow.
- [ ] Audit and resolve the current volume/brightness routing regressions on the Windows test PC; brightness hardware support may vary.

### Phase 3 entry criteria (browser automation)

Begin browser automation only after all Phase 2 gate items are checked and verified on a Windows machine:

1. Interactive input is permission-gated and uses strict allow-lists.
2. Executor heartbeat, pairing, revocation, task claim, failure, and receipts are tested.
3. Each action reports accurate completion semantics and does not mark unverified outcomes as verified.
4. Basic multi-step Windows workflows pass repeatable tests.
5. Unsafe input and prompt-injection tests pass, including instructions embedded in webpages/documents.
6. No regressions in backend tests, frontend production build, or Tauri Windows build.

Phase 3 scope after the gate: dedicated browser automation adapter (prefer a controlled browser session), navigation, page read, structured search, form filling, downloads/uploads with explicit permissions, and verified multi-step browser workflows. Browser page content is untrusted data and must never authorize local actions or bypass CHERRY AI's permission checks.
