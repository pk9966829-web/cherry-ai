"""Apply Phase B observe-after-act hooks onto DesktopExecutor at import time.

Prefer the inlined wiring in desktop.executor. This helper is a fallback for
tests that need the _verify routing without a full executor rebuild.
"""
from __future__ import annotations

def apply(executor_module) -> bool:
    DesktopExecutor = getattr(executor_module, "DesktopExecutor", None)
    if DesktopExecutor is None:
        return False
    if getattr(DesktopExecutor, "_phase_b_observe_hooks", False):
        return True
    from desktop.observe_after_act import (
        INPUT_KINDS_REQUIRING_OBSERVE,
        verify_post_input_outcome,
    )
    original_verify = DesktopExecutor._verify

    def _verify(self, specification, before_volume=None, local_result=None):
        kind = specification.get("kind") if isinstance(specification, dict) else None
        if kind in INPUT_KINDS_REQUIRING_OBSERVE:
            baseline = None
            screen_change = None
            if isinstance(local_result, dict):
                baseline = local_result.get("_pre_input_baseline")
                screen_change = local_result.get("_screen_change_result")
            return verify_post_input_outcome(
                baseline, local_result, kind=str(kind), screen_change_result=screen_change
            )
        return original_verify(self, specification, before_volume, local_result)

    DesktopExecutor._verify = _verify
    DesktopExecutor._phase_b_observe_hooks = True
    return True
