# Phase 4B — Observe after act

## Merged behavior

- `desktop/observe_after_act.py` — classify input delivery vs application outcome
- `desktop/tests/test_observe_after_act.py` — 9 unit tests

## Executor wiring

`desktop/executor.py` is updated on this branch to:

1. Import `INPUT_KINDS_REQUIRING_OBSERVE`, `capture_pre_input_baseline`, `verify_post_input_outcome`
2. Capture a pre-input baseline before mouse/keyboard/UI dispatch
3. Attach `local_result["_pre_input_baseline"]` before `_verify`
4. In `_verify`, route input kinds through `verify_post_input_outcome`

Rules:

- Delivery success never sets `verified=True` alone
- `recommend_observe=True` when outcome is unknown
- Screen-change evidence is the only path to `application_outcome_verified=True` for these kinds
