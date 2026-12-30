"""Read non-sensitive companion memories for the live planner.

The planner may use these notes. This module never writes memory and never
authorizes an action.
"""
from __future__ import annotations

from typing import Any


def planner_memory_lines(limit: int = 6) -> list[str]:
    try:
        from backend.companion_brain import get_companion_memories
    except Exception:
        try:
            from companion_brain import get_companion_memories
        except Exception:
            return []
    try:
        rows = get_companion_memories(limit=limit)
    except Exception:
        return []
    lines: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        content = " ".join(str(row.get("content") or "").split())
        if not content:
            continue
        category = str(row.get("category") or "other")
        lines.append(f"memory {category}: {content[:180]}")
    return lines[:limit]
