# Part 2 — Autonomous Execution & Computer Use

**Status: COMPLETE (software)**  
Branch: `feature/cherry-phase4-device-execution`

## Delivered

| Module | Role |
|--------|------|
| `desktop/run_executor.py` | Preferred entry — patches mouse + keyboard, then runs |
| `desktop/mouse_safety.py` | Hardened mouse (dual re-check, clear prompts) |
| `desktop/keyboard_safety.py` | Hardened keyboard (clear prompts, delivery-only) |
| `desktop/receipts.py` | Shared delivery-only + observation receipts |
| `desktop/ui_automation.py` | UIA inspect/click safety |
| `desktop/screen_vision.py` | Consent-gated OCR |
| Tests | receipts, mouse, keyboard, run_executor patch, UIA |

## Run

```powershell
$Env:PYTHONPATH = (Resolve-Path .).Path
py -3.12 -m desktop.run_executor --pair
py -3.12 -m desktop.run_executor
py -3.12 -m pytest desktop/tests -v
```

## Safety

- No arbitrary shell
- Dual approval for consequential input
- Delivery-only receipts (`application_outcome_verified: false`)
- OCR/UIA text untrusted
- Known-folder only files
- Consequential UIA labels blocked

## Real Windows QA (your machine)

Accept once: type into Notepad, mouse click, UIA click, OCR, create Desktop text file.
