"""Phase C: stronger post-input verification using screen-change evidence.

After medium-risk desktop input, CHERRY AI should prefer an independent
screen-change check before claiming success. This module:

- Builds a pre-input screen baseline when a full observation is available
- Compares a post-input observation against that baseline
- Returns a result compatible with ``observe_after_act.verify_post_input_outcome``

It never authorizes execution. Capture failures fail closed (unverified).
"""
from __future__ import annotations

from typing import Any, Callable

from desktop.observe_after_act import INPUT_KINDS_REQUIRING_OBSERVE, verify_post_input_outcome

ObservationCapture = Callable[[], dict[str, Any]]


def try_build_change_baseline(observation: dict[str, Any] | None) -> dict[str, Any] | None:
    """Create an ephemeral screen-change baseline; None if observation is unsuitable."""
    if not isinstance(observation, dict):
        return None
    try:
        from desktop.screen_verification import build_screen_change_baseline

        return build_screen_change_baseline(observation)
    except Exception:
        return None


def try_verify_screen_change(
    baseline: dict[str, Any] | None,
    observation: dict[str, Any] | None,
    *,
    minimum_change_score: int = 10,
) -> dict[str, Any] | None:
    """Run screen-change verification; return None if inputs are insufficient."""
    if baseline is None or not isinstance(observation, dict):
        return None
    try:
        from desktop.screen_verification import verify_screen_context_change

        return verify_screen_context_change(
            baseline,
            observation,
            minimum_change_score=minimum_change_score,
        )
    except Exception as exc:
        return {
            "verified": False,
            "method": "screen_change_error",
            "detail": f"Screen-change verification could not run: {type(exc).__name__}.",
        }


def verify_input_with_optional_screen_probe(
    *,
    kind: str,
    local_result: dict[str, Any] | None,
    pre_input_baseline: dict[str, Any] | None,
    capture_observation: ObservationCapture | None = None,
    minimum_change_score: int = 10,
) -> dict[str, Any]:
    """Classify input outcome, optionally probing the screen for change evidence."""
    if kind not in INPUT_KINDS_REQUIRING_OBSERVE:
        return {
            "verified": False,
            "method": "not_applicable",
            "detail": "Action kind is not an input action covered by Phase C verification.",
        }

    screen_change_result: dict[str, Any] | None = None
    if capture_observation is not None and isinstance(pre_input_baseline, dict):
        stored = pre_input_baseline.get("screen_baseline")
        if stored is not None:
            try:
                captured = capture_observation()
                observation = None
                if isinstance(captured, dict):
                    observation = captured.get("observation")
                    if observation is None and "foreground_window" in captured:
                        observation = captured
                screen_change_result = try_verify_screen_change(
                    stored,
                    observation if isinstance(observation, dict) else None,
                    minimum_change_score=minimum_change_score,
                )
            except Exception as exc:
                screen_change_result = {
                    "verified": False,
                    "method": "screen_capture_failed",
                    "detail": f"Post-input observation failed: {type(exc).__name__}.",
                }

    return verify_post_input_outcome(
        pre_input_baseline,
        local_result,
        kind=kind,
        screen_change_result=screen_change_result,
    )


def enrich_baseline_with_screen(
    baseline: dict[str, Any] | None,
    observation: dict[str, Any] | None,
) -> dict[str, Any]:
    """Attach a screen-change fingerprint to a pre-input baseline when possible."""
    base = dict(baseline) if isinstance(baseline, dict) else {}
    if base.get("screen_baseline") is None:
        built = try_build_change_baseline(observation)
        if built is not None:
            base["screen_baseline"] = built
    return base


def planner_should_require_verification(capability: str, risk_level: int) -> bool:
    """Whether the planner should set verification_required on this desktop capability."""
    medium_or_higher = risk_level >= 2
    input_prefixes = (
        "device.mouse.",
        "device.keyboard.",
        "device.ui.",
    )
    return medium_or_higher and any(capability.startswith(p) for p in input_prefixes)
