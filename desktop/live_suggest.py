"""Suggest-only hints from what the live loop can already see.

Suggestions never become executable steps. The user must speak or type a
request before the planner may propose a gated action.
"""
from __future__ import annotations

from typing import Any


def suggest_from_watching(watching: list[Any], *, transcript: str = "") -> dict[str, Any]:
    if str(transcript or "").strip():
        return {"suggest_only": False, "text": "", "steps": []}
    labels = []
    for item in watching or []:
        if isinstance(item, dict) and item.get("label"):
            labels.append(str(item.get("label")))
    if not labels:
        return {"suggest_only": True, "text": "", "steps": []}
    text = "I can see " + ", ".join(labels[:3]) + ". Say what you want me to do. I will not act until you ask."
    return {"suggest_only": True, "text": text[:240], "steps": []}
