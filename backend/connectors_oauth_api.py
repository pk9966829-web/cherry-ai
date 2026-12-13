"""Google OAuth authorization-code flow with PKCE for account-scoped connectors."""
from __future__ import annotations

import hashlib
import os
import secrets
import sqlite3
import time
from contextlib import closing
from urllib.parse import urlencode
from fastapi import APIRouter, Header, HTTPException, Query
from google_auth_oauthlib.flow import Flow
from google.oauth2.credentials import Credentials
from identity_api import _account
from connectors_token_store import save_credentials, load_credentials, disconnect

router = APIRouter(prefix="/connectors/oauth", tags=["External Connector OAuth"])

_CONNECTOR_SCOPES = {
    "google_gmail": [
        "https://www.googleapis.com/auth/gmail.readonly",
        "https://www.googleapis.com/auth/gmail.send",
    ],
    "google_calendar": ["https://www.googleapis.com/auth/calendar.events"],
    "google_drive": ["https://www.googleapis.com/auth/drive.metadata.readonly"],
}



def validate_granted_scopes(connector_id: str, granted_scopes: list[str] | None) -> list[str]:
    """Fail closed unless Google granted exactly the scopes requested for this connector."""
    requested = _CONNECTOR_SCOPES.get(connector_id)
    if requested is None:
        raise HTTPException(status_code=400, detail="OAuth connector is not supported.")
    if not isinstance(granted_scopes, (list, tuple)) or not granted_scopes:
        raise HTTPException(status_code=403, detail="Google did not return verifiable granted scopes. Reconnect and try again.")
    granted = sorted(set(scope for scope in granted_scopes if isinstance(scope, str) and scope))
    if set(granted) != set(requested):
        raise HTTPException(status_code=403, detail="Granted permissions do not exactly match the connector's requested scopes. No credentials were saved.")
    return granted


def _client_config():
    client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        raise HTTPException(status_code=503, detail="Google OAuth client configuration is missing.")
    return {"web": {
        "client_id": client_id,
        "client_secret": client_secret,
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": [_redirect_uri()],
    }}


def _redirect_uri():
    configured = os.getenv("CHERRY_CONNECTORS_OAUTH_REDIRECT_URI", "").strip()
    if not configured or not configured.startswith("https://"):
        raise HTTPException(status_code=503, detail="Set CHERRY_CONNECTORS_OAUTH_REDIRECT_URI to a public HTTPS callback URL.")
    return configured


def _state_db():
    from connectors_token_store import _connect
    db = _connect()
    db.execute("""CREATE TABLE IF NOT EXISTS connector_oauth_pkce (
        state_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL, connector_id TEXT NOT NULL,
        code_verifier TEXT NOT NULL, expires_at INTEGER NOT NULL)""")
    return db


@router.post("/{connector_id}/start")
def start_oauth(connector_id: str, authorization: str | None = Header(default=None)):
    account = _account(authorization)
    scopes = _CONNECTOR_SCOPES.get(connector_id)
    if scopes is None:
        raise HTTPException(status_code=404, detail="Unknown connector.")
    client_config = _client_config()
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(state.encode()).hexdigest()
    expiry = int(time.time()) + 600
    with closing(_state_db()) as db, db:
        db.execute("DELETE FROM connector_oauth_pkce WHERE expires_at < ?", (int(time.time()),))
        db.execute("INSERT INTO connector_oauth_pkce(state_hash,user_id,connector_id,code_verifier,expires_at) VALUES(?,?,?,?,?)",
                   (digest, account["user_id"], connector_id, verifier, expiry))
    flow = Flow.from_client_config(client_config, scopes=scopes, code_verifier=verifier)
    flow.redirect_uri = _redirect_uri()
    url, returned_state = flow.authorization_url(
        access_type="offline", prompt="consent", include_granted_scopes="true", state=state
    )
    if returned_state != state:
        raise HTTPException(status_code=500, detail="OAuth state generation failed.")
    return {"success": True, "connector_id": connector_id, "authorization_url": url,
            "expires_in": 600, "scopes": scopes}


@router.get("/callback")
def oauth_callback(code: str | None = Query(default=None, min_length=1), state: str | None = Query(default=None, min_length=1),
                  error: str | None = Query(default=None)):
    if error:
        raise HTTPException(status_code=400, detail="Google authorization was denied or cancelled.")
    if not code or not state:
        raise HTTPException(status_code=400, detail="OAuth callback is missing code or state.")
    digest = hashlib.sha256(state.encode()).hexdigest()
    now = int(time.time())
    with closing(_state_db()) as db, db:
        row = db.execute("SELECT user_id,connector_id,code_verifier,expires_at FROM connector_oauth_pkce WHERE state_hash=?",
                         (digest,)).fetchone()
        if row is None:
            raise HTTPException(status_code=400, detail="OAuth state is invalid or already used.")
        db.execute("DELETE FROM connector_oauth_pkce WHERE state_hash=?", (digest,))
    user_id, connector_id, verifier, expires_at = row
    if expires_at < now:
        raise HTTPException(status_code=400, detail="OAuth state expired. Start connection again.")
    scopes = _CONNECTOR_SCOPES.get(connector_id)
    if scopes is None:
        raise HTTPException(status_code=400, detail="OAuth connector is not supported.")
    flow = Flow.from_client_config(_client_config(), scopes=scopes, code_verifier=verifier)
    flow.redirect_uri = _redirect_uri()
    try:
        flow.fetch_token(code=code)
        creds = flow.credentials
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Google token exchange failed. Start connection again.") from exc
    if not creds.token:
        raise HTTPException(status_code=400, detail="Google did not return an access token.")
    granted_scopes = validate_granted_scopes(connector_id, creds.scopes)
    payload = {"token": creds.token, "refresh_token": creds.refresh_token,
               "token_uri": creds.token_uri, "client_id": creds.client_id,
               "client_secret": creds.client_secret, "scopes": granted_scopes,
               "expiry": creds.expiry.isoformat() if creds.expiry else None}
    safe = save_credentials(user_id, connector_id, payload, granted_scopes)
    return {"success": True, **safe, "message": "Google connector authorization completed. You may return to CHERRY AI."}


def revoke_connector(user_id: str, connector_id: str) -> bool:
    """Revoke token at Google before removing its encrypted local record.

    Returns False when there is no credential. Raises on provider failure so the
    caller can preserve the stored record and let the user retry safely.
    """
    payload = load_credentials(user_id, connector_id)
    if payload is None:
        return False
    token = payload.get("refresh_token") or payload.get("token")
    if not token:
        disconnect(user_id, connector_id)
        return True
    import urllib.request
    import urllib.parse
    request = urllib.request.Request(
        "https://oauth2.googleapis.com/revoke",
        data=urllib.parse.urlencode({"token": token}).encode("ascii"),
        headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            if response.status not in (200, 204):
                raise RuntimeError("Google token revocation was not confirmed.")
    except Exception as exc:
        raise RuntimeError("Google token revocation failed; stored credentials were retained.") from exc
    disconnect(user_id, connector_id)
    return True
