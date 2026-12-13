"""Bounded concurrency gate for synchronous execution-claim endpoints."""
from __future__ import annotations

import os
import threading
from contextlib import contextmanager
from typing import Iterator

def _bounded_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))

MAX_ACTIVE_CLAIMS = _bounded_int("CHERRY_MAX_ACTIVE_EXECUTION_CLAIMS", 32, 1, 128)
CLAIM_WAIT_SECONDS = _bounded_int("CHERRY_EXECUTION_CLAIM_WAIT_MS", 200, 0, 2000) / 1000.0
_claim_slots = threading.BoundedSemaphore(MAX_ACTIVE_CLAIMS)

@contextmanager
def claim_slot() -> Iterator[bool]:
    """Acquire a bounded worker slot, yielding False on overload; always release."""
    acquired = _claim_slots.acquire(timeout=CLAIM_WAIT_SECONDS)
    try:
        yield acquired
    finally:
        if acquired:
            _claim_slots.release()
