"""Secure pairing and registration for VOSI's cross-device device bridges.

Pairing codes are short-lived and single-use. Device bearer tokens are returned once;
only SHA-256 hashes are persisted. Device claims are scoped to the registered platform
and to the capability allow-list.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from agent_runtime import CAPABILITIES, AgentRuntimeError
from receipt_security import ReceiptVerificationError, validate_public_key_pem

PLATFORMS = {"android", "desktop", "browser"}
MAX_PENDING_PAIRINGS = 1000
MAX_CAPABILITIES = 50
MAX_CAPABILITY_LENGTH = 100


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class DeviceRegistry:
    def __init__(self, database_path: str | Path):
        self.database_path = str(database_path)
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS device_pairings (
                    pairing_id TEXT PRIMARY KEY,
                    code_hash TEXT NOT NULL UNIQUE,
                    platform TEXT NOT NULL,
                    label TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    consumed_at TEXT
                )
                """
            )
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS paired_devices (
                    device_id TEXT PRIMARY KEY,
                    platform TEXT NOT NULL,
                    label TEXT NOT NULL,
                    token_hash TEXT NOT NULL UNIQUE,
                    capabilities_json TEXT NOT NULL,
                    public_key_pem TEXT,
                    created_at TEXT NOT NULL,
                    last_seen_at TEXT,
                    revoked_at TEXT
                )
                """
            )
            columns = {row["name"] for row in db.execute("PRAGMA table_info(paired_devices)").fetchall()}
            if "public_key_pem" not in columns:
                db.execute("ALTER TABLE paired_devices ADD COLUMN public_key_pem TEXT")

    def _connect(self):
        db = sqlite3.connect(self.database_path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout = 10000")
        return db

    @staticmethod
    def _validate_platform(platform: str) -> str:
        if not isinstance(platform, str) or platform not in PLATFORMS:
            raise AgentRuntimeError("Platform must be android, desktop, or browser.")
        return platform

    def create_pairing(self, platform: str, label: str) -> dict[str, Any]:
        platform = self._validate_platform(platform)
        if not isinstance(label, str):
            raise AgentRuntimeError("Device label must be text.")
        label = label.strip()
        if not label or len(label) > 80:
            raise AgentRuntimeError("Device label must contain 1 to 80 characters.")
        code = secrets.token_urlsafe(24)
        now = _now()
        expires = now + timedelta(minutes=5)
        pairing_id = uuid.uuid4().hex
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            # Bound pending one-time codes so repeated requests cannot grow the table indefinitely.
            db.execute("DELETE FROM device_pairings WHERE expires_at <= ? OR consumed_at IS NOT NULL", (_iso(now),))
            pending = db.execute(
                "SELECT pairing_id FROM device_pairings WHERE consumed_at IS NULL ORDER BY created_at ASC"
            ).fetchall()
            if len(pending) >= MAX_PENDING_PAIRINGS:
                db.executemany(
                    "DELETE FROM device_pairings WHERE pairing_id = ?",
                    [(row["pairing_id"],) for row in pending[:len(pending) - MAX_PENDING_PAIRINGS + 1]],
                )
            db.execute(
                """INSERT INTO device_pairings
                   (pairing_id, code_hash, platform, label, created_at, expires_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (pairing_id, _hash(code), platform, label, _iso(now), _iso(expires)),
            )
        return {
            "pairing_id": pairing_id,
            "pairing_code": code,
            "platform": platform,
            "label": label,
            "created_at": _iso(now),
            "expires_at": _iso(expires),
        }

    def complete_pairing(self, pairing_code: str, capabilities: list[str], public_key_pem: str | None = None) -> dict[str, Any]:
        if not isinstance(pairing_code, str) or not 20 <= len(pairing_code) <= 128:
            raise AgentRuntimeError("Invalid or expired pairing code.")
        if not isinstance(capabilities, list) or len(capabilities) > MAX_CAPABILITIES:
            raise AgentRuntimeError(f"Capabilities must be a list containing at most {MAX_CAPABILITIES} entries.")
        if any(not isinstance(item, str) or not item or len(item) > MAX_CAPABILITY_LENGTH for item in capabilities):
            raise AgentRuntimeError(f"Capabilities must be non-empty strings of at most {MAX_CAPABILITY_LENGTH} characters.")
        if len(set(capabilities)) != len(capabilities):
            raise AgentRuntimeError("Capabilities must be unique strings.")

        try:
            normalized_public_key = validate_public_key_pem(public_key_pem) if public_key_pem else None
        except ReceiptVerificationError as exc:
            raise AgentRuntimeError(str(exc)) from exc
        now = _now()
        token = secrets.token_urlsafe(32)
        device_id = uuid.uuid4().hex
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            pairing = db.execute(
                """SELECT * FROM device_pairings
                   WHERE code_hash = ? AND consumed_at IS NULL AND expires_at > ?""",
                (_hash(pairing_code), _iso(now)),
            ).fetchone()
            if not pairing:
                db.rollback()
                raise AgentRuntimeError("Invalid or expired pairing code.")

            platform = pairing["platform"]
            for capability in capabilities:
                metadata = CAPABILITIES.get(capability)
                if not metadata or platform not in metadata["platforms"]:
                    db.rollback()
                    raise AgentRuntimeError(
                        f"Capability {capability!r} is not supported by the {platform} platform."
                    )

            consumed = db.execute(
                "UPDATE device_pairings SET consumed_at = ? WHERE pairing_id = ? AND consumed_at IS NULL AND expires_at > ?",
                (_iso(now), pairing["pairing_id"], _iso(now)),
            )
            if consumed.rowcount != 1:
                db.rollback()
                raise AgentRuntimeError("Invalid or expired pairing code.")
            db.execute(
                """INSERT INTO paired_devices
                   (device_id, platform, label, token_hash, capabilities_json, public_key_pem, created_at, last_seen_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    device_id, platform, pairing["label"], _hash(token),
                    json.dumps(sorted(capabilities)), normalized_public_key, _iso(now), _iso(now),
                ),
            )
            db.commit()

        return {
            "device_id": device_id,
            "device_token": token,
            "platform": platform,
            "label": pairing["label"],
            "capabilities": sorted(capabilities),
            "paired_at": _iso(now),
        }

    @staticmethod
    def _linked_user(db: sqlite3.Connection, device_id: str) -> str | None:
        try:
            row = db.execute(
                "SELECT user_id FROM identity_device_links WHERE device_id = ?",
                (device_id,),
            ).fetchone()
            return row["user_id"] if row else None
        except sqlite3.OperationalError:
            # Backward-compatible during initial identity schema creation.
            return None

    def authenticate(self, token: str | None) -> dict[str, Any]:
        # Tokens are generated as 43-character url-safe secrets. Bound input
        # before hashing or touching SQLite to avoid oversized auth payloads.
        if not isinstance(token, str) or not 20 <= len(token) <= 256:
            raise AgentRuntimeError("A valid device bearer token is required.")
        with self._connect() as db:
            rows = db.execute(
                """SELECT * FROM paired_devices
                   WHERE revoked_at IS NULL AND token_hash = ?""",
                (_hash(token),),
            ).fetchall()
            # Compare the hash again using constant-time comparison before accepting it.
            for row in rows:
                if hmac.compare_digest(row["token_hash"], _hash(token)):
                    device = self._device_dict(row)
                    device["user_id"] = self._linked_user(db, row["device_id"])
                    return device
        raise AgentRuntimeError("Invalid or revoked device token.")

    def update_capabilities(self, device_id: str, token: str, capabilities: list[str]) -> dict[str, Any]:
        """Refresh a paired device's advertised capabilities using its own token."""
        device = self.authenticate(token)
        if not hmac.compare_digest(device["device_id"], device_id):
            raise AgentRuntimeError("Device token does not belong to this device ID.")
        if not isinstance(capabilities, list) or len(capabilities) > MAX_CAPABILITIES:
            raise AgentRuntimeError(f"Capabilities must be a list containing at most {MAX_CAPABILITIES} entries.")
        if any(not isinstance(item, str) or not item or len(item) > MAX_CAPABILITY_LENGTH for item in capabilities):
            raise AgentRuntimeError(f"Capabilities must be non-empty strings of at most {MAX_CAPABILITY_LENGTH} characters.")
        if len(set(capabilities)) != len(capabilities):
            raise AgentRuntimeError("Capabilities must be unique strings.")
        for capability in capabilities:
            metadata = CAPABILITIES.get(capability)
            if not metadata or device["platform"] not in metadata["platforms"]:
                raise AgentRuntimeError(
                    f"Capability {capability!r} is not supported by the {device['platform']} platform."
                )
        with self._connect() as db:
            cursor = db.execute(
                "UPDATE paired_devices SET capabilities_json = ? WHERE device_id = ? AND revoked_at IS NULL",
                (json.dumps(sorted(capabilities)), device_id),
            )
            if cursor.rowcount != 1:
                raise AgentRuntimeError("Device not found or revoked.")
        return {
            "device_id": device_id,
            "platform": device["platform"],
            "capabilities": sorted(capabilities),
            "updated": True,
        }

    def heartbeat(self, device_id: str, token: str) -> dict[str, Any]:
        device = self.authenticate(token)
        if not hmac.compare_digest(device["device_id"], device_id):
            raise AgentRuntimeError("Device token does not belong to this device ID.")
        now = _iso(_now())
        with self._connect() as db:
            db.execute(
                "UPDATE paired_devices SET last_seen_at = ? WHERE device_id = ? AND revoked_at IS NULL",
                (now, device_id),
            )
        return {"device_id": device_id, "last_seen_at": now, "status": "online"}

    def list_devices(self, user_id: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM paired_devices ORDER BY created_at DESC"
            ).fetchall()
            devices = []
            for row in rows:
                device = self._device_dict(row)
                device["user_id"] = self._linked_user(db, row["device_id"])
                if user_id is None or device["user_id"] == user_id:
                    devices.append(device)
        return devices

    def revoke_device(self, device_id: str) -> dict[str, Any]:
        now = _iso(_now())
        with self._connect() as db:
            cursor = db.execute(
                "UPDATE paired_devices SET revoked_at = ? WHERE device_id = ? AND revoked_at IS NULL",
                (now, device_id),
            )
            if cursor.rowcount == 0:
                exists = db.execute("SELECT 1 FROM paired_devices WHERE device_id = ?", (device_id,)).fetchone()
                if not exists:
                    raise AgentRuntimeError("Device not found.")
        return {"device_id": device_id, "revoked": True, "revoked_at": now}

    @staticmethod
    def _device_dict(row: sqlite3.Row) -> dict[str, Any]:
        last_seen = datetime.fromisoformat(row["last_seen_at"]) if row["last_seen_at"] else None
        online = bool(last_seen and (_now() - last_seen).total_seconds() <= 120)
        status = "revoked" if row["revoked_at"] else ("online" if online else "offline")
        return {
            "device_id": row["device_id"],
            "platform": row["platform"],
            "label": row["label"],
            "capabilities": json.loads(row["capabilities_json"]),
            "public_key_pem": row["public_key_pem"],
            "created_at": row["created_at"],
            "last_seen_at": row["last_seen_at"],
            "revoked_at": row["revoked_at"],
            "status": status,
        }
