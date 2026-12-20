# Part 2 — Autonomous Execution & Computer Use

## STATUS: ADVANCED LAYER DELIVERED

Branch: `feature/cherry-phase4-device-execution`

### Core (complete)
- `run_executor` entry with hardened mouse + keyboard
- Dual approval, delivery-only receipts, known-folder files
- UIA + OCR observation with safety filters

### Advanced layer (complete)
| Module | Capability |
|--------|------------|
| `focus_guard.py` | DPI-aware foreground identity + focus restore |
| `hybrid_target.py` | UIA+OCR target ranking (propose, don’t authorize) |
| `action_verify.py` | Text/control presence + perceptual hash change |
| `action_sequence.py` | Bounded multi-step plans (plan only) |

Architecture doc: `docs/PART2-ADVANCED-COMPUTER-USE.md`

### Control loop
Observe → Rank → Approve → Act → Verify (honest receipts)

### Run
```powershell
$Env:PYTHONPATH = (Resolve-Path .).Path
py -3.12 -m desktop.run_executor
py -3.12 -m pytest desktop/tests -v
```

### Safety unchanged
No arbitrary shell. No auto-click without native consent. OCR/UIA text is untrusted.
