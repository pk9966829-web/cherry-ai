"""Account-scoped Google Calendar operations using encrypted connector credentials."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request as GoogleAuthRequest
from googleapiclient.discovery import build

from identity_api import _account
from connectors_token_store import load_credentials, save_credentials

router = APIRouter(prefix="/connectors/google_calendar", tags=["Google Calendar Connector"])
CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar.events"


def _calendar_service(user_id: str):
    payload = load_credentials(user_id, "google_calendar")
    if not payload:
        raise HTTPException(status_code=409, detail="Google Calendar is not connected for this CHERRY AI account.")
    scopes = payload.get("scopes") or []
    if CALENDAR_SCOPE not in scopes:
        raise HTTPException(status_code=403, detail="Calendar connection lacks event permission. Reconnect the connector.")
    credentials = Credentials(token=payload.get("token"), refresh_token=payload.get("refresh_token"),
        token_uri=payload.get("token_uri"), client_id=payload.get("client_id"),
        client_secret=payload.get("client_secret"), scopes=scopes,
        expiry=datetime.fromisoformat(payload["expiry"]) if payload.get("expiry") else None)
    if not credentials.valid:
        if not credentials.expired or not credentials.refresh_token:
            raise HTTPException(status_code=401, detail="Calendar authorization expired. Reconnect the connector.")
        try:
            credentials.refresh(GoogleAuthRequest())
            refreshed = dict(payload)
            refreshed.update({"token": credentials.token, "refresh_token": credentials.refresh_token or payload.get("refresh_token"),
                "expiry": credentials.expiry.isoformat() if credentials.expiry else None,
                "scopes": list(credentials.scopes or scopes)})
            save_credentials(user_id, "google_calendar", refreshed, list(credentials.scopes or scopes))
        except Exception as exc:
            raise HTTPException(status_code=502, detail="Could not refresh Calendar authorization.") from exc
    try:
        return build("calendar", "v3", credentials=credentials, cache_discovery=False)
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Could not initialize Google Calendar service.") from exc


def _iso_datetime(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError) as exc:
        raise HTTPException(status_code=422, detail="Date/time must be valid ISO 8601.") from exc
    if parsed.tzinfo is None:
        raise HTTPException(status_code=422, detail="Date/time must include a timezone.")
    return parsed.isoformat()


class CalendarEventRequest(BaseModel):
    summary: str = Field(min_length=1, max_length=250)
    description: str = Field(default="", max_length=5000)
    start: str = Field(max_length=64)
    end: str = Field(max_length=64)
    timezone: str = Field(default="UTC", max_length=100)
    confirmed: bool = False


class CalendarUpdateRequest(BaseModel):
    summary: str | None = Field(default=None, max_length=250)
    description: str | None = Field(default=None, max_length=5000)
    start: str | None = Field(default=None, max_length=64)
    end: str | None = Field(default=None, max_length=64)
    timezone: str = Field(default="UTC", max_length=100)
    confirmed: bool = False


@router.get("/events")
def list_events(max_results: int = 10, time_min: str | None = None,
                authorization: str | None = Header(default=None)):
    account = _account(authorization)
    if not 1 <= max_results <= 25:
        raise HTTPException(status_code=422, detail="max_results must be between 1 and 25.")
    service = _calendar_service(account["user_id"])
    params: dict[str, Any] = {"calendarId": "primary", "maxResults": max_results,
        "singleEvents": True, "orderBy": "startTime"}
    if time_min:
        params["timeMin"] = _iso_datetime(time_min)
    try:
        result = service.events().list(**params).execute()
        events = []
        for event in result.get("items", [])[:max_results]:
            events.append({"id": event.get("id"), "summary": (event.get("summary") or "")[:250],
                "description": (event.get("description") or "")[:1000],
                "start": event.get("start", {}), "end": event.get("end", {}),
                "status": event.get("status"), "html_link": event.get("htmlLink")})
        return {"success": True, "account_id": account["user_id"], "count": len(events), "events": events}
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Google Calendar event listing failed.") from exc


@router.post("/events")
def create_event(req: CalendarEventRequest, authorization: str | None = Header(default=None)):
    account = _account(authorization)
    if not req.confirmed:
        raise HTTPException(status_code=403, detail="Creating a calendar event requires explicit user confirmation.")
    start, end = _iso_datetime(req.start), _iso_datetime(req.end)
    if datetime.fromisoformat(end) <= datetime.fromisoformat(start):
        raise HTTPException(status_code=422, detail="Event end must be after its start.")
    service = _calendar_service(account["user_id"])
    body = {"summary": req.summary.strip(), "description": req.description,
        "start": {"dateTime": start, "timeZone": req.timezone},
        "end": {"dateTime": end, "timeZone": req.timezone}}
    try:
        created = service.events().insert(calendarId="primary", body=body).execute()
        return {"success": True, "account_id": account["user_id"], "event_id": created.get("id"),
            "summary": created.get("summary"), "html_link": created.get("htmlLink")}
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Google Calendar event creation failed.") from exc


@router.patch("/events/{event_id}")
def update_event(event_id: str, req: CalendarUpdateRequest,
                 authorization: str | None = Header(default=None)):
    account = _account(authorization)
    if not req.confirmed:
        raise HTTPException(status_code=403, detail="Updating a calendar event requires explicit user confirmation.")
    if not event_id or len(event_id) > 256 or any(ord(ch) < 32 for ch in event_id):
        raise HTTPException(status_code=422, detail="Invalid calendar event ID.")
    body: dict[str, Any] = {}
    if req.summary is not None:
        if not req.summary.strip():
            raise HTTPException(status_code=422, detail="Event summary cannot be empty.")
        body["summary"] = req.summary.strip()
    if req.description is not None:
        body["description"] = req.description
    start = _iso_datetime(req.start) if req.start else None
    end = _iso_datetime(req.end) if req.end else None
    if start:
        body["start"] = {"dateTime": start, "timeZone": req.timezone}
    if end:
        body["end"] = {"dateTime": end, "timeZone": req.timezone}
    if not body:
        raise HTTPException(status_code=422, detail="Provide at least one event field to update.")
    service = _calendar_service(account["user_id"])
    try:
        updated = service.events().patch(calendarId="primary", eventId=event_id, body=body).execute()
        return {"success": True, "account_id": account["user_id"], "event_id": updated.get("id"),
            "summary": updated.get("summary"), "html_link": updated.get("htmlLink")}
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Google Calendar event update failed.") from exc
