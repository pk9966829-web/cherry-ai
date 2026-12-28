"""One-time browser action approval tickets bound to a specific action payload."""
from __future__ import annotations

import hashlib
import secrets
import threading
import time
from typing import Any

_TICKETS: dict[str, dict[str, Any]] = {}
_LOCK = threading.Lock()
TTL_SECONDS = 90


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _cleanup() -> None:
    now = time.monotonic()
    for key, ticket in list(_TICKETS.items()):
        if ticket["expires"] <= now or ticket["used"]:
            _TICKETS.pop(key, None)


def approve(action: str, session_id: str, target: str | None, text: str | None) -> str:
    """Mint a single-use approval ticket for a fully bound browser action."""
    token = secrets.token_urlsafe(32)
    with _LOCK:
        _cleanup()
        _TICKETS[_digest(token)] = {
            "action": action,
            "session_id": session_id,
            "target": target,
            "text": text,
            "expires": time.monotonic() + TTL_SECONDS,
            "used": False,
        }
    return token


def consume(token: str, action: str, session_id: str, target: str | None, text: str | None) -> bool:
    if not token:
        return False
    with _LOCK:
        _cleanup()
        ticket = _TICKETS.get(_digest(token))
        if not ticket or ticket["used"]:
            return False
        # Exact payload match; tickets cannot be reused for another action/session/value.
        if (ticket["action"], ticket["session_id"], ticket["target"], ticket["text"]) != (
            action, session_id, target, text
        ):
            return False
        ticket["used"] = True
        return True
