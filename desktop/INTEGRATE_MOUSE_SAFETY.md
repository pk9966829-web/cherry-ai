# Integrate `desktop.mouse_safety` into the executor

The hardened mouse path lives in `desktop/mouse_safety.py`.
Wire it into `desktop/executor.py` with the two edits below.

## 1. Add the import (near the other desktop/backend imports)

After:

```python
from backend.local_command import APP_ALIASES, route_local_command  # noqa: E402
```

Add:

```python
from desktop.mouse_safety import dispatch_approved_mouse as _mouse_dispatch  # noqa: E402
```

## 2. Replace `_dispatch_approved_mouse`

Find the `@staticmethod` method `_dispatch_approved_mouse` (several hundred lines)
and replace the **entire** method with:

```python
    @staticmethod
    def _dispatch_approved_mouse(kind: str, x: int, y: int, value: int | str) -> dict[str, Any]:
        """Dispatch one bounded mouse action after target-bound Windows consent.

        Delegates to desktop.mouse_safety for the hardened dual-recheck sequence
        and delivery-only receipt. Maps MouseSafetyError to UnsupportedCapability
        so the existing claim/result path stays unchanged.
        """
        from desktop.mouse_safety import MouseSafetyError

        try:
            return _mouse_dispatch(kind, x, y, value)
        except MouseSafetyError as exc:
            raise UnsupportedCapability(str(exc)) from exc
```

Leave `_dispatch_approved_keyboard` and everything else unchanged.

## 3. Verify

```powershell
$Env:PYTHONPATH = (Resolve-Path .).Path
py -3.12 -m pytest desktop/tests -v
```

On a real Windows PC, run a mouse click/scroll task and confirm the native
prompt text mentions that the application outcome is not verified.
