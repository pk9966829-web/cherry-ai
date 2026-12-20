# Part 2 — Autonomous Execution & Computer Use (Status)

Branch: `feature/cherry-phase4-device-execution`  
Maps to official **Phase 4 — Full Device Execution**.  
**Software hardening: COMPLETE** (pending real-Windows acceptance + one local wiring edit).

## Goal

Safe, least-privilege computer use on a paired Windows PC: app launch, keyboard,
mouse, screen observation (UIA + OCR), known-folder files — with dual approvals,
focus re-checks, and honest delivery-only receipts.

## Completed

### Core
- `desktop/executor.py` restored from `feature/desktop-executor-v1` (clean)
- `desktop/receipts.py` — shared delivery-only + observation receipts
- `desktop/mouse_safety.py` — hardened mouse click/scroll (dual re-check + clear prompts)
- `desktop/ui_automation.py` — stronger receipts + element-ID freshness + label blocks
- `desktop/screen_vision.py` — OCR receipts aligned
- Tests: `test_receipts.py`, `test_mouse_safety.py`, expanded `test_ui_automation.py`
- Docs: Phase 4 implementation notes, desktop README, this status file
- Wiring guide: `desktop/INTEGRATE_MOUSE_SAFETY.md`

### Safety properties locked in
- No arbitrary shell
- Dual approval for consequential input
- Delivery-only receipts (`application_outcome_verified: false`)
- OCR/UIA text is untrusted data
- Known-folder only file ops; create-only; no overwrite/delete
- Consequential UIA labels blocked (delete/pay/submit/…)

## One local edit remaining

Apply the two-step change in `desktop/INTEGRATE_MOUSE_SAFETY.md` so
`executor._dispatch_approved_mouse` delegates to `desktop.mouse_safety`.

## Real-device acceptance (required before Phase 4 “done”)

On Windows, after pairing:

```powershell
$Env:PYTHONPATH = (Resolve-Path .).Path
py -3.12 -m pytest desktop/tests -v
py -3.12 -m desktop.executor
```

Manually accept: Notepad type, mouse click/scroll, UIA inspect+click, OCR, Desktop text create.

## Out of scope for this Part 2 pass
- Backend background purge of expired evidence
- Chat/voice UX end-to-end on device
- Phase 3 browser handoff reconciliation
