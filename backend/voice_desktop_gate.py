"""Map a spoken desktop phrase to a task plan. This module never executes it."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any


def _proposer():
    root = str(Path(__file__).resolve().parents[1])
    if root not in sys.path:
        sys.path.insert(0, root)
    from desktop.voice_desktop_intents import propose_voice_desktop_steps
    return propose_voice_desktop_steps


def prepare_voice_desktop_plan(message: str) -> dict[str, Any] | None:
    """Return a plan payload, a refusal, or None when the phrase is ordinary chat."""
    if not isinstance(message, str):
        return None
    try:
        proposal = _proposer()(message)
    except Exception:
        return None
    if proposal is None:
        return None
    if not proposal.get("steps"):
        return {
            "status": "refused",
            "answer": str(proposal.get("error") or "That desktop command is not allowed. Nothing was run."),
        }
    steps: list[dict[str, Any]] = []
    dropped_scroll = False
    for step in proposal["steps"]:
        if not isinstance(step, dict):
            return {"status": "refused", "answer": "That desktop command was not queued. Nothing was run."}
        arguments = step.get("arguments") if isinstance(step.get("arguments"), dict) else {}
        if step.get("capability") == "device.mouse.scroll":
            anchored = (
                set(arguments) == {"delta", "anchor"}
                and arguments.get("anchor") == "foreground_center"
                and isinstance(arguments.get("delta"), int)
                and not isinstance(arguments.get("delta"), bool)
            )
            pointed = set(arguments) == {"x", "y", "delta"}
            if not anchored and not pointed:
                dropped_scroll = True
                continue
        steps.append(step)
    if not steps:
        return {
            "status": "refused",
            "answer": "I will not guess a screen point for scrolling. Nothing was run.",
        }
    plan_steps = []
    for index, step in enumerate(steps, 1):
        arguments = dict(step.get("arguments") or {})
        plan_steps.append({
            "step_id": f"voice-{index}",
            "title": _title(step.get("capability"), arguments),
            "capability": step.get("capability"),
            "target_platform": "desktop",
            "arguments": arguments,
            "verification_required": bool(step.get("verification_required")),
        })
    note = ""
    if dropped_scroll:
        note = " I did not queue the scroll, because it needs a known point on the window."
    utterance = str(proposal.get("utterance") or message).strip()[:200]
    return {
        "status": "plan",
        "plan": {"goal": utterance or "Desktop voice command", "steps": plan_steps},
        "note": note,
        "answer": "I queued this for approval on your paired Windows device. Nothing runs until you approve it." + note,
    }


def _title(capability: Any, arguments: dict[str, Any]) -> str:
    if capability == "device.app.launch":
        return f"Open {arguments.get('app')}"
    if capability == "device.keyboard.shortcut":
        return f"Press {arguments.get('shortcut')}"
    if capability == "device.keyboard.type_text":
        return "Type the requested text"
    if capability == "screen.observe":
        return "Look at the foreground window"
    if capability == "device.mouse.scroll":
        return "Scroll at the requested point"
    return "Desktop action"
