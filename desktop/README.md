# CHERRY AI Windows Desktop Executor

This adapter runs as a separate, permission-scoped process on the Windows PC.
It receives only the desktop capabilities listed in `SUPPORTED_CAPABILITIES` and never sends model-generated text to a shell.

**Preferred entry (Part 2):** `python -m desktop.run_executor` — applies the hardened mouse path (dual focus/bounds re-check + delivery-only receipts) before starting.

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

## Start the backend

In a separate PowerShell terminal, from the repository root:

```powershell
$secureToken = Read-Host "Enter VOSI_AGENT_TOKEN" -AsSecureString
$Env:VOSI_AGENT_TOKEN = [System.Net.NetworkCredential]::new("", $secureToken).Password
py -3.12 -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

## Pair this Windows PC once

```powershell
$Env:PYTHONPATH = (Resolve-Path .).Path
py -3.12 -m desktop.run_executor --pair
```

Enter the administrator token when prompted. Device credentials are stored only in Windows Credential Manager.

## Run (preferred)

```powershell
$Env:PYTHONPATH = (Resolve-Path .).Path
py -3.12 -m desktop.run_executor
```

Stop with `Ctrl+C`.

One-shot health check:

```powershell
py -3.12 -m desktop.run_executor --once
```

Classic entry (still supported): `python -m desktop.executor`

## Current capability scope (Phase 4)

| Capability | Implementation | Verification / receipt |
| --- | --- | --- |
| `device.app.launch` | Fixed safe application alias | Process presence where possible |
| `device.browser.open_url` | Validated HTTPS URL | Browser process evidence when available |
| `device.volume.set` / `action` | Allow-listed volume control | Volume readback where supported |
| `device.keyboard.shortcut` / `type_text` | Allow-list + native consent | Delivery-only receipt |
| `device.mouse.click` / `scroll` | Foreground bounds + native consent + dual re-check | Delivery-only receipt (`mouse_safety`) |
| `screen.observe` / `capture_ocr` / `inspect_elements` | Consent-gated observation | Observation receipt; untrusted data |
| `device.ui.click_element` | Dual approval + live re-ID | Delivery-only receipt |
| `device.files.*` | Known folders only | Bounded, approval-gated receipts |

**Rule:** Interactive input receipts confirm OS delivery only — never application outcome.

Helpers: `desktop/receipts.py`, `desktop/mouse_safety.py`, `desktop/ui_automation.py`, `desktop/screen_vision.py`, `desktop/file_access.py`.

## Security notes

- No arbitrary shell execution.
- Mouse targets must be inside the foreground window; focus is re-checked after approval and before SendInput.
- Keyboard/mouse/UIA require a native Windows confirmation dialog.
- OCR screenshots are never retained; only bounded text is returned.
- Observed UI/OCR text is untrusted and must not authorize further actions by itself.

## Tests

```powershell
$Env:PYTHONPATH = (Resolve-Path .).Path
py -3.12 -m pytest desktop/tests -v
```

Manual Windows acceptance is still required before marking Phase 4 complete.
