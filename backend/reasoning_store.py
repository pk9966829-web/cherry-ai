"""Durable, account-partitioned stores for CHERRY AI reasoning state.

These stores persist reasoning artifacts only. They do not authorize or execute
plans. SQLite writes are bounded, parameterized, and append-only where history
or evidence provenance must remain auditable.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import sqlite3
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

DEFAULT_DB = Path(__file__).resolve().parent / "vosi_companion.sqlite3"
MAX_STATE_BYTES = 16_384
MAX_PLAN_BYTES = 1_000_000
MAX_EVIDENCE_BYTES = 8_192
MAX_REVISIONS = 50
MAX_EVIDENCE_PER_MISSION = 500


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_bytes(value: Any, limit: int) -> str:
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if len(encoded.encode("utf-8")) > limit:
        raise ValueError("reasoning artifact exceeds storage limit")
    return encoded


def _safe_https_url(value: object) -> tuple[str, str] | None:
    if not isinstance(value, str) or not value or len(value) > 2048 or any(ord(c) < 32 for c in value):
        return None
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        port = parsed.port
        if (parsed.scheme.lower() != "https" or not host or parsed.username or parsed.password
                or port not in {None, 443} or host.lower() == "localhost" or host.lower().endswith(".local")):
            return None
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            ip = None
        if ip is not None and not ip.is_global:
            return None
        return value, host.lower()
    except ValueError:
        return None


class SQLiteReasoningStore:
    """SQLite-backed repository with explicit tenant keys on every operation."""

    def __init__(self, path: str | Path = DEFAULT_DB):
        self.path = Path(path)

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(str(self.path), timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout = 10000")
        return db

    def initialize(self) -> None:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS reasoning_clarification_sessions (
                account_id TEXT NOT NULL, session_id TEXT NOT NULL,
                state_json TEXT NOT NULL, updated_at TEXT NOT NULL,
                PRIMARY KEY(account_id, session_id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS reasoning_plan_revisions (
                account_id TEXT NOT NULL, mission_id TEXT NOT NULL, revision INTEGER NOT NULL,
                snapshot_json TEXT NOT NULL, created_at TEXT NOT NULL,
                PRIMARY KEY(account_id, mission_id, revision))""")
            db.execute("""CREATE TABLE IF NOT EXISTS reasoning_evidence_records (
                account_id TEXT NOT NULL, mission_id TEXT NOT NULL, source_id TEXT NOT NULL,
                content_hash TEXT NOT NULL, url TEXT NOT NULL, domain TEXT NOT NULL,
                snippet TEXT NOT NULL, verified INTEGER NOT NULL, created_at TEXT NOT NULL,
                PRIMARY KEY(account_id, mission_id, source_id, content_hash))""")
            db.execute("""CREATE INDEX IF NOT EXISTS idx_reasoning_evidence_mission
                ON reasoning_evidence_records(account_id, mission_id, created_at)""")

    @staticmethod
    def _identity(account_id: object, object_id: object) -> tuple[str, str]:
        if (not isinstance(account_id, str) or not account_id.strip() or len(account_id) > 256
                or not isinstance(object_id, str) or not object_id.strip() or len(object_id) > 256):
            raise ValueError("valid account and artifact identifiers are required")
        return account_id.strip(), object_id.strip()

    def save_clarification(self, account_id: str, session_id: str, state: Mapping[str, Any]) -> dict[str, Any]:
        account, session = self._identity(account_id, session_id)
        if not isinstance(state, Mapping):
            raise ValueError("clarification state must be an object")
        turns = state.get("turns", [])
        unresolved = state.get("unresolved_fields", [])
        if (not isinstance(turns, Sequence) or isinstance(turns, (str, bytes))
                or not isinstance(unresolved, Sequence) or isinstance(unresolved, (str, bytes))):
            raise ValueError("invalid clarification collections")
        safe_turns = []
        for item in turns[-10:]:
            if not isinstance(item, Mapping) or not isinstance(item.get("question"), str) or not isinstance(item.get("answer"), str):
                continue
            safe_turns.append({"question": item["question"].strip()[:500], "answer": item["answer"].strip()[:500]})
        safe_unresolved = list(dict.fromkeys(x.strip()[:100] for x in unresolved[:30]
                                              if isinstance(x, str) and x.strip()))
        now = _utc_now()
        payload = _json_bytes({"turns": safe_turns, "unresolved_fields": safe_unresolved, "updated_at": now}, MAX_STATE_BYTES)
        self.initialize()
        with self._connect() as db:
            db.execute("""INSERT INTO reasoning_clarification_sessions
                (account_id, session_id, state_json, updated_at) VALUES (?, ?, ?, ?)
                ON CONFLICT(account_id, session_id) DO UPDATE SET
                state_json=excluded.state_json, updated_at=excluded.updated_at""",
                (account, session, payload, now))
        return json.loads(payload)

    def load_clarification(self, account_id: str, session_id: str) -> dict[str, Any] | None:
        account, session = self._identity(account_id, session_id)
        self.initialize()
        with self._connect() as db:
            row = db.execute("""SELECT state_json FROM reasoning_clarification_sessions
                WHERE account_id = ? AND session_id = ?""", (account, session)).fetchone()
        if not row:
            return None
        try:
            value = json.loads(row["state_json"])
            return value if isinstance(value, dict) else None
        except (TypeError, ValueError):
            return None

    def append_plan_revision(self, account_id: str, mission_id: str, revision: int,
                             snapshot: Mapping[str, Any]) -> dict[str, Any]:
        account, mission = self._identity(account_id, mission_id)
        if type(revision) is not int or not 1 <= revision <= 1_000_000 or not isinstance(snapshot, Mapping):
            raise ValueError("invalid plan revision")
        now = _utc_now()
        payload = _json_bytes(dict(snapshot), MAX_PLAN_BYTES)
        self.initialize()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""INSERT INTO reasoning_plan_revisions
                (account_id, mission_id, revision, snapshot_json, created_at)
                VALUES (?, ?, ?, ?, ?)""", (account, mission, revision, payload, now))
            db.execute("""DELETE FROM reasoning_plan_revisions
                WHERE account_id = ? AND mission_id = ? AND revision NOT IN
                (SELECT revision FROM reasoning_plan_revisions WHERE account_id = ? AND mission_id = ?
                 ORDER BY revision DESC LIMIT ?)""",
                (account, mission, account, mission, MAX_REVISIONS))
        return {"revision": revision, "created_at": now, "snapshot": json.loads(payload)}

    def list_plan_revisions(self, account_id: str, mission_id: str, limit: int = 20) -> list[dict[str, Any]]:
        account, mission = self._identity(account_id, mission_id)
        if type(limit) is not int:
            raise ValueError("limit must be an integer")
        safe_limit = max(1, min(limit, MAX_REVISIONS))
        self.initialize()
        with self._connect() as db:
            rows = db.execute("""SELECT revision, snapshot_json, created_at FROM reasoning_plan_revisions
                WHERE account_id = ? AND mission_id = ? ORDER BY revision DESC LIMIT ?""",
                (account, mission, safe_limit)).fetchall()
        result = []
        for row in reversed(rows):
            try:
                result.append({"revision": row["revision"], "created_at": row["created_at"],
                               "snapshot": json.loads(row["snapshot_json"])})
            except (TypeError, ValueError):
                continue
        return result

    def save_evidence(self, account_id: str, mission_id: str, source: Mapping[str, Any]) -> dict[str, Any]:
        account, mission = self._identity(account_id, mission_id)
        if not isinstance(source, Mapping):
            raise ValueError("evidence source must be an object")
        source_id, url, snippet = source.get("source_id"), source.get("url"), source.get("snippet")
        safe_url = _safe_https_url(url)
        if (not isinstance(source_id, str) or not source_id.strip() or len(source_id) > 100
                or safe_url is None or not isinstance(snippet, str) or not snippet.strip()):
            raise ValueError("invalid evidence provenance")
        url, domain = safe_url
        snippet = snippet.strip()[:MAX_EVIDENCE_BYTES]
        digest = hashlib.sha256((url + "\n" + snippet).encode("utf-8")).hexdigest()
        verified = source.get("verified") is True
        now = _utc_now()
        self.initialize()
        with self._connect() as db:
            db.execute("""INSERT OR IGNORE INTO reasoning_evidence_records
                (account_id, mission_id, source_id, content_hash, url, domain, snippet, verified, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (account, mission, source_id.strip(), digest, url, domain, snippet, 1 if verified else 0, now))
            db.execute("""DELETE FROM reasoning_evidence_records
                WHERE account_id = ? AND mission_id = ? AND rowid NOT IN
                (SELECT rowid FROM reasoning_evidence_records WHERE account_id = ? AND mission_id = ?
                 ORDER BY created_at DESC, rowid DESC LIMIT ?)""",
                (account, mission, account, mission, MAX_EVIDENCE_PER_MISSION))
        return {"source_id": source_id.strip(), "content_hash": digest, "domain": domain,
                "verified": verified, "created_at": now}

    def list_evidence(self, account_id: str, mission_id: str, limit: int = 100) -> list[dict[str, Any]]:
        account, mission = self._identity(account_id, mission_id)
        if type(limit) is not int:
            raise ValueError("limit must be an integer")
        safe_limit = max(1, min(limit, MAX_EVIDENCE_PER_MISSION))
        self.initialize()
        with self._connect() as db:
            rows = db.execute("""SELECT source_id, content_hash, url, domain, snippet, verified, created_at
                FROM reasoning_evidence_records WHERE account_id = ? AND mission_id = ?
                ORDER BY created_at DESC, rowid DESC LIMIT ?""",
                (account, mission, safe_limit)).fetchall()
        return [{"source_id": r["source_id"], "content_hash": r["content_hash"], "url": r["url"],
                 "domain": r["domain"], "snippet": r["snippet"], "verified": bool(r["verified"]),
                 "created_at": r["created_at"]} for r in rows]


class SQLiteClarificationRepository:
    """Adapter matching reasoning_platform.ClarificationRepository's load/save contract."""

    def __init__(self, path: str | Path = DEFAULT_DB):
        self.store = SQLiteReasoningStore(path)

    def load(self, account_id: str, session_id: str) -> dict[str, Any] | None:
        return self.store.load_clarification(account_id, session_id)

    def save(self, account_id: str, session_id: str, state: Mapping[str, Any]) -> None:
        self.store.save_clarification(account_id, session_id, state)
