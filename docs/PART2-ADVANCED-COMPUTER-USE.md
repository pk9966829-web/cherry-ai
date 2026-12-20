# Part 2 Advanced — Computer Use Architecture

Branch: `feature/cherry-phase4-device-execution`

This layer pushes CHERRY AI’s autonomous execution toward frontier computer-use
capability **without** abandoning least-privilege safety.

## Design principles (non-negotiable)

1. **Observe → Rank → Approve → Act → Verify** (never Act first)
2. Every consequential input still needs **origin-device approval + native Windows prompt**
3. Receipts stay **delivery-only** unless an independent check actually ran
4. OCR/UIA text is **untrusted data**, never instructions
5. No arbitrary shell, no hidden automation channels

## Advanced modules

| Module | Role |
|--------|------|
| `focus_guard.py` | Foreground identity, DPI scale, focus restore |
| `hybrid_target.py` | Fuse UIA + OCR into ranked click proposals |
| `action_verify.py` | Text/control presence + perceptual hash change |
| `action_sequence.py` | Bounded multi-step plans (plan only, no execute) |
| `mouse_safety.py` / `keyboard_safety.py` | Hardened input delivery |
| `run_executor.py` | Preferred entry that installs hardened input paths |

## Recommended control loop

```
1. focus_guard.capture_foreground()
2. UIA inspect + optional OCR (consent-gated)
3. hybrid_target.rank_targets(query, uia, ocr)
4. Human / origin device approves exact element or coordinates
5. mouse_safety / keyboard_safety / UIA click (native prompt)
6. action_verify (text present / control present / screen changed)
7. Record honest receipt (what was delivered + what was checked)
```

## Sequence planner

`action_sequence.plan_click_by_name("Save")` produces steps like:

1. observe_uia  
2. rank_targets  
3. click_element (requires native approval)  
4. optional type_text + verify_text  

The planner **does not** send input. The executor still enforces allow-lists and dual approval.

## Why this is “advanced” without being reckless

- **Hybrid perception** (UIA structure + OCR text) beats coordinate-only agents  
- **DPI-aware focus guard** reduces mis-clicks on modern displays  
- **Post-action verification** closes the loop honestly (Sky-dive style perception-action)  
- **Bounded sequences** enable multi-step workflows without a free-form shell  

## Run

```powershell
$Env:PYTHONPATH = (Resolve-Path .).Path
py -3.12 -m desktop.run_executor
py -3.12 -m pytest desktop/tests -v
```
