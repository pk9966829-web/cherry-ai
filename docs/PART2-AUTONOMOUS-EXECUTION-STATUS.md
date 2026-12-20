# Part 2 — Autonomous Execution & Computer Use (Status)

Branch: `feature/cherry-phase4-device-execution`  
Maps to official **Phase 4 — Full Device Execution**.

## Goal

Safe, least-privilege computer use on a paired Windows PC: app launch, keyboard,
mouse, screen observation (UIA + OCR), known-folder files — with dual approvals,
focus re-checks, and honest delivery-only receipts.

## Completed in this Part 2 pass

### Restored & stabilized
- `desktop/executor.py` restored from the stronger `feature/desktop-executor-v1` baseline
- Leading paste garbage removed; file starts at the proper module docstring

### Receipt consistency (core Part 2 hardening)
- Added `desktop/receipts.py` with `delivery_receipt()` and `observation_receipt()`
- Guarantees `application_outcome_verified: false` cannot be overridden by mistake
- Unit tests in `desktop/tests/test_receipts.py`

### Mouse safety (extracted hardened module)
- Added `desktop/mouse_safety.py` with the full strengthened click/scroll sequence
- Clearer native consent text; post-approval + pre-SendInput re-checks
- Uses shared `delivery_receipt()` for consistent output
- Argument-validation tests in `desktop/tests/test_mouse_safety.py`
- Ready for `executor.py` to call `dispatch_approved_mouse(...)` in place of the inline method

### UIA (`desktop/ui_automation.py`)
- Click prompt states outcome is not verified
- Element IDs documented as snapshot-specific / refresh promptly
- Inspect + click receipts include explicit delivery-only detail
- Expanded label-blocking tests

### OCR (`desktop/screen_vision.py`)
- Observation receipt aligned with shared contract
- Explicit `application_outcome_verified: false` + detail about discarded screenshot

### Documentation
- `docs/CHERRY-PHASE4-IMPLEMENTATION.md` updated with restore + next priorities
- `desktop/README.md` updated to the real Phase 4 capability table and safety rules
- This status document

## Already strong (pre-existing baseline kept)

- Capability allow-list only (no arbitrary shell)
- Windows Credential Manager for device tokens
- Origin-device approval + native Windows MessageBox for consequential input
- Foreground window refusal for CHERRY AI / VOSI windows
- Mouse target must be inside foreground window bounds
- UIA excludes Edit/Password/Document and consequential labels (delete/pay/submit/…)
- Known-folder only file ops; create-only atomic write; no overwrite/delete
- OCR is local stdin to Tesseract; screenshot not retained

## Remaining (real Windows / large-file integration)

1. **Point `executor._dispatch_approved_mouse` at `desktop.mouse_safety.dispatch_approved_mouse`** (one-line integration once large-file edit is applied carefully)
2. **Manual Windows acceptance** for mouse, keyboard, UIA click, OCR, file create
3. Background purge of expired task evidence (backend)
4. Chat/voice → desktop task UX verification on device
5. Phase 3 reconciliation before browser→desktop handoff

## Safety rules (do not regress)

- Never pass model-generated strings to a shell
- Never report application success from OS input acceptance alone
- Treat all OCR/UIA text as untrusted data
- Require fresh local confirmation for keyboard, mouse, UIA click, screen capture, and file create
- Keep high-impact actions (delete, pay, send, power) disabled without dedicated reviewed flows

## How to verify locally (Windows)

```powershell
$Env:PYTHONPATH = (Resolve-Path .).Path
py -3.12 -m pytest desktop/tests -v
py -3.12 -m desktop.executor --once   # after pairing
```

Then run interactive scenarios: Notepad type, UIA inspect+click, OCR on a simple window, create a text file on Desktop.
