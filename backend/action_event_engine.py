"""In-process action event engine.

One engine serves every account. Events never cross accounts, queues are
bounded, and identical lifecycle facts inside a short window are delivered once.
"""
from __future__ import annotations

import queue
import re
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from typing import Any

from action_event_models import (
    ANDROID_ACTIONS,
    LIFECYCLE_STATUSES,
    LOCAL_ACTIONS,
    VISUAL_STATES,
    ActionEvent,
)


_SECRET = re.compile(
    r"(?i)(password|passwd|secret|api[_-]?key|token|authorization|bearer)\s*[:=]\s*\S+"
)
_HISTORY_LIMIT = 200
_QUEUE_LIMIT = 100
_DEDUPE_SECONDS = 1.5
_RATE_LIMIT = 40
_RATE_WINDOW_SECONDS = 10.0


def redact_text(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    if not text:
        return None
    text = _SECRET.sub(r"\1=[redacted]", text)
    return text[:limit]


def visual_state_for(action_name: str, status: str, *, concurrent: bool = False) -> str:
    if status == "APPROVAL_REQUIRED":
        return "APPROVAL_REQUIRED"
    if status in {"PAUSE_REQUESTED", "PAUSED"}:
        return "PAUSED"
    if status == "CANCELLATION_REQUESTED":
        return "CANCELLED"
    if status == "RESUME_REQUESTED":
        return "WORKING"
    if status == "REJECTED" or status == "FAILED":
        return "ERROR"
    if status == "CANCELLED":
        return "CANCELLED"
    if status == "COMPLETED":
        return "SUCCESS"
    if status == "WAITING":
        return "WAITING"
    if status == "CREATED":
        return "PLANNING"
    if concurrent and status in {"STARTED", "IN_PROGRESS", "APPROVED"}:
        return "MULTI_AGENT"
    if action_name == "voice.listen" and status in {"STARTED", "IN_PROGRESS"}:
        return "LISTENING"
    if action_name == "voice.speak" and status in {"STARTED", "IN_PROGRESS"}:
        return "SPEAKING"
    if action_name == "voice.think" and status in {"STARTED", "IN_PROGRESS"}:
        return "THINKING"
    if action_name == "desktop.observation.session" and status in {"STARTED", "IN_PROGRESS"}:
        return "OBSERVING"
    if status in {"STARTED", "IN_PROGRESS", "APPROVED"}:
        return "WORKING"
    return "NOTIFICATION"


class ActionEventEngine:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sequence = 0
        self._history: dict[str, deque[ActionEvent]] = {}
        self._subscribers: dict[str, list[queue.Queue[ActionEvent]]] = {}
        self._recent: dict[tuple[str, ...], float] = {}
        self._rates: dict[str, deque[float]] = {}

    def reset(self) -> None:
        with self._lock:
            self._sequence = 0
            self._history.clear()
            self._subscribers.clear()
            self._recent.clear()
            self._rates.clear()

    def publish(
        self,
        *,
        account_id: str,
        action_name: str,
        status: str,
        description: str,
        source: str,
        task_id: str | None = None,
        parent_task_id: str | None = None,
        step_id: str | None = None,
        agent_id: str | None = None,
        application: str | None = None,
        result: str | None = None,
        error: str | None = None,
        approval_required: bool = False,
        resumable: bool = False,
        cancellable: bool = False,
        steps_completed: int | None = None,
        steps_total: int | None = None,
        duration_ms: int | None = None,
        concurrent: bool = False,
        timestamp: str | None = None,
    ) -> ActionEvent | None:
        account = str(account_id or "").strip()
        if not account or len(account) > 128:
            return None
        if status not in LIFECYCLE_STATUSES or not action_name or len(action_name) > 80:
            return None
        clean_description = redact_text(description, 180) or "CHERRY AI action"
        now = time.monotonic()
        signature = (account, task_id or "", step_id or "", action_name, status, clean_description)
        with self._lock:
            self._prune_locked(now)
            recent_at = self._recent.get(signature)
            if recent_at is not None and now - recent_at < _DEDUPE_SECONDS:
                return None
            rate = self._rates.setdefault(account, deque())
            while rate and now - rate[0] > _RATE_WINDOW_SECONDS:
                rate.popleft()
            if len(rate) >= _RATE_LIMIT:
                return None
            rate.append(now)
            self._recent[signature] = now
            self._sequence += 1
            visual = visual_state_for(action_name, status, concurrent=concurrent)
            if visual not in VISUAL_STATES:
                visual = "NOTIFICATION"
            event = ActionEvent(
                event_id=uuid.uuid4().hex,
                sequence=self._sequence,
                task_id=task_id,
                parent_task_id=parent_task_id,
                step_id=step_id,
                agent_id=redact_text(agent_id, 100),
                action_name=action_name,
                application=redact_text(application, 80),
                description=clean_description,
                status=status,
                visual_state=visual,
                progress=None,
                steps_completed=steps_completed,
                steps_total=steps_total,
                timestamp=timestamp or datetime.now(timezone.utc).isoformat(),
                duration_ms=duration_ms if isinstance(duration_ms, int) and 0 <= duration_ms <= 86_400_000 else None,
                result=redact_text(result, 180),
                error=redact_text(error, 180),
                approval_required=bool(approval_required),
                resumable=bool(resumable),
                cancellable=bool(cancellable) and bool(task_id) and status not in {"COMPLETED", "FAILED", "CANCELLED", "REJECTED"},
                source=source if source in {"ledger", "desktop", "voice", "browser", "android"} else "ledger",
            )
            history = self._history.setdefault(account, deque(maxlen=_HISTORY_LIMIT))
            history.append(event)
            for subscriber in self._subscribers.get(account, []):
                if subscriber.qsize() >= _QUEUE_LIMIT:
                    try:
                        subscriber.get_nowait()
                    except queue.Empty:
                        pass
                subscriber.put_nowait(event)
            return event

    def history(self, account_id: str, *, limit: int = 50) -> list[ActionEvent]:
        safe_limit = max(1, min(int(limit), _HISTORY_LIMIT))
        with self._lock:
            rows = list(self._history.get(str(account_id or ""), ()))
        return rows[-safe_limit:]

    def subscribe(self, account_id: str) -> queue.Queue[ActionEvent]:
        subscriber: queue.Queue[ActionEvent] = queue.Queue(maxsize=_QUEUE_LIMIT)
        with self._lock:
            self._subscribers.setdefault(str(account_id), []).append(subscriber)
        return subscriber

    def unsubscribe(self, account_id: str, subscriber: queue.Queue[ActionEvent]) -> None:
        with self._lock:
            listeners = self._subscribers.get(str(account_id), [])
            if subscriber in listeners:
                listeners.remove(subscriber)

    def allows_local_action(self, action_name: str) -> bool:
        return action_name in LOCAL_ACTIONS

    def allows_android_action(self, action_name: str) -> bool:
        return action_name in ANDROID_ACTIONS

    def _prune_locked(self, now: float) -> None:
        expired = [key for key, seen in self._recent.items() if now - seen > 30]
        for key in expired:
            del self._recent[key]


ENGINE = ActionEventEngine()


def get_engine() -> ActionEventEngine:
    return ENGINE
