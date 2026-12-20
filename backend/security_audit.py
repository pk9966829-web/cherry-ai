"""Privacy-preserving, bounded security audit events.

Only allow-listed event names and opaque account/device identifiers are stored.
Credentials, request payloads, email addresses, and arbitrary metadata are never accepted.
"""
from __future__ import annotations

import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

_ALLOWED_EVENTS = {
    "account.email_verified",
    "account.session_created",
    "account.session_revoked",
    "device.linked",
    "device.unlinked",
    "device.revoked",
    "device.pairing_approved",
    "device.pairing_denied",
    "device.paired",
    "orchestration.specialist_registered",
    "orchestration.admin_access_denied",
}
_ALLOWED_OUTCOMES = {"success", "denied", "failure"}
_OPAQUE_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")
_RETENTION_DAYS = 90
_MAX_EVENTS = 10000


class SecurityAudit:
    def __init__(self, database_path: str | Path):
        self.database_path = str(database_path)
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS security_audit_events (
                    event_id TEXT PRIMARY KEY,
                    event_type TEXT NOT NULL,
                    actor_id TEXT,
                    subject_id TEXT,
                    outcome TEXT NOT NULL,
                    occurred_at TEXT NOT NULL
                )
            """)
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_security_audit_time "
                "ON security_audit_events(occurred_at)"
            )

    def _connect(self):
        db = sqlite3.connect(self.database_path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout = 10000")
        return db

    @staticmethod
    def _identifier(value: str | None) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str) or not _OPAQUE_IDENTIFIER.fullmatch(value):
            raise ValueError(
                "Audit identifiers must be opaque ASCII IDs of 1-80 safe characters."
            )
        return value

    def record(
        self,
        event_type: str,
        *,
        actor_id: str | None = None,
        subject_id: str | None = None,
        outcome: str = "success",
    ) -> None:
        if event_type not in _ALLOWED_EVENTS:
            raise ValueError("Unsupported security audit event.")
        if outcome not in _ALLOWED_OUTCOMES:
            raise ValueError("Unsupported security audit outcome.")
        safe_actor = self._identifier(actor_id)
        safe_subject = self._identifier(subject_id)
        now = datetime.now(timezone.utc)
        with self._connect() as db:
            db.execute(
                """INSERT INTO security_audit_events
                   (event_id, event_type, actor_id, subject_id, outcome, occurred_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    uuid.uuid4().hex, event_type, safe_actor, safe_subject,
                    outcome, now.isoformat(),
                ),
            )
            cutoff = (now - timedelta(days=_RETENTION_DAYS)).isoformat()
            db.execute("DELETE FROM security_audit_events WHERE occurred_at < ?", (cutoff,))
            db.execute(
                """DELETE FROM security_audit_events WHERE event_id IN (
                       SELECT event_id FROM security_audit_events
                       ORDER BY occurred_at DESC, event_id DESC
                       LIMIT -1 OFFSET ?
                   )""",
                (_MAX_EVENTS,),
            )

    def list_events(self, *, limit: int = 100) -> list[dict[str, str | None]]:
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("Audit query limit must be between 1 and 500.")
        with self._connect() as db:
            rows = db.execute(
                """SELECT event_id, event_type, actor_id, subject_id, outcome, occurred_at
                   FROM security_audit_events
                   ORDER BY occurred_at DESC, event_id DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]
