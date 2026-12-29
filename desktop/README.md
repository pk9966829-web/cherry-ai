# CHERRY AI Windows Desktop Executor

This adapter runs as a separate, permission-scoped process on the Windows PC.
It receives only the desktop capabilities listed in `SUPPORTED_CAPABILITIES` and never sends model-generated text to a shell.

## Requirements

- Windows 10 or 11.
- Python 3.12 recommended.
- The CHERRY AI backend running and reachable from this PC.
- An administrator token for the one-time initial pairing.
- Windows Credential Manager (provided by the Windows `keyring` backend).

## Install

Run these commands from the repository root, not from the `desktop` directory:

```powershell
py -3.12 -m pip install -r desktop/requirements.txt
```

The backend environment has its own requirements. Install those using the repository's normal backend setup instructions.

## Start the backend

In a separate PowerShell terminal, from the repository root:

```powershell
$secureToken = Read-Host "Enter VOSI_AGENT_TOKEN" -AsSecureString
$Env:VOSI_AGENT_TOKEN = [System.Net.NetworkCredential]::new("", $secureToken).Password
py -3.12 -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Keep this terminal running. The executor runs in a different terminal, so it will prompt for the admin token during first pairing unless you set `VOSI_AGENT_TOKEN` in that executor terminal too.

For a loopback-only development backend, the default URL is `http://127.0.0.1:8000`. Set `CHERRY_BACKEND_URL` to an HTTPS URL when using a remote backend.

## Pair this Windows PC once

Open a second PowerShell terminal at the repository root:

```powershell
$Env:PYTHONPATH = (Resolve-Path .).Path
py -3.12 -m desktop.executor --pair
```

Enter the administrator token when prompted. It is used only to create the five-minute, single-use pairing code. The executor exchanges that code for a device-specific token and stores the device ID and token in Windows Credential Manager.

The admin token is not written to disk and is not used for normal task polling. The executor does not automatically re-pair a revoked device. The Windows CHERRY AI WebView is status/disconnect-only: it does not pair, claim tasks, execute actions or submit receipts. Use the signed CLI executor until the native in-app bridge is implemented.

## Run

From the repository root:

```powershell
$Env:PYTHONPATH = (Resolve-Path .).Path
py -3.12 -m desktop.executor
```

Stop with `Ctrl+C`.

## Live observe-act loop

The live loop is documented in `docs/SKYDIVE_LIVE_LOOP.md`. Preview mode captures consented frames and gates planner steps; it does not post mouse or keyboard input. Any future drive sink must call this executor.

```powershell
$Env:PYTHONPATH = (Resolve-Path .).Path
py -3.12 -m desktop.live_loop --consent --seconds 5
```

Optional one-shot health check and task poll:

```powershell
py -3.12 -m desktop.executor --once
```

Optional backend override:

```powershell
$Env:CHERRY_BACKEND_URL = "https://your-backend.example"
py -3.12 -m desktop.executor
```

## Current capability scope

| Capability | Implementation | Verification |
| --- | --- | --- |
| `device.app.launch` | Opens a fixed safe application alias using the existing local command router. | Checks for the expected process. Folder aliases without a unique process are not marked verified. |
| `device.browser.open_url` | Opens a validated HTTPS URL in the default browser. | Checks browser process command-line evidence for the URL or host. If unavailable, reports unverified. |
| `device.volume.set` | Sets volume through the existing allow-listed command router. | Reads volume back through WinMM and compares with the requested level. |
| `device.volume.action` | Supports volume up/down through the existing router. | Checks the volume delta. Mute/unmute are rejected before dispatch because the router exposes no mute-state readback. |

Keyboard injection, system power actions, alarms, timers, and settings shortcuts are deliberately not advertised by this first executor version. Add them only after their approval and verification requirements are implemented.

## API contract

The executor uses the existing backend routes:

- `POST /agent/devices/pairing` — admin bearer token; requests a short-lived pairing code.
- `POST /agent/devices/pair` — exchanges the one-time pairing code for device-specific credentials.
- `POST /agent/devices/{device_id}/heartbeat` — device bearer token.
- `GET /agent/tasks/available` — device bearer token.
- `POST /agent/tasks/{task_id}/claim` — device bearer token; returns the complete claimed step.
- `POST /agent/tasks/{task_id}/steps/{step_id}/result` — device bearer token; submits success, verification, receipt, error and retryability.

The claim endpoint is task-scoped; it does not take a step ID in the URL. The executor uses the `step` returned by that endpoint and does not make an extra admin-only task-detail request.

The backend marks a step completed only when `success`, `verified` and a non-empty receipt are all present. A dispatched operation without independent verification is not reported as completed.

## Security notes

- No arbitrary shell or PowerShell command execution is exposed.
- App names are checked against a small local allow-list.
- Browser URLs must use HTTPS and cannot contain embedded credentials.
- Device credentials are stored only through the Windows Credential Manager keyring backend; there is no plaintext-file fallback.
- The administrator token is used only for initial pairing.
- A revoked/invalid device token stops the executor. Re-pair only after an administrator reviews the device.
- A paired device in the same account can cancel its own tasks; the desktop executor polls account-scoped liveness during long text entry and stops between bounded input batches. Other individual Windows calls are atomic and may finish before cancellation takes effect, but no later task steps are dispatched.
- This first version is intended for a single-user local development backend. Account-linked multi-tenant pairing must be completed before production deployment.

## Tests

From the repository root:

```powershell
$Env:PYTHONPATH = (Resolve-Path .).Path
py -3.12 -m pip install -r desktop/requirements.txt
py -3.12 -m pytest desktop/tests -v
```

The automated tests mock HTTP and Windows process/volume APIs. They do not replace the real Windows smoke test. Start with a Notepad task and confirm that the backend receives a receipt with `verified: true` before enabling additional actions.
