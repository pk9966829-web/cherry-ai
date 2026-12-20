"""Encrypted, account-isolated OAuth credential persistence for connectors.

Only backend OAuth handlers should call save_credentials/load_credentials. API
responses must never serialize credential payloads or encryption key material.
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from contextlib import closing
from typing import Any

from cryptography.fernet import Fernet, InvalidToken


class ConnectorCredentialError(RuntimeError):
    """Raised when secure connector credential handling is unavailable."""


def _database_path() -> Path:
    return Path(os.getenv("CHERRY_CONNECTORS_DB_PATH", str(Path(__file__).with_name("vosi_agent.db"))))


def _cipher() -> Fernet:
    key = os.getenv("CHERRY_CONNECTORS_ENCRYPTION_KEY", "").strip()
    if not key:
        raise ConnectorCredentialError(
            "Connector credential encryption is not configured. Set CHERRY_CONNECTORS_ENCRYPTION_KEY."
        )
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise ConnectorCredentialError("CHERRY_CONNECTORS_ENCRYPTION_KEY must be a valid Fernet key.") from exc


def _connect() -> sqlite3.Connection:
    path = _database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS connector_credentials (
            user_id TEXT NOT NULL,
            connector_id TEXT NOT NULL,
            encrypted_payload BLOB NOT NULL,
            scopes_json TEXT NOT NULL,
            connected_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (user_id, connector_id)
        )
    """)
    return connection


def save_credentials(user_id: str, connector_id: str, credentials: dict[str, Any],
                    scopes: list[str]) -> dict[str, str]:
    """Encrypt and upsert a provider token payload for one authenticated account."""
    if not user_id or not connector_id or not isinstance(credentials, dict) or not credentials:
        raise ValueError("user_id, connector_id, and a non-empty credential payload are required.")
    if not isinstance(scopes, list) or any(not isinstance(scope, str) or not scope for scope in scopes):
        raise ValueError("scopes must be a list of non-empty strings.")
    encrypted = _cipher().encrypt(json.dumps(credentials, separators=(",", ":")).encode("utf-8"))
    now = datetime.now(timezone.utc).isoformat()
    with closing(_connect()) as db, db:
        existing = db.execute(
            "SELECT connected_at FROM connector_credentials WHERE user_id=? AND connector_id=?",
            (user_id, connector_id),
        ).fetchone()
        connected_at = existing[0] if existing else now
        db.execute("""
            INSERT INTO connector_credentials
                (user_id, connector_id, encrypted_payload, scopes_json, connected_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, connector_id) DO UPDATE SET
                encrypted_payload=excluded.encrypted_payload,
                scopes_json=excluded.scopes_json,
                updated_at=excluded.updated_at
        """, (user_id, connector_id, encrypted, json.dumps(sorted(set(scopes))),
              connected_at, now))
    return {"connector_id": connector_id, "status": "connected", "connected_at": connected_at}


def load_credentials(user_id: str, connector_id: str) -> dict[str, Any] | None:
    """Decrypt credentials only for the matching account and connector."""
    if not user_id or not connector_id:
        raise ValueError("user_id and connector_id are required.")
    cipher = _cipher()  # Validate fail-closed configuration before any credential lookup.
    with closing(_connect()) as db, db:
        row = db.execute(
            "SELECT encrypted_payload FROM connector_credentials WHERE user_id=? AND connector_id=?",
            (user_id, connector_id),
        ).fetchone()
    if row is None:
        return None
    try:
        payload = cipher.decrypt(bytes(row[0]))
        value = json.loads(payload.decode("utf-8"))
    except (InvalidToken, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ConnectorCredentialError("Stored connector credentials could not be decrypted.") from exc
    if not isinstance(value, dict):
        raise ConnectorCredentialError("Stored connector credential payload is invalid.")
    return value


def connection_metadata(user_id: str) -> dict[str, dict[str, str]]:
    """List safe metadata for this account; never include token payloads."""
    with closing(_connect()) as db, db:
        rows = db.execute(
            "SELECT connector_id, scopes_json, connected_at FROM connector_credentials WHERE user_id=?",
            (user_id,),
        ).fetchall()
    return {connector_id: {"status": "connected", "connected_at": connected_at,
                           "scopes": json.loads(scopes_json)}
            for connector_id, scopes_json, connected_at in rows}


def disconnect(user_id: str, connector_id: str) -> bool:
    """Remove the account's local encrypted credential record."""
    if not user_id or not connector_id:
        raise ValueError("user_id and connector_id are required.")
    with closing(_connect()) as db, db:
        cursor = db.execute(
            "DELETE FROM connector_credentials WHERE user_id=? AND connector_id=?",
            (user_id, connector_id),
        )
        return cursor.rowcount > 0

# OAuth state values are stored only as hashes and are single-use.
import hashlib
import secrets
import time


def issue_oauth_state(user_id: str, connector_id: str, ttl_seconds: int = 600) -> str:
    if not user_id or not connector_id or not 60 <= ttl_seconds <= 900:
        raise ValueError("user_id, connector_id, and a state lifetime between 60 and 900 seconds are required.")
    state = secrets.token_urlsafe(32)
    digest = hashlib.sha256(state.encode("utf-8")).hexdigest()
    expires_at = int(time.time()) + ttl_seconds
    with closing(_connect()) as db, db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS connector_oauth_states (
                state_hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                connector_id TEXT NOT NULL,
                expires_at INTEGER NOT NULL
            )
        """)
        db.execute("DELETE FROM connector_oauth_states WHERE expires_at < ?", (int(time.time()),))
        db.execute(
            "INSERT INTO connector_oauth_states (state_hash, user_id, connector_id, expires_at) VALUES (?, ?, ?, ?)",
            (digest, user_id, connector_id, expires_at),
        )
    return state


def consume_oauth_state(state: str, user_id: str, connector_id: str) -> bool:
    """Atomically validate and consume the callback state for its account."""
    if not state or not user_id or not connector_id:
        return False
    digest = hashlib.sha256(state.encode("utf-8")).hexdigest()
    now = int(time.time())
    with closing(_connect()) as db, db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS connector_oauth_states (
                state_hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                connector_id TEXT NOT NULL,
                expires_at INTEGER NOT NULL
            )
        """)
        row = db.execute(
            "SELECT user_id, connector_id, expires_at FROM connector_oauth_states WHERE state_hash=?",
            (digest,),
        ).fetchone()
        if row is None:
            return False
        # Delete regardless of outcome: prevents replay after a mismatched callback.
        db.execute("DELETE FROM connector_oauth_states WHERE state_hash=?", (digest,))
        return row[0] == user_id and row[1] == connector_id and row[2] >= now
