# Phase 4D — Expanded local allow-lists

## Merged

- `desktop/local_allowlist.py` — canonical `ALLOWED_SHORTCUTS` and `SAFE_APP_ALIASES`
- Extra GUI apps in `backend/local_command.py` (paint, wordpad, snipping tool, photos)
- Unit tests for allow-list invariants and executor compatibility

## Shortcuts expanded (still fixed list)

Navigation (arrows, Home/End, Page Up/Down), Enter, Delete, F5, Ctrl+T/N/O/P/R, Shift+Tab, Ctrl+Enter.

**Still excluded:** Alt+F4, Win+L, Ctrl+Alt+Del, and other OS/power chords.

## Apps

Executor-safe set includes paint, wordpad, sticky notes, snipping tool, photos, settings — **not** cmd/powershell.

## Executor wiring (required once)

In `desktop/executor.py`:

```python
from desktop.local_allowlist import ALLOWED_SHORTCUTS as _LA_SHORTCUTS, SAFE_APP_ALIASES as _LA_APPS

ALLOWED_SHORTCUTS = dict(_LA_SHORTCUTS)
SAFE_APP_ALIASES = frozenset(_LA_APPS)
```

Replace the previous inline dict/set literals so the lists cannot drift.
