"""Short interruptible narration for the live loop."""
from __future__ import annotations

import threading
from typing import Any, Callable


class LiveNarrator:
    def __init__(self, speaker: Callable[[str], Any] | None = None) -> None:
        self.speaker = speaker
        self.spoken: list[str] = []
        self._stop = threading.Event()
        self.speaking = False

    def say(self, text: str) -> dict[str, Any]:
        cleaned = " ".join(str(text or "").split())[:180]
        if not cleaned:
            return {"spoken": False, "interrupted": False}
        if self._stop.is_set():
            self.speaking = False
            return {"spoken": False, "interrupted": True, "text": cleaned}
        self.speaking = True
        self.spoken.append(cleaned)
        interrupted = False
        try:
            if self.speaker is not None and not self._stop.is_set():
                self.speaker(cleaned)
            interrupted = self._stop.is_set()
        finally:
            self.speaking = False
        return {"spoken": not interrupted, "interrupted": interrupted, "text": cleaned}

    def barge_in(self) -> None:
        self._stop.set()
        self.speaking = False

    def clear_interrupt(self) -> None:
        self._stop.clear()
