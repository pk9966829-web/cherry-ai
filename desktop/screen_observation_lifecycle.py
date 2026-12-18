"""Ephemeral, bounded lifecycle for user-approved screen observations.

No screenshots are stored. Context is retained in process memory only, tied to
an executor task, and expires quickly or is explicitly cleared on task terminal.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
import uuid
from typing import Any


def _bounded_finite_number(value: Any, *, minimum: float, maximum: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        numeric = float(value)
    except (OverflowError, TypeError, ValueError):
        return None
    if not math.isfinite(numeric) or not minimum <= numeric <= maximum:
        return None
    return numeric


class ScreenObservationSessionStore:
    def __init__(self, *, ttl_seconds: int = 30, max_sessions: int = 8) -> None:
        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int) or not 1 <= ttl_seconds <= 120:
            raise ValueError("ttl_seconds must be an integer from 1 to 120.")
        if isinstance(max_sessions, bool) or not isinstance(max_sessions, int) or not 1 <= max_sessions <= 32:
            raise ValueError("max_sessions must be an integer from 1 to 32.")
        self.ttl_seconds = ttl_seconds
        self.max_sessions = max_sessions
        self._sessions: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _now(now: datetime | None) -> datetime:
        value = now or datetime.now(timezone.utc)
        if value.tzinfo is None:
            raise ValueError("now must be timezone-aware.")
        return value.astimezone(timezone.utc)

    @staticmethod
    def _bounded_observation(context: dict[str, Any]) -> dict[str, Any]:
        observation = context.get("observation")
        if not isinstance(observation, dict):
            raise ValueError("Screen context must contain an observation object.")
        # A session is a separate retention boundary: never assume its caller
        # already applied the screen-context privacy filter.
        from desktop.screen_vision import contains_sensitive_ocr_content

        def contains_sensitive(value: Any) -> bool:
            if isinstance(value, str):
                return contains_sensitive_ocr_content(value)
            if isinstance(value, dict):
                return any(contains_sensitive(item) for item in value.values())
            if isinstance(value, (list, tuple)):
                return any(contains_sensitive(item) for item in value)
            return False

        raw_regions_all = observation.get("text_regions")
        raw_elements_all = observation.get("interactive_elements")
        source_observations = observation.get("source_observations")
        source_observations = source_observations if isinstance(source_observations, dict) else {}
        source_status_raw = observation.get("source_status")
        source_status_raw = source_status_raw if isinstance(source_status_raw, dict) else {}
        captured_at_raw = observation.get("source_captured_at")
        captured_at_raw = captured_at_raw if isinstance(captured_at_raw, dict) else {}
        freshness_raw = observation.get("freshness")
        freshness_raw = freshness_raw if isinstance(freshness_raw, dict) else {}
        freshness_sources_raw = freshness_raw.get("sources")
        freshness_sources_raw = freshness_sources_raw if isinstance(freshness_sources_raw, dict) else {}
        foreground_raw = observation.get("foreground_window")
        ocr_sensitive = (
            contains_sensitive(observation.get("text"))
            or contains_sensitive(raw_regions_all)
            or contains_sensitive(source_observations.get("ocr"))
            or contains_sensitive(source_status_raw.get("ocr"))
            or contains_sensitive(captured_at_raw.get("ocr"))
            or contains_sensitive(freshness_sources_raw.get("ocr"))
        )
        uia_sensitive = (
            contains_sensitive(raw_elements_all)
            or contains_sensitive(source_observations.get("ui_automation"))
            or contains_sensitive(source_status_raw.get("ui_automation"))
            or contains_sensitive(captured_at_raw.get("ui_automation"))
            or contains_sensitive(freshness_sources_raw.get("ui_automation"))
        )
        foreground_sensitive = (
            contains_sensitive(observation.get("window_title"))
            or contains_sensitive(observation.get("application_name"))
            or contains_sensitive(foreground_raw)
            or contains_sensitive(freshness_raw.get("evaluated_at"))
        )
        if foreground_sensitive:
            ocr_sensitive = True
            uia_sensitive = True

        text = observation.get("text")
        text = text[:4000] if isinstance(text, str) and not ocr_sensitive else ""
        raw_regions = raw_regions_all
        raw_regions = raw_regions[:30] if isinstance(raw_regions, list) and not ocr_sensitive else []
        regions = []
        for item in raw_regions:
            if not isinstance(item, dict):
                continue
            region = {"text": str(item.get("text") or "")[:128]}
            confidence = item.get("confidence")
            numeric_confidence = _bounded_finite_number(
                confidence, minimum=0.0, maximum=1.7976931348623157e308
            )
            if numeric_confidence is not None:
                region["confidence"] = min(100.0, numeric_confidence)
            bounds = item.get("bounds")
            if isinstance(bounds, dict):
                safe_bounds = {}
                for key in ("left", "top", "right", "bottom"):
                    value = bounds.get(key)
                    if isinstance(value, int) and not isinstance(value, bool):
                        safe_bounds[key] = max(-100000, min(100000, value))
                if safe_bounds:
                    region["bounds"] = safe_bounds
            regions.append(region)
        raw_elements = raw_elements_all
        raw_elements = raw_elements[:60] if isinstance(raw_elements, list) and not uia_sensitive else []
        elements = []
        for item in raw_elements:
            if not isinstance(item, dict):
                continue
            element = {}
            for key, limit in (("element_id", 128), ("name", 160), ("control_type", 64), ("automation_id", 128)):
                value = item.get(key)
                if isinstance(value, str) and value:
                    element[key] = value[:limit]
            for key in ("enabled", "visible"):
                if isinstance(item.get(key), bool):
                    element[key] = item[key]
            if element:
                elements.append(element)
        source_status = observation.get("source_status")
        source_status = source_status if isinstance(source_status, dict) else {}
        captured_at = observation.get("source_captured_at")
        captured_at = captured_at if isinstance(captured_at, dict) else {}
        freshness = observation.get("freshness")
        freshness = freshness if isinstance(freshness, dict) else {}
        freshness_sources = freshness.get("sources")
        freshness_sources = freshness_sources if isinstance(freshness_sources, dict) else {}
        safe_freshness_sources = {}
        for source in ("ocr", "ui_automation"):
            status = freshness_sources.get(source)
            if isinstance(status, dict):
                safe_freshness_sources[source] = {
                    "status": (
                        "withheld_sensitive"
                        if (source == "ocr" and ocr_sensitive) or (source == "ui_automation" and uia_sensitive)
                        else str(status.get("status") or "")[:16]
                    ),
                    "age_seconds": _bounded_finite_number(
                        status.get("age_seconds"), minimum=0.0, maximum=86400.0
                    ),
                    "captured_at": (
                        None if (source == "ocr" and ocr_sensitive) or (source == "ui_automation" and uia_sensitive)
                        else str(status.get("captured_at") or "")[:80] or None
                    ),
                }
        foreground = foreground_raw
        foreground = foreground if isinstance(foreground, dict) and not foreground_sensitive else {}
        foreground_bounds = foreground.get("bounds")
        safe_foreground_bounds = {}
        if isinstance(foreground_bounds, dict):
            for key in ("left", "top", "right", "bottom"):
                value = foreground_bounds.get(key)
                if isinstance(value, int) and not isinstance(value, bool):
                    safe_foreground_bounds[key] = max(-100000, min(100000, value))
        return {
            "schema_version": 1,
            "window_title": (
                str(observation.get("window_title") or "")[:200] or None
            ) if not foreground_sensitive else None,
            "application_name": (
                str(observation.get("application_name") or "")[:128] or None
            ) if not foreground_sensitive else None,
            "foreground_window": {
                "window_identity": str(foreground.get("window_identity") or "")[:64] or None,
                "application_name": str(foreground.get("application_name") or "")[:128] or None,
                "bounds": safe_foreground_bounds,
                "coordinate_space": "absolute_screen_pixels",
            },
            "text": text,
            "text_regions": regions,
            "interactive_elements": elements,
            "source_status": {
                "ocr": "withheld_sensitive" if ocr_sensitive else str(source_status.get("ocr") or "")[:16],
                "ui_automation": "withheld_sensitive" if uia_sensitive else str(source_status.get("ui_automation") or "")[:16],
            },
            "source_captured_at": {
                source: (
                    None if (source == "ocr" and ocr_sensitive) or (source == "ui_automation" and uia_sensitive)
                    else str(captured_at.get(source) or "")[:80] or None
                )
                for source in ("ocr", "ui_automation")
            },
            "freshness": {
                "evaluated_at": (
                    None if foreground_sensitive
                    else str(freshness.get("evaluated_at") or "")[:80] or None
                ),
                "max_age_seconds": (
                    freshness.get("max_age_seconds")
                    if isinstance(freshness.get("max_age_seconds"), int)
                    and not isinstance(freshness.get("max_age_seconds"), bool)
                    and 0 <= freshness.get("max_age_seconds") <= 86400
                    else None
                ),
                "context_usable": freshness.get("context_usable") is True,
                "sources": safe_freshness_sources,
            },
            "screenshot_retained": False,
        }

    def begin(self, task_id: str, context: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
        if not isinstance(task_id, str) or not 1 <= len(task_id.strip()) <= 128:
            raise ValueError("A bounded task identifier is required.")
        captured_at = self._now(now)
        safe_observation = self._bounded_observation(context)
        self.clear_task(task_id)
        while len(self._sessions) >= self.max_sessions:
            oldest = min(self._sessions, key=lambda key: self._sessions[key]["created_at"])
            self._sessions.pop(oldest, None)
        session_id = uuid.uuid4().hex
        expires_at = captured_at + timedelta(seconds=self.ttl_seconds)
        self._sessions[session_id] = {
            "task_id": task_id.strip(),
            "created_at": captured_at,
            "expires_at": expires_at,
            "observation": safe_observation,
        }
        return {
            "session_id": session_id,
            "state": "active",
            "created_at": captured_at.isoformat(),
            "expires_at": expires_at.isoformat(),
            "ttl_seconds": self.ttl_seconds,
            "storage": "ephemeral_process_memory",
            "screenshot_retained": False,
        }

    def get(self, session_id: str, *, task_id: str | None = None, now: datetime | None = None) -> dict[str, Any] | None:
        current = self._now(now)
        entry = self._sessions.get(session_id)
        if entry is None or (task_id is not None and entry["task_id"] != task_id):
            return None
        if current >= entry["expires_at"]:
            self._sessions.pop(session_id, None)
            return None
        return {
            "session_id": session_id,
            "state": "active",
            "expires_at": entry["expires_at"].isoformat(),
            "observation": dict(entry["observation"]),
            "screenshot_retained": False,
        }

    def latest(self, task_id: str, *, now: datetime | None = None) -> dict[str, Any] | None:
        """Return the newest unexpired observation session for one active task."""
        current = self._now(now)
        self.prune(now=current)
        matches = [
            (session_id, entry)
            for session_id, entry in self._sessions.items()
            if entry["task_id"] == task_id
        ]
        if not matches:
            return None
        session_id, entry = max(matches, key=lambda item: item[1]["created_at"])
        return {
            "session_id": session_id,
            "state": "active",
            "expires_at": entry["expires_at"].isoformat(),
            "observation": dict(entry["observation"]),
            "screenshot_retained": False,
        }

    def clear(self, session_id: str) -> bool:
        return self._sessions.pop(session_id, None) is not None

    def clear_task(self, task_id: str) -> int:
        keys = [key for key, entry in self._sessions.items() if entry["task_id"] == task_id]
        for key in keys:
            self._sessions.pop(key, None)
        return len(keys)

    def prune(self, *, now: datetime | None = None) -> int:
        current = self._now(now)
        expired = [key for key, entry in self._sessions.items() if current >= entry["expires_at"]]
        for key in expired:
            self._sessions.pop(key, None)
        return len(expired)
