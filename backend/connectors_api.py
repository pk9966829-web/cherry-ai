"""Account-scoped external connector catalog, status, and disconnect endpoints."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header

from identity_api import _account
from connectors_token_store import connection_metadata
from connectors_oauth_api import revoke_connector
from fastapi import HTTPException

router = APIRouter(prefix="/connectors", tags=["External Connectors"])

_CONNECTORS: tuple[dict[str, Any], ...] = (
    {
        "id": "google_gmail",
        "name": "Gmail",
        "provider": "google",
        "category": "email",
        "status": "available",
        "capabilities": ["email.search", "email.read_metadata", "email.send"],
        "consent_scopes": [
            "https://www.googleapis.com/auth/gmail.readonly",
            "https://www.googleapis.com/auth/gmail.send",
        ],
        "requires_explicit_action_confirmation": True,
    },
    {
        "id": "google_calendar",
        "name": "Google Calendar",
        "provider": "google",
        "category": "calendar",
        "status": "available",
        "capabilities": ["calendar.read", "calendar.create", "calendar.update"],
        "consent_scopes": [
            "https://www.googleapis.com/auth/calendar.events",
        ],
        "requires_explicit_action_confirmation": True,
    },
    {
        "id": "google_drive",
        "name": "Google Drive",
        "provider": "google",
        "category": "files",
        "status": "available",
        "capabilities": ["files.search", "files.read_metadata"],
        "consent_scopes": [
            "https://www.googleapis.com/auth/drive.metadata.readonly",
        ],
        "requires_explicit_action_confirmation": True,
    },
)


def connector_catalog() -> list[dict[str, Any]]:
    """Return defensive copies of public connector metadata."""
    return [dict(item, capabilities=list(item["capabilities"]),
                 consent_scopes=list(item["consent_scopes"]))
            for item in _CONNECTORS]


@router.get("/catalog")
def get_connector_catalog(authorization: str | None = Header(default=None)):
    account = _account(authorization)
    return {
        "success": True,
        "account_id": account["user_id"],
        "connectors": connector_catalog(),
    }


@router.get("/status")
def get_connector_status(authorization: str | None = Header(default=None)):
    """Return account-safe connection status; never expose token material."""
    account = _account(authorization)
    saved = connection_metadata(account["user_id"])
    return {
        "success": True,
        "account_id": account["user_id"],
        "connections": [
            {"connector_id": item["id"], **saved.get(item["id"], {"status": "not_connected"})}
            for item in connector_catalog()
        ],
    }





_CONNECTOR_OPERATION_POLICY = {
    "google_gmail": {
        "search": {"access": "read", "confirmation_required": False},
        "read_message": {"access": "read", "confirmation_required": False},
        "send": {"access": "write", "confirmation_required": True},
    },
    "google_calendar": {
        "list_events": {"access": "read", "confirmation_required": False},
        "create_event": {"access": "write", "confirmation_required": True},
        "update_event": {"access": "write", "confirmation_required": True},
    },
    "google_drive": {
        "search": {"access": "read", "confirmation_required": False},
        "read_metadata": {"access": "read", "confirmation_required": False},
    },
}


@router.get("/capabilities")
def get_connector_capabilities(authorization: str | None = Header(default=None)):
    """Expose only the supported operation/policy matrix for the signed-in account."""
    account = _account(authorization)
    connected = connection_metadata(account["user_id"])
    return {
        "success": True,
        "connectors": [
            {
                "connector_id": connector["id"],
                "status": connected.get(connector["id"], {}).get("status", "not_connected"),
                "operations": [
                    {"name": operation, **policy}
                    for operation, policy in _CONNECTOR_OPERATION_POLICY[connector["id"]].items()
                ],
            }
            for connector in connector_catalog()
        ],
    }


@router.delete("/connections/{connector_id}")
def disconnect_connector(connector_id: str, authorization: str | None = Header(default=None)):
    """Disconnect only the authenticated account's credential record."""
    account = _account(authorization)
    if connector_id not in {item["id"] for item in _CONNECTORS}:
        raise HTTPException(status_code=404, detail="Unknown connector.")
    try:
        removed = revoke_connector(account["user_id"], connector_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {
        "success": True,
        "account_id": account["user_id"],
        "connector_id": connector_id,
        "disconnected": True,
        "credential_removed": removed,
    }
