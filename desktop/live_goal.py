"""Goal and subgoal tracker for multi-step live tasks."""
from __future__ import annotations

import time
from typing import Any


class GoalTracker:
    def __init__(self, *, max_retries: int = 2) -> None:
        self.max_retries = max_retries
        self.goal = ""
        self.subgoals: list[dict[str, Any]] = []
        self.history: list[dict[str, Any]] = []
        self.status = "idle"
        self.give_up_reason: str | None = None

    def start(self, goal: str, subgoals: list[str] | None = None) -> dict[str, Any]:
        self.goal = " ".join(str(goal or "").split())[:400]
        labels = subgoals or self._default_subgoals(self.goal)
        self.subgoals = [
            {"id": f"g{index+1}", "label": label, "state": "pending", "retries": 0}
            for index, label in enumerate(labels[:8])
        ]
        self.history = []
        self.status = "running" if self.goal else "idle"
        self.give_up_reason = None
        return self.snapshot()

    def note_action(self, step: dict[str, Any], outcome: dict[str, Any], *, verified: bool) -> dict[str, Any]:
        current = self._current()
        record = {
            "step_id": step.get("step_id"),
            "capability": step.get("capability"),
            "success": bool(outcome.get("success")),
            "verified": verified,
            "at": time.time(),
        }
        self.history.append(record)
        self.history = self.history[-24:]
        if current is None:
            return self.snapshot()
        if outcome.get("success") and verified:
            current["state"] = "done"
            if all(item["state"] == "done" for item in self.subgoals):
                self.status = "completed"
        else:
            current["retries"] = int(current.get("retries") or 0) + 1
            if current["retries"] > self.max_retries:
                current["state"] = "failed"
                self.status = "gave_up"
                self.give_up_reason = (
                    f"Stopped after {current['retries']} failed attempts on: {current['label']}"
                )
            else:
                current["state"] = "retry"
                self.status = "replanning"
        return self.snapshot()

    def model_history(self) -> list[str]:
        lines = [f"goal: {self.goal}", f"status: {self.status}"]
        for item in self.subgoals:
            lines.append(f"{item['id']} {item['state']}: {item['label']}")
        for item in self.history[-6:]:
            lines.append(
                f"did {item.get('capability')} success={item.get('success')} verified={item.get('verified')}"
            )
        if self.give_up_reason:
            lines.append(self.give_up_reason)
        return lines

    def snapshot(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "status": self.status,
            "subgoals": [dict(item) for item in self.subgoals],
            "history": list(self.history[-8:]),
            "give_up_reason": self.give_up_reason,
        }

    def _current(self) -> dict[str, Any] | None:
        for item in self.subgoals:
            if item["state"] != "done":
                return item
        return None

    @staticmethod
    def _default_subgoals(goal: str) -> list[str]:
        text = goal.lower()
        parts: list[str] = []
        apps = [name for name in ("notepad", "chrome", "edge", "calculator", "paint", "word", "excel") if name in text]
        if len(apps) >= 2:
            parts.append("Open " + apps[0])
            parts.append("Switch to " + apps[1])
        elif "notepad" in text or "open" in text:
            parts.append("Open the requested app")
        if "write" in text or "type" in text or "list" in text:
            parts.append("Enter the requested text")
        parts.append("Verify the result on a fresh frame")
        return parts or ["Complete the spoken request"]
