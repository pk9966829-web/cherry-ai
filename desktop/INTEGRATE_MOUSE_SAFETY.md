# Hardened input path (Part 2) — already integrated

**You do not need to edit `executor.py` manually.**

Use the preferred entry point, which applies both patches at startup:

```powershell
$Env:PYTHONPATH = (Resolve-Path .).Path
py -3.12 -m desktop.run_executor --pair
py -3.12 -m desktop.run_executor
```

## What `run_executor` does

1. Replaces `DesktopExecutor._dispatch_approved_mouse` with `desktop.mouse_safety.dispatch_approved_mouse`
2. Replaces `DesktopExecutor._dispatch_approved_keyboard` with `desktop.keyboard_safety.dispatch_approved_keyboard`
3. Forwards CLI args (`--pair`, `--once`, `--base-url`) to the normal executor `main()`

## Modules

| Module | Responsibility |
|--------|----------------|
| `desktop/mouse_safety.py` | Mouse click/scroll, dual focus/bounds re-check, delivery-only receipt |
| `desktop/keyboard_safety.py` | Shortcuts + plain text, focus re-check, delivery-only receipt |
| `desktop/receipts.py` | Shared receipt helpers |
| `desktop/run_executor.py` | Entry point that installs the patches |

## Verify

```powershell
py -3.12 -m pytest desktop/tests -v
```
