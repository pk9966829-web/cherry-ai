"""Streaming transcript buffer for the live observe-act loop.

Partial utterances are visible to the planner before the speaker finishes.
This module never opens a microphone; the UI or a speech engine posts text.
"""
from __future__ import annotations

import threading
import time
from typing import Any


class StreamingTranscript:
    def __init__(self, *, min_partial_chars: int = 12) -> None:
        self.min_partial_chars = min_partial_chars
        self._lock = threading.Lock()
        self._committed: list[str] = []
        self._partial = ""
        self._updated_at = 0.0
        self._final = False

    def update(self, text: str, *, final: bool = False) -> dict[str, Any]:
        cleaned = " ".join(str(text or "").split())[:2000]
        with self._lock:
            if final:
                if cleaned:
                    self._committed.append(cleaned)
                self._partial = ""
                self._final = True
            else:
                self._partial = cleaned
                self._final = False
            self._updated_at = time.time()
            return self._snapshot_unlocked()

    def clear(self) -> None:
        with self._lock:
            self._committed.clear()
            self._partial = ""
            self._final = False
            self._updated_at = time.time()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._snapshot_unlocked()

    def planner_text(self) -> str:
        snap = self.snapshot()
        return str(snap["planner_text"])

    def ready_for_partial_plan(self) -> bool:
        snap = self.snapshot()
        if snap["final"] and snap["committed"]:
            return True
        if len(str(snap["partial"])) < self.min_partial_chars:
            return False
        # Wait for a short pause so a mid-sentence partial does not start acting.
        return (time.time() - float(snap["updated_at"] or 0)) >= 0.6

    def _snapshot_unlocked(self) -> dict[str, Any]:
        committed = " ".join(self._committed).strip()
        partial = self._partial
        planner = (committed + " " + partial).strip()
        return {
            "committed": committed,
            "partial": partial,
            "planner_text": planner,
            "final": self._final and not partial,
            "updated_at": self._updated_at,
            "mid_utterance": bool(partial) and not self._final,
        }
