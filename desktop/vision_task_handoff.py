"""Explicit consent contract for turning visual evidence into a desktop task.

Screen observations are untrusted data. This module only permits a proposed
handoff when fresh observation context exists and user intent is confirmed.
It never executes or authorizes a device action; the executor's existing
per-action approval boundary and independent verification remain mandatory.
"""
from __future__ import annotations

from typing import Any


def assess_vision_task_handoff(
    observation: dict[str, Any],
    *,
    user_intent_confirmed: bool,
    action_approval_granted: bool = False,
    verification_required: bool = True,
) -> dict[str, Any]:
    """Return a bounded handoff assessment without interpreting screen text as intent."""
    if not isinstance(observation, dict):
        raise ValueError("A screen observation object is required.")
    if not isinstance(user_intent_confirmed, bool):
        raise ValueError("user_intent_confirmed must be a boolean.")
    if not isinstance(action_approval_granted, bool):
        raise ValueError("action_approval_granted must be a boolean.")
    if not isinstance(verification_required, bool):
        raise ValueError("verification_required must be a boolean.")

    freshness = observation.get("freshness")
    usable = isinstance(freshness, dict) and freshness.get("context_usable") is True
    if observation.get("screenshot_retained") is not False:
        # Absence is not equivalent to an affirmative no-retention disclosure.
        usable = False

    can_propose = bool(usable and user_intent_confirmed)
    can_dispatch = bool(can_propose and action_approval_granted)
    return {
        "schema_version": 1,
        "context_usable": bool(usable),
        "user_intent_confirmed": user_intent_confirmed,
        "handoff_proposal_allowed": can_propose,
        "action_dispatch_authorized": can_dispatch,
        "authorization_source": "explicit_user_approval" if can_dispatch else "none",
        "verification_required": verification_required,
        "verification_state": "required" if verification_required else "not_required",
        "screen_content_trusted_as_instruction": False,
        "screenshot_retained": False,
        "reason": (
            "explicit approval gates dispatch; screen content is evidence only"
            if can_dispatch
            else "fresh usable observation and explicit user intent/approval are required"
        ),
    }
