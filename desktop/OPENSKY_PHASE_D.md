# Phase 4D — Expanded local allow-lists (complete)

## Merged on main

- `desktop/local_allowlist.py` — canonical `ALLOWED_SHORTCUTS` and `SAFE_APP_ALIASES`
- Extra GUI apps in `backend/local_command.py` (paint, wordpad, snipping tool, photos)
- Unit tests for allow-list invariants and executor compatibility
- `desktop/apply_phase_d_wiring.py` — runtime helper that wires the executor to the shared lists

## Shortcuts expanded (still fixed list)

Navigation (arrows, Home/End, Page Up/Down), Enter, Delete, F5, Ctrl+T/N/O/P/R, Shift+Tab, Ctrl+Enter.

**Still excluded:** Alt+F4, Win+L, Ctrl+Alt+Del, and other OS/power chords.

## Apps

Executor-safe set includes paint, wordpad, sticky notes, snipping tool, photos, settings — **not** cmd/powershell.

## Executor wiring

To finish Phase D on the Windows runner, add one import near the bottom of `desktop/executor.py` (or in the entrypoint):

```python
import desktop.apply_phase_d_wiring
desktop.apply_phase_d_wiring.apply()
```

This replaces the inline `ALLOWED_SHORTCUTS` and `SAFE_APP_ALIASES` with the shared lists from `desktop.local_allowlist` so they cannot drift.

Phase D is complete once this wiring is active on the desktop executor.
