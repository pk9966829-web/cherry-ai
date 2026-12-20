"""Account-scoped Gmail connector operations backed by encrypted OAuth credentials."""
from __future__ import annotations

import base64
import re
from datetime import datetime
from email.mime.text import MIMEText
from typing import Any

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request as GoogleAuthRequest
from googleapiclient.discovery import build

from identity_api import _account
from connectors_token_store import load_credentials

router = APIRouter(prefix="/connectors/google_gmail", tags=["Gmail Connector"])
READ_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"


def _gmail_service(user_id: str, required_scope: str):
    payload = load_credentials(user_id, "google_gmail")
    if not payload:
        raise HTTPException(status_code=409, detail="Gmail is not connected for this CHERRY AI account.")
    scopes = payload.get("scopes") or []
    if required_scope not in scopes:
        raise HTTPException(status_code=403, detail="Gmail connection lacks the required permission. Reconnect Gmail.")
    credentials = Credentials(
        token=payload.get("token"),
        refresh_token=payload.get("refresh_token"),
        token_uri=payload.get("token_uri"),
        client_id=payload.get("client_id"),
        client_secret=payload.get("client_secret"),
        scopes=scopes,
        expiry=datetime.fromisoformat(payload["expiry"]) if payload.get("expiry") else None,
    )
    if not credentials.valid:
        if not credentials.expired or not credentials.refresh_token:
            raise HTTPException(status_code=401, detail="Gmail authorization expired. Reconnect the connector.")
        try:
            credentials.refresh(GoogleAuthRequest())
            # Persist refreshed credential material using the encrypted store.
            from connectors_token_store import save_credentials
            refreshed = dict(payload)
            refreshed.update({
                "token": credentials.token,
                "refresh_token": credentials.refresh_token or payload.get("refresh_token"),
                "expiry": credentials.expiry.isoformat() if credentials.expiry else None,
                "scopes": list(credentials.scopes or scopes),
            })
            save_credentials(user_id, "google_gmail", refreshed, list(credentials.scopes or scopes))
        except Exception as exc:
            raise HTTPException(status_code=502, detail="Could not refresh Gmail authorization.") from exc
    try:
        return build("gmail", "v1", credentials=credentials, cache_discovery=False)
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Could not initialize Gmail service.") from exc


class GmailSearchRequest(BaseModel):
    query: str = Field(default="", max_length=120)
    count: int = Field(default=5, ge=1, le=25)


class GmailSendRequest(BaseModel):
    recipient: str = Field(max_length=254)
    subject: str = Field(default="Message from CHERRY AI", max_length=250)
    body: str = Field(max_length=20000)
    confirmed: bool = False


@router.post("/search")
def search_messages(req: GmailSearchRequest, authorization: str | None = Header(default=None)):
    account = _account(authorization)
    query = (req.query or "").strip()
    # Gmail's query is user-authored; limit size and prohibit control characters.
    if any(ord(ch) < 32 for ch in query):
        raise HTTPException(status_code=422, detail="Search query contains invalid characters.")
    service = _gmail_service(account["user_id"], READ_SCOPE)
    try:
        result = service.users().messages().list(userId="me", q=query, maxResults=req.count).execute()
        items = result.get("messages", [])[:req.count]
        messages = []
        for item in items:
            metadata = service.users().messages().get(
                userId="me", id=item["id"], format="metadata",
                metadataHeaders=["From", "To", "Subject", "Date"],
            ).execute()
            headers = {h.get("name", "").lower(): h.get("value", "") for h in metadata.get("payload", {}).get("headers", [])}
            messages.append({
                "id": metadata.get("id"),
                "thread_id": metadata.get("threadId"),
                "snippet": (metadata.get("snippet") or "")[:500],
                "from": headers.get("from", "")[:254],
                "to": headers.get("to", "")[:254],
                "subject": headers.get("subject", "")[:250],
                "date": headers.get("date", "")[:100],
            })
        return {"success": True, "account_id": account["user_id"], "count": len(messages), "messages": messages}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Gmail search failed.") from exc


@router.get("/messages/{message_id}")
def read_message(message_id: str, authorization: str | None = Header(default=None)):
    account = _account(authorization)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", message_id):
        raise HTTPException(status_code=422, detail="Invalid Gmail message ID.")
    service = _gmail_service(account["user_id"], READ_SCOPE)
    try:
        metadata = service.users().messages().get(
            userId="me", id=message_id, format="metadata",
            metadataHeaders=["From", "To", "Subject", "Date"],
        ).execute()
        headers = {h.get("name", "").lower(): h.get("value", "") for h in metadata.get("payload", {}).get("headers", [])}
        return {"success": True, "account_id": account["user_id"], "message": {
            "id": metadata.get("id"), "thread_id": metadata.get("threadId"),
            "snippet": (metadata.get("snippet") or "")[:1000],
            "from": headers.get("from", "")[:254], "to": headers.get("to", "")[:254],
            "subject": headers.get("subject", "")[:250], "date": headers.get("date", "")[:100],
            "label_ids": metadata.get("labelIds", [])[:50],
        }}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Gmail message read failed.") from exc


@router.post("/send")
def send_message(req: GmailSendRequest, authorization: str | None = Header(default=None)):
    account = _account(authorization)
    recipient = (req.recipient or "").strip()
    subject = (req.subject or "").strip()
    body = (req.body or "").strip()
    if not req.confirmed:
        raise HTTPException(status_code=403, detail="Sending email requires explicit user confirmation.")
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", recipient):
        raise HTTPException(status_code=422, detail="Enter a valid recipient email address.")
    if not body:
        raise HTTPException(status_code=422, detail="Email body cannot be empty.")
    if any(ord(ch) < 32 and ch not in "\n\r\t" for ch in subject + body):
        raise HTTPException(status_code=422, detail="Email contains invalid control characters.")
    service = _gmail_service(account["user_id"], SEND_SCOPE)
    try:
        message = MIMEText(body, _charset="utf-8")
        message["to"] = recipient
        message["subject"] = subject
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")
        sent = service.users().messages().send(userId="me", body={"raw": raw}).execute()
        return {"success": True, "account_id": account["user_id"], "message_id": sent.get("id"),
                "recipient": recipient, "subject": subject, "message": "Email sent successfully."}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Gmail send failed.") from exc
