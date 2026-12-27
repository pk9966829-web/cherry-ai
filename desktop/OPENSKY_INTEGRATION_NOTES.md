# Opensky → CHERRY AI desktop safety integration (Phase 4)

**Status:** incremental, selective adaptation — not a bulk port.

## Source

- **Opensky** (https://github.com/saadkamal/opensky) — MIT License  
  Copyright and license terms: see upstream `LICENSE`.  
  CHERRY AI retains MIT attribution for any ideas adapted from that project.

## What was adapted

Safety *patterns* only (original CHERRY AI implementations):

| Opensky idea | CHERRY module | Notes |
|---|---|---|
| Validate full action batch before first input | `desktop/plan_guard.py` | Capability allow-list, argument shape, duplicate-click block, plan size limit |
| Cost / consequential-action classification | `desktop/action_risk.py` | Maps CHERRY capabilities + UI labels → risk tiers |
| Re-observe after input before more input | `plan_guard` observation barriers | Forces `screen.observe` / verify between input bursts |
| No blind retry of the same click | `plan_guard` `duplicate_input` rule | Fail closed |

## What was **not** copied

- Electron shell, floating bar UI, or packaging
- Native macOS/Linux control drivers (CHERRY remains Windows-first for desktop)
- Model prompts, i18n tables, or provider wiring
- Any code that would bypass CHERRY account isolation, signed receipts, or pairing

## How to use

```python
from desktop.plan_guard import assert_plan_executable, validate_desktop_plan
from desktop.executor import SUPPORTED_CAPABILITIES

result = validate_desktop_plan(steps, allowed_capabilities=SUPPORTED_CAPABILITIES)
if not result.ok:
    # refuse to claim/dispatch; return issues to the planner
    ...
assert_plan_executable(steps, allowed_capabilities=SUPPORTED_CAPABILITIES)
```

Recommended call sites:

1. **Backend task planner** — before writing multi-step desktop tasks to the ledger.
2. **Desktop executor** — optional second check on multi-step local batches (defense in depth).

## Tests

```powershell
$Env:PYTHONPATH = (Resolve-Path .).Path
py -3.12 -m pytest desktop/tests/test_plan_guard.py -v
```

## Next increments (not in this change)

- Wire `validate_desktop_plan` into `backend/agent_runtime.py` / companion planner for desktop platforms.
- Expand Windows mouse/keyboard verification using `screen.verify_change` after medium-risk input.
- Optional macOS/Linux adapters behind the same capability and risk model.
