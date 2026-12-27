# Phase 4D — Expanded local allow-lists

## Added

- `desktop/local_allowlist.py` — canonical `ALLOWED_SHORTCUTS` and `SAFE_APP_ALIASES`
- Extra GUI apps in `backend/local_command.py` (paint, wordpad, snipping tool, photos)
- Unit tests for allow-list invariants

## Shortcuts expanded (still fixed list)

Navigation (arrows, Home/End, Page Up/Down), Enter, Delete, F5, Ctrl+T/N/O/P/R, Shift+Tab, Ctrl+Enter.

**Still excluded:** Alt+F4, Win+L, Ctrl+Alt+Del, and other OS/power chords.

## Apps

Executor-safe set includes paint, wordpad, sticky notes, snipping tool, photos, settings — **not** cmd/powershell.

## Follow-up

Point `desktop/executor.py` `ALLOWED_SHORTCUTS` / `SAFE_APP_ALIASES` at this module to avoid drift.
