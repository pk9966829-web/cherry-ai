"""Permission-gated dispatch and durable, content-minimized receipts for Google connectors."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field, ValidationError

from identity_api import _account
import connectors_gmail_api as gmail
import connectors_calendar_api as calendar
import connectors_drive_api as drive

router = APIRouter(prefix="/connectors/dispatch", tags=["Connector Dispatch"])


def _database_path() -> Path:
    return Path(os.getenv("CHERRY_CONNECTORS_DB_PATH", str(Path(__file__).with_name("vosi_agent.db"))))


def _connect() -> sqlite3.Connection:
    path = _database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("""
        CREATE TABLE IF NOT EXISTS connector_action_receipts (
            receipt_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            connector_id TEXT NOT NULL,
            operation TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            request_digest TEXT NOT NULL,
            status TEXT NOT NULL,
            result_reference TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(user_id, idempotency_key)
        )
    """)
    return db


def confirmation_digest(user_id: str, connector_id: str, operation: str, payload: dict[str, Any]) -> str:
    canonical = json.dumps(
        {"account_id": user_id, "connector_id": connector_id, "operation": operation, "payload": payload},
        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ConnectorDispatchRequest(BaseModel):
    connector_id: str = Field(pattern=r"^google_(gmail|calendar|drive)$")
    operation: str = Field(min_length=1, max_length=64)
    payload: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str = Field(min_length=16, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    confirmation_digest: str | None = Field(default=None, min_length=64, max_length=64)


_READ_OPERATIONS = {
    ("google_gmail", "search"),
    ("google_gmail", "read_message"),
    ("google_calendar", "list_events"),
    ("google_drive", "search"),
    ("google_drive", "read_metadata"),
}
_WRITE_OPERATIONS = {
    ("google_gmail", "send"),
    ("google_calendar", "create_event"),
    ("google_calendar", "update_event"),
}


def _validate_payload(connector_id: str, operation: str, payload: dict[str, Any]) -> None:
    """Validate request shape and local constraints before reserving an idempotency key."""
    try:
        if (connector_id, operation) == ("google_gmail", "search"):
            req = gmail.GmailSearchRequest(**payload)
            if any(ord(ch) < 32 for ch in (req.query or "")):
                raise HTTPException(status_code=422, detail="Search query contains invalid characters.")
        elif (connector_id, operation) == ("google_gmail", "read_message"):
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", str(payload.get("message_id", ""))):
                raise HTTPException(status_code=422, detail="Invalid Gmail message ID.")
        elif (connector_id, operation) == ("google_gmail", "send"):
            req = gmail.GmailSendRequest(**{**payload, "confirmed": True})
            if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", req.recipient.strip()) or not req.body.strip():
                raise HTTPException(status_code=422, detail="Gmail send requires a valid recipient and non-empty body.")
            if any(ord(ch) < 32 and ch not in "\n\r\t" for ch in (req.subject or "") + req.body):
                raise HTTPException(status_code=422, detail="Email contains unsupported control characters.")
        elif (connector_id, operation) == ("google_calendar", "list_events"):
            maximum = payload.get("max_results", 10)
            if type(maximum) is not int or not 1 <= maximum <= 25:
                raise HTTPException(status_code=422, detail="max_results must be between 1 and 25.")
            if payload.get("time_min"):
                calendar._iso_datetime(payload["time_min"])
        elif (connector_id, operation) == ("google_calendar", "create_event"):
            req = calendar.CalendarEventRequest(**{**payload, "confirmed": True})
            start, end = calendar._iso_datetime(req.start), calendar._iso_datetime(req.end)
            from datetime import datetime
            if datetime.fromisoformat(end) <= datetime.fromisoformat(start):
                raise HTTPException(status_code=422, detail="Event end must be after its start.")
        elif (connector_id, operation) == ("google_calendar", "update_event"):
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", str(payload.get("event_id", ""))):
                raise HTTPException(status_code=422, detail="Invalid calendar event ID.")
            fields = {key: value for key, value in payload.items() if key != "event_id"}
            req = calendar.CalendarUpdateRequest(**{**fields, "confirmed": True})
            if not any(getattr(req, key) is not None for key in ("summary", "description", "start", "end")):
                raise HTTPException(status_code=422, detail="Provide at least one event field to update.")
            start = calendar._iso_datetime(req.start) if req.start else None
            end = calendar._iso_datetime(req.end) if req.end else None
            if start and end:
                from datetime import datetime
                if datetime.fromisoformat(end) <= datetime.fromisoformat(start):
                    raise HTTPException(status_code=422, detail="Event end must be after its start.")
        elif (connector_id, operation) == ("google_drive", "search"):
            req = drive.DriveSearchRequest(**payload)
            if any(ord(ch) < 32 for ch in (req.query or "")):
                raise HTTPException(status_code=422, detail="Drive search query contains invalid characters.")
        elif (connector_id, operation) == ("google_drive", "read_metadata"):
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", str(payload.get("file_id", ""))):
                raise HTTPException(status_code=422, detail="Invalid Google Drive file ID.")
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="Connector payload validation failed.") from exc


def _dispatch(connector_id: str, operation: str, payload: dict[str, Any], authorization: str | None):
    if (connector_id, operation) == ("google_gmail", "search"):
        return gmail.search_messages(gmail.GmailSearchRequest(**payload), authorization)
    if (connector_id, operation) == ("google_gmail", "read_message"):
        return gmail.read_message(str(payload.get("message_id", "")), authorization)
    if (connector_id, operation) == ("google_gmail", "send"):
        return gmail.send_message(gmail.GmailSendRequest(**{**payload, 'confirmed': True}), authorization)
    if (connector_id, operation) == ("google_calendar", "list_events"):
        return calendar.list_events(**payload, authorization=authorization)
    if (connector_id, operation) == ("google_calendar", "create_event"):
        return calendar.create_event(calendar.CalendarEventRequest(**{**payload, 'confirmed': True}), authorization)
    if (connector_id, operation) == ("google_calendar", "update_event"):
        event_id = payload.get("event_id")
        fields = {key: value for key, value in payload.items() if key != "event_id"}
        return calendar.update_event(str(event_id or ""), calendar.CalendarUpdateRequest(**{**fields, 'confirmed': True}), authorization)
    if (connector_id, operation) == ("google_drive", "search"):
        return drive.search_files(drive.DriveSearchRequest(**payload), authorization)
    if (connector_id, operation) == ("google_drive", "read_metadata"):
        return drive.read_file_metadata(str(payload.get("file_id", "")), authorization)
    raise HTTPException(status_code=403, detail="This connector operation is not available through dispatch.")


@router.post("")
def dispatch_connector_action(
    request: ConnectorDispatchRequest,
    authorization: str | None = Header(default=None),
):
    account = _account(authorization)
    connector_id, operation = request.connector_id, request.operation
    key = request.idempotency_key
    if (connector_id, operation) not in _READ_OPERATIONS | _WRITE_OPERATIONS:
        raise HTTPException(status_code=403, detail="This connector operation is not allow-listed.")

    payload = dict(request.payload)
    allowed_fields = {
        ("google_gmail", "search"): {"query", "count"},
        ("google_gmail", "read_message"): {"message_id"},
        ("google_gmail", "send"): {"recipient", "subject", "body"},
        ("google_calendar", "list_events"): {"max_results", "time_min"},
        ("google_calendar", "create_event"): {"summary", "description", "start", "end", "timezone"},
        ("google_calendar", "update_event"): {"event_id", "summary", "description", "start", "end", "timezone"},
        ("google_drive", "search"): {"query", "count", "page_token"},
        ("google_drive", "read_metadata"): {"file_id"},
    }
    if set(payload) - allowed_fields[(connector_id, operation)]:
        raise HTTPException(status_code=422, detail="Connector payload contains unsupported fields.")
    _validate_payload(connector_id, operation, payload)
    if (connector_id, operation) in _WRITE_OPERATIONS:
        expected = confirmation_digest(account["user_id"], connector_id, operation, payload)
        if not request.confirmation_digest or not re.fullmatch(r"[0-9a-f]{64}", request.confirmation_digest):
            raise HTTPException(status_code=403, detail="This action requires confirmation of its exact payload.")
        if not hmac.compare_digest(expected, request.confirmation_digest):
            raise HTTPException(status_code=403, detail="Confirmation does not match the action payload.")

    digest = hashlib.sha256(json.dumps(
        {"connector_id": connector_id, "operation": operation, "payload": payload},
        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc).isoformat()
    receipt_id = str(uuid.uuid4())
    with closing(_connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT * FROM connector_action_receipts WHERE user_id=? AND idempotency_key=?",
            (account["user_id"], key),
        ).fetchone()
        if existing:
            if existing["request_digest"] != digest:
                raise HTTPException(status_code=409, detail="Idempotency key was already used for a different action.")
            if existing["status"] != "completed":
                raise HTTPException(status_code=409, detail="This action is already in progress or requires operator review.")
            return {
                "success": True, "replayed": True,
                "receipt": {key: existing[key] for key in (
                    "receipt_id", "connector_id", "operation", "status", "result_reference", "created_at"
                )},
            }
        db.execute("""
            INSERT INTO connector_action_receipts
                (receipt_id,user_id,connector_id,operation,idempotency_key,request_digest,status,created_at,updated_at)
            VALUES (?,?,?,?,?,?, 'started', ?, ?)
        """, (receipt_id, account["user_id"], connector_id, operation, key, digest, now, now))
        db.commit()

    try:
        result = _dispatch(connector_id, operation, payload, authorization)
    except HTTPException:
        with closing(_connect()) as db, db:
            db.execute(
                "UPDATE connector_action_receipts SET status='failed', updated_at=? WHERE receipt_id=? AND user_id=?",
                (datetime.now(timezone.utc).isoformat(), receipt_id, account["user_id"]),
            )
        raise
    except Exception as exc:
        with closing(_connect()) as db, db:
            db.execute(
                "UPDATE connector_action_receipts SET status='failed', updated_at=? WHERE receipt_id=? AND user_id=?",
                (datetime.now(timezone.utc).isoformat(), receipt_id, account["user_id"]),
            )
        raise HTTPException(status_code=502, detail="Connector action failed.") from exc

    result_reference = None
    if isinstance(result, dict):
        result_reference = result.get("message_id") or result.get("event_id")
        message = result.get("message")
        if result_reference is None and isinstance(message, dict):
            result_reference = message.get("id")
    completed_at = datetime.now(timezone.utc).isoformat()
    with closing(_connect()) as db, db:
        db.execute(
            "UPDATE connector_action_receipts SET status='completed', result_reference=?, updated_at=? WHERE receipt_id=? AND user_id=?",
            (str(result_reference)[:200] if result_reference else None, completed_at, receipt_id, account["user_id"]),
        )
    return {
        "success": True, "replayed": False, "result": result,
        "receipt": {
            "receipt_id": receipt_id, "connector_id": connector_id, "operation": operation,
            "status": "completed", "result_reference": result_reference,
            "created_at": now, "completed_at": completed_at,
        },
    }


@router.get("/receipts")
def list_connector_receipts(
    limit: int = 20,
    authorization: str | None = Header(default=None),
):
    account = _account(authorization)
    if not 1 <= limit <= 100:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 100.")
    with closing(_connect()) as db, db:
        rows = db.execute("""
            SELECT receipt_id,connector_id,operation,status,result_reference,created_at,updated_at
            FROM connector_action_receipts WHERE user_id=? ORDER BY created_at DESC LIMIT ?
        """, (account["user_id"], limit)).fetchall()
    return {"success": True, "receipts": [dict(row) for row in rows]}
