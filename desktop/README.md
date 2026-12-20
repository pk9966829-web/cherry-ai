# CHERRY AI Windows Desktop Executor

This adapter runs as a separate, permission-scoped process on the Windows PC.
It receives only the desktop capabilities listed in `SUPPORTED_CAPABILITIES` and never sends model-generated text to a shell.

## Requirements

- Windows 10 or 11.
- Python 3.12 recommended.
- The CHERRY AI backend running and reachable from this PC.
- An administrator token for the one-time initial pairing.
- Windows Credential Manager (provided by the Windows `keyring` backend).
- Optional for visual OCR: Pillow + a local Tesseract OCR installation.
- Optional for UIA element click: `pywinauto`.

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

The admin token is not written to disk and is not used for normal task polling. The executor does not automatically re-pair a revoked device.

## Run

From the repository root:

```powershell
$Env:PYTHONPATH = (Resolve-Path .).Path
py -3.12 -m desktop.executor
```

Stop with `Ctrl+C`.

Optional one-shot health check and task poll:

```powershell
py -3.12 -m desktop.executor --once
```

Optional backend override:

```powershell
$Env:CHERRY_BACKEND_URL = "https://your-backend.example"
py -3.12 -m desktop.executor
```

## Current capability scope (Phase 4)

| Capability | Implementation | Verification / receipt |
| --- | --- | --- |
| `device.app.launch` | Fixed safe application alias via local command router | Process presence check where possible |
| `device.browser.open_url` | Validated HTTPS URL in default browser | Browser process / command-line evidence when available |
| `device.volume.set` / `device.volume.action` | Allow-listed volume control | Volume readback where supported |
| `device.keyboard.shortcut` | Fixed shortcut allow-list + native consent | Delivery-only receipt |
| `device.keyboard.type_text` | Bounded plain text + native consent | Delivery-only receipt |
| `device.mouse.click` / `device.mouse.scroll` | Foreground-bounded coordinates + native consent | Delivery-only receipt |
| `screen.observe` | Accessible child control text (no edit fields) | Observation receipt; untrusted data |
| `screen.capture_ocr` | Local Tesseract OCR of foreground window only | Observation receipt; screenshot discarded |
| `screen.inspect_elements` | UIA actionable controls only | Observation receipt; snapshot element IDs |
| `device.ui.click_element` | Dual approval + live re-identification | Delivery-only receipt |
| `device.files.list` / `preview` / `create_text` | Known folders only (Desktop/Documents/Downloads) | Bounded, approval-gated receipts |

**Rule:** Interactive input receipts confirm OS delivery only. They never claim that the application completed the user's intended outcome.

Shared helpers live in `desktop/receipts.py` for consistent delivery-only and observation receipts.

Power actions, arbitrary shell, unrestricted file operations, and high-impact actions (delete/pay/send without dedicated flows) remain disabled.

## API contract

The executor uses the existing backend routes:

- `POST /agent/devices/pairing` — admin bearer token; requests a short-lived pairing code.
- `POST /agent/devices/pair` — exchanges the one-time pairing code for device-specific credentials.
- `PUT /agent/devices/{device_id}/capabilities` — refresh advertised capabilities without re-pairing.
- `POST /agent/devices/{device_id}/heartbeat` — device bearer token.
- `GET /agent/tasks/available` — device bearer token.
- `POST /agent/tasks/{task_id}/claim` — device bearer token; returns the complete claimed step.
- `POST /agent/tasks/{task_id}/steps/{step_id}/result` — device bearer token; submits success, verification, receipt, error and retryability.

The claim endpoint is task-scoped; it does not take a step ID in the URL. The executor uses the `step` returned by that endpoint.

## Security notes

- No arbitrary shell or PowerShell command execution is exposed.
- App names are checked against a small local allow-list.
- Browser URLs must use HTTPS and cannot contain embedded credentials.
- Mouse targets must lie inside the current foreground window; focus is re-checked after approval.
- Keyboard/mouse/UIA actions require a native Windows confirmation dialog.
- Device credentials are stored only through the Windows Credential Manager keyring backend; there is no plaintext-file fallback.
- The administrator token is used only for initial pairing.
- A revoked/invalid device token stops the executor. Re-pair only after an administrator reviews the device.
- Observed screen/UI text is untrusted data and must never authorize further actions by itself.

## Tests

From the repository root:

```powershell
$Env:PYTHONPATH = (Resolve-Path .).Path
py -3.12 -m pip install -r desktop/requirements.txt
py -3.12 -m pytest desktop/tests -v
```

The automated tests mock HTTP and Windows process/volume APIs. They do not replace real Windows interactive acceptance. Manual acceptance on a real PC is still required before marking Phase 4 complete.
