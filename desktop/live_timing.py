"""Latency samples for the live observe-act loop."""
from __future__ import annotations

import time
from typing import Any


class LoopTimings:
    def __init__(self) -> None:
        self.last: dict[str, float] = {}
        self.samples: list[dict[str, float]] = []

    def mark(self, name: str, started: float) -> float:
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        self.last[name] = elapsed_ms
        return elapsed_ms

    def snapshot(self) -> dict[str, Any]:
        total = round(sum(self.last.values()), 2) if self.last else 0.0
        return {"last_ms": dict(self.last), "end_to_end_ms": total, "samples": list(self.samples[-12:])}

    def commit_sample(self) -> None:
        if self.last:
            self.samples.append(dict(self.last))
            self.samples = self.samples[-40:]
