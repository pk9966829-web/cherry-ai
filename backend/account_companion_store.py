"""Account-scoped companion conversation storage."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from pathlib import Path
from typing import Any

DB_PATH = Path(os.getenv("VOSI_AGENT_DB_PATH", str(Path(__file__).with_name("vosi_agent.db"))))


def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(DB_PATH), timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA busy_timeout = 10000")
    return db


def initialize():
    with _connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS account_companion_turns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                question TEXT NOT NULL,
                answer TEXT NOT NULL
            )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS idx_account_companion_turns_user_id ON account_companion_turns(user_id, id)")
        db.execute("""
            CREATE TABLE IF NOT EXISTS companion_voice_requests (
                device_id TEXT NOT NULL,
                user_scope TEXT NOT NULL,
                request_id TEXT NOT NULL,
                transcript_hash TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('processing', 'completed')),
                response_json TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (device_id, user_scope, request_id)
            )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS idx_companion_voice_requests_updated ON companion_voice_requests(updated_at)")


def save_turn(user_id: str, question: str, answer: str) -> dict[str, Any]:
    from datetime import datetime, timezone
    initialize()
    timestamp = datetime.now(timezone.utc).isoformat()
    with _connect() as db:
        cursor = db.execute(
            "INSERT INTO account_companion_turns (user_id, timestamp, question, answer) VALUES (?, ?, ?, ?)",
            (user_id, timestamp, str(question)[:1000], str(answer)[:4000]),
        )
        turn_id = cursor.lastrowid
    return {"id": turn_id, "timestamp": timestamp, "question": str(question)[:1000], "answer": str(answer)[:4000]}


def get_recent_turns(user_id: str, limit: int = 30) -> list[dict[str, Any]]:
    initialize()
    safe_limit = max(1, min(int(limit), 100))
    with _connect() as db:
        rows = db.execute(
            "SELECT id, timestamp, question, answer FROM account_companion_turns WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (user_id, safe_limit),
        ).fetchall()
    return [dict(row) for row in reversed(rows)]


def claim_voice_request(device_id: str, request_id: str, transcript: str, user_id: str | None = None) -> tuple[str, dict[str, Any] | None]:
    """Atomically claim a voice request or return its completed cached response."""
    from datetime import datetime, timezone
    digest = hashlib.sha256(str(transcript).encode("utf-8")).hexdigest()
    scope = str(user_id or "__shared__")
    now = datetime.now(timezone.utc).isoformat()
    initialize()
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        from datetime import timedelta
        completed_cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        processing_cutoff = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat()
        db.execute("""
            DELETE FROM companion_voice_requests
            WHERE (status = 'completed' AND updated_at < ?)
               OR (status = 'processing' AND updated_at < ?)
        """, (completed_cutoff, processing_cutoff))
        cursor = db.execute("""
            INSERT OR IGNORE INTO companion_voice_requests
                (device_id, user_scope, request_id, transcript_hash, status, response_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'processing', NULL, ?, ?)
        """, (str(device_id), scope, str(request_id), digest, now, now))
        row = db.execute("""
            SELECT transcript_hash, status, response_json FROM companion_voice_requests
            WHERE device_id = ? AND user_scope = ? AND request_id = ?
        """, (str(device_id), scope, str(request_id))).fetchone()
        if row is None:
            raise RuntimeError("Could not reserve voice request.")
        if row["transcript_hash"] != digest:
            raise ValueError("This voice request ID was already used for a different transcript.")
        if row["status"] == "completed":
            cached = json.loads(row["response_json"] or "{}")
            return "completed", cached
        return ("claimed" if cursor.rowcount == 1 else "processing"), None


def complete_voice_request(device_id: str, request_id: str, transcript: str, response: dict[str, Any], user_id: str | None = None) -> None:
    """Persist a successful response and account history in one SQLite transaction."""
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    scope = str(user_id or "__shared__")
    initialize()
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        cursor = db.execute("""
            UPDATE companion_voice_requests
            SET status = 'completed', response_json = ?, updated_at = ?
            WHERE device_id = ? AND user_scope = ? AND request_id = ? AND status = 'processing'
        """, (json.dumps(response, ensure_ascii=False, separators=(",", ":")), now, str(device_id), scope, str(request_id)))
        if cursor.rowcount != 1:
            raise RuntimeError("Voice request reservation is no longer active.")
        # Store both account-owned and single-tenant shared history in the
        # same transaction as the completed idempotency response. This prevents
        # a retry from duplicating a shared-mode conversation turn.
        history_scope = str(user_id or "__shared__")
        db.execute("""
            INSERT INTO account_companion_turns (user_id, timestamp, question, answer)
            VALUES (?, ?, ?, ?)
        """, (history_scope, now, str(transcript)[:1000], str(response.get("response", ""))[:4000]))


def release_voice_request(device_id: str, request_id: str, user_id: str | None = None) -> None:
    """Release a failed request so the client can retry with the same ID."""
    initialize()
    with _connect() as db:
        db.execute("""
            DELETE FROM companion_voice_requests
            WHERE device_id = ? AND user_scope = ? AND request_id = ? AND status = 'processing'
        """, (str(device_id), str(user_id or "__shared__"), str(request_id)))
