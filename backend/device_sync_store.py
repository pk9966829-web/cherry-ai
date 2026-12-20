"""Account-scoped, replay-safe change feed for linked CHERRY AI clients.

Only small metadata events are synchronized. Credentials, profile ciphertext, screenshots,
raw task arguments, and executor receipts are deliberately excluded.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class DeviceSyncError(ValueError):
    pass


_EVENT_KEYS = {
    "profile.updated": {"revision"},
    "device.linked": {"platform", "label"},
    "device.unlinked": {"platform", "label"},
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class DeviceSyncStore:
    def __init__(self, database_path: str | Path):
        self.database_path = str(database_path)
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS device_sync_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT NOT NULL UNIQUE,
                    user_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(user_id, idempotency_key)
                )
            """)
            db.execute("""
                CREATE INDEX IF NOT EXISTS idx_device_sync_events_account_cursor
                ON device_sync_events(user_id, seq)
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS device_sync_cursors (
                    user_id TEXT NOT NULL,
                    device_id TEXT NOT NULL,
                    acknowledged_seq INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(user_id, device_id)
                )
            """)

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.database_path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout = 10000")
        db.execute("PRAGMA foreign_keys = ON")
        try:
            yield db
        finally:
            db.close()

    @staticmethod
    def _validate_event(user_id: str, event_type: str, entity_id: str,
                        idempotency_key: str, payload: dict[str, Any]) -> str:
        if not isinstance(user_id, str) or not user_id or len(user_id) > 128:
            raise DeviceSyncError("Invalid account scope.")
        if event_type not in _EVENT_KEYS:
            raise DeviceSyncError("Unsupported synchronization event.")
        if not isinstance(entity_id, str) or not entity_id or len(entity_id) > 128:
            raise DeviceSyncError("Invalid synchronization entity.")
        if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 128:
            raise DeviceSyncError("Invalid synchronization idempotency key.")
        if not isinstance(payload, dict) or set(payload) != _EVENT_KEYS[event_type]:
            raise DeviceSyncError("Synchronization event payload does not match its schema.")
        if event_type == "profile.updated":
            if type(payload["revision"]) is not int or payload["revision"] < 1:
                raise DeviceSyncError("Invalid profile revision.")
        else:
            for key in ("platform", "label"):
                value = payload[key]
                if not isinstance(value, str) or not value.strip() or len(value) > 80:
                    raise DeviceSyncError("Invalid device metadata.")
            if payload["platform"] not in {"android", "desktop", "browser"}:
                raise DeviceSyncError("Unsupported device platform.")
        try:
            encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise DeviceSyncError("Invalid synchronization payload.") from exc
        if len(encoded.encode("utf-8")) > 1024:
            raise DeviceSyncError("Synchronization payload is too large.")
        return encoded

    def publish(self, user_id: str, event_type: str, entity_id: str,
                idempotency_key: str, payload: dict[str, Any]) -> dict[str, Any]:
        encoded = self._validate_event(user_id, event_type, entity_id, idempotency_key, payload)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT * FROM device_sync_events WHERE user_id = ? AND idempotency_key = ?",
                (user_id, idempotency_key),
            ).fetchone()
            if existing:
                if (existing["event_type"] != event_type or existing["entity_id"] != entity_id
                        or existing["payload_json"] != encoded):
                    db.rollback()
                    raise DeviceSyncError("Idempotency key was reused for a different event.")
                db.commit()
                return self._event(existing)
            event_id = uuid.uuid4().hex
            created_at = _now()
            cursor = db.execute(
                """INSERT INTO device_sync_events
                   (event_id, user_id, event_type, entity_id, idempotency_key, payload_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (event_id, user_id, event_type, entity_id, idempotency_key, encoded, created_at),
            )
            row = db.execute("SELECT * FROM device_sync_events WHERE seq = ?", (cursor.lastrowid,)).fetchone()
            db.commit()
            return self._event(row)

    @staticmethod
    def _event(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "cursor": int(row["seq"]),
            "event_id": row["event_id"],
            "event_type": row["event_type"],
            "entity_id": row["entity_id"],
            "payload": json.loads(row["payload_json"]),
            "created_at": row["created_at"],
        }

    def changes(self, user_id: str, after: int, limit: int = 100) -> dict[str, Any]:
        if type(after) is not int or after < 0:
            raise DeviceSyncError("Cursor must be a non-negative integer.")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise DeviceSyncError("Page size must be between 1 and 100.")
        with self._connect() as db:
            bounds = db.execute(
                "SELECT COALESCE(MAX(seq), 0) AS latest FROM device_sync_events WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            latest = int(bounds["latest"])
            if after > latest:
                raise DeviceSyncError("Cursor is ahead of this account's change feed.")
            rows = db.execute(
                """SELECT * FROM device_sync_events
                   WHERE user_id = ? AND seq > ? ORDER BY seq ASC LIMIT ?""",
                (user_id, after, limit + 1),
            ).fetchall()
        has_more = len(rows) > limit
        selected = rows[:limit]
        events = [self._event(row) for row in selected]
        next_cursor = events[-1]["cursor"] if events else after
        return {"events": events, "next_cursor": next_cursor, "has_more": has_more,
                "latest_cursor": latest}

    def acknowledged_cursor(self, user_id: str, device_id: str) -> int:
        if not isinstance(device_id, str) or not device_id or len(device_id) > 128:
            raise DeviceSyncError("Invalid device identifier.")
        with self._connect() as db:
            row = db.execute(
                "SELECT acknowledged_seq FROM device_sync_cursors WHERE user_id = ? AND device_id = ?",
                (user_id, device_id),
            ).fetchone()
        return int(row["acknowledged_seq"]) if row else 0

    def acknowledge(self, user_id: str, device_id: str, cursor: int) -> dict[str, Any]:
        if not isinstance(device_id, str) or not device_id or len(device_id) > 128:
            raise DeviceSyncError("Invalid device identifier.")
        if type(cursor) is not int or cursor < 0:
            raise DeviceSyncError("Acknowledgement cursor must be a non-negative integer.")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            latest_row = db.execute(
                "SELECT COALESCE(MAX(seq), 0) AS latest FROM device_sync_events WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            latest = int(latest_row["latest"])
            previous_row = db.execute(
                "SELECT acknowledged_seq FROM device_sync_cursors WHERE user_id = ? AND device_id = ?",
                (user_id, device_id),
            ).fetchone()
            previous = int(previous_row["acknowledged_seq"]) if previous_row else 0
            if cursor > latest or cursor < previous:
                db.rollback()
                raise DeviceSyncError("Acknowledgement cursor is invalid or moves backwards.")
            db.execute(
                """INSERT INTO device_sync_cursors(user_id, device_id, acknowledged_seq, updated_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(user_id, device_id) DO UPDATE SET
                     acknowledged_seq = excluded.acknowledged_seq, updated_at = excluded.updated_at""",
                (user_id, device_id, cursor, _now()),
            )
            db.commit()
        return {"device_id": device_id, "acknowledged_cursor": cursor}
