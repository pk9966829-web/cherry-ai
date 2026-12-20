"""Account-scoped Google Drive search and bounded metadata/file reads."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request as GoogleAuthRequest
from googleapiclient.discovery import build
from identity_api import _account
from connectors_token_store import load_credentials, save_credentials

router = APIRouter(prefix="/connectors/google_drive", tags=["Google Drive Connector"])
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.metadata.readonly"


def _drive_service(user_id: str):
    payload = load_credentials(user_id, "google_drive")
    if not payload:
        raise HTTPException(status_code=409, detail="Google Drive is not connected for this CHERRY AI account.")
    scopes = payload.get("scopes") or []
    if DRIVE_SCOPE not in scopes:
        raise HTTPException(status_code=403, detail="Drive connection lacks metadata-read permission. Reconnect the connector.")
    credentials = Credentials(token=payload.get("token"), refresh_token=payload.get("refresh_token"),
        token_uri=payload.get("token_uri"), client_id=payload.get("client_id"),
        client_secret=payload.get("client_secret"), scopes=scopes,
        expiry=datetime.fromisoformat(payload["expiry"]) if payload.get("expiry") else None)
    if not credentials.valid:
        if not credentials.expired or not credentials.refresh_token:
            raise HTTPException(status_code=401, detail="Drive authorization expired. Reconnect the connector.")
        try:
            credentials.refresh(GoogleAuthRequest())
            refreshed = dict(payload)
            refreshed.update({"token": credentials.token, "refresh_token": credentials.refresh_token or payload.get("refresh_token"),
                "expiry": credentials.expiry.isoformat() if credentials.expiry else None,
                "scopes": list(credentials.scopes or scopes)})
            save_credentials(user_id, "google_drive", refreshed, list(credentials.scopes or scopes))
        except Exception as exc:
            raise HTTPException(status_code=502, detail="Could not refresh Drive authorization.") from exc
    try:
        return build("drive", "v3", credentials=credentials, cache_discovery=False)
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Could not initialize Google Drive service.") from exc


class DriveSearchRequest(BaseModel):
    query: str = Field(default="", max_length=500)
    count: int = Field(default=10, ge=1, le=25)
    page_token: str | None = Field(default=None, max_length=2000)


@router.post("/search")
def search_files(req: DriveSearchRequest, authorization: str | None = Header(default=None)):
    account = _account(authorization)
    query = (req.query or "").strip()
    if any(ord(ch) < 32 for ch in query):
        raise HTTPException(status_code=422, detail="Drive search query contains invalid characters.")
    # Escape Google Drive query literal quoting; constrain results to files visible to
    # the authenticated Google account and exclude trashed items.
    escaped = query.replace("\\", "\\\\").replace("'", "\\'")
    q = "trashed = false"
    if escaped:
        q += f" and name contains '{escaped}'"
    service = _drive_service(account["user_id"])
    try:
        result = service.files().list(q=q, pageSize=req.count, pageToken=req.page_token,
            fields="nextPageToken,files(id,name,mimeType,size,modifiedTime,webViewLink,description)",
            orderBy="modifiedTime desc").execute()
        files = []
        for item in result.get("files", [])[:req.count]:
            size = item.get("size")
            files.append({"id": item.get("id"), "name": (item.get("name") or "")[:500],
                "mime_type": item.get("mimeType"), "size": int(size) if size and str(size).isdigit() else None,
                "modified_time": item.get("modifiedTime"), "web_view_link": item.get("webViewLink"),
                "description": (item.get("description") or "")[:1000]})
        return {"success": True, "account_id": account["user_id"], "count": len(files),
            "files": files, "next_page_token": result.get("nextPageToken")}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Google Drive search failed.") from exc


@router.get("/files/{file_id}")
def read_file_metadata(file_id: str, authorization: str | None = Header(default=None)):
    account = _account(authorization)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", file_id):
        raise HTTPException(status_code=422, detail="Invalid Google Drive file ID.")
    service = _drive_service(account["user_id"])
    try:
        item = service.files().get(fileId=file_id,
            fields="id,name,mimeType,size,modifiedTime,webViewLink,description,owners(displayName,emailAddress)").execute()
        size = item.get("size")
        return {"success": True, "account_id": account["user_id"], "file": {
            "id": item.get("id"), "name": (item.get("name") or "")[:500],
            "mime_type": item.get("mimeType"), "size": int(size) if size and str(size).isdigit() else None,
            "modified_time": item.get("modifiedTime"), "web_view_link": item.get("webViewLink"),
            "description": (item.get("description") or "")[:1000],
            "owners": [{"display_name": (owner.get("displayName") or "")[:200],
                "email": (owner.get("emailAddress") or "")[:254]} for owner in item.get("owners", [])[:10]]}}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Google Drive metadata read failed.") from exc
