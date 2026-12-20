"""Account authentication and opaque encrypted-profile sync for VOSI."""
from __future__ import annotations

import os
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field

from device_registry import DeviceRegistry
from device_sync_store import DeviceSyncStore
from identity_store import IdentityError, IdentityStore

router = APIRouter(prefix="/identity", tags=["VOSI Personal Identity"])
_db_path = Path(os.getenv("VOSI_AGENT_DB_PATH", str(Path(__file__).with_name("vosi_agent.db"))))
store = IdentityStore(_db_path)
devices = DeviceRegistry(_db_path)
sync_store = DeviceSyncStore(_db_path)


class RegisterRequest(BaseModel):
    email: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=10, max_length=256)


class VerifyEmailRequest(BaseModel):
    email: str = Field(min_length=5, max_length=254)
    code: str = Field(min_length=6, max_length=6)


class LoginRequest(BaseModel):
    email: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=1, max_length=256)


class EncryptedProfileRequest(BaseModel):
    expected_revision: int = Field(ge=0)
    encrypted_profile: dict[str, Any]

def _challenge_secret() -> str:
    secret = os.getenv("VOSI_IDENTITY_CHALLENGE_SECRET", "").strip()
    if len(secret) < 32:
        raise HTTPException(status_code=503, detail="VOSI identity verification is not configured. Set VOSI_IDENTITY_CHALLENGE_SECRET.")
    return secret


def _session_token(authorization: str | None) -> str | None:
    scheme, separator, token = (authorization or "").partition(" ")
    return token.strip() if separator and scheme.lower() == "bearer" else None


def _account(authorization: str | None) -> dict[str, Any]:
    try:
        return store.authenticate(_session_token(authorization))
    except IdentityError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


def _send_verification_email(email: str, code: str) -> None:
    host = os.getenv("VOSI_SMTP_HOST", "").strip()
    username = os.getenv("VOSI_SMTP_USERNAME", "").strip()
    password = os.getenv("VOSI_SMTP_PASSWORD", "")
    sender = os.getenv("VOSI_SMTP_FROM", username).strip()
    port = int(os.getenv("VOSI_SMTP_PORT", "587"))
    if not host or not username or not password or not sender:
        raise HTTPException(status_code=503, detail="Email delivery is not configured. Set VOSI_SMTP_HOST, VOSI_SMTP_PORT, VOSI_SMTP_USERNAME, VOSI_SMTP_PASSWORD and VOSI_SMTP_FROM.")
    message = EmailMessage()
    message["Subject"] = "Verify your VOSI account"
    message["From"] = sender
    message["To"] = email
    message.set_content(
        "Your VOSI verification code is: " + code +
        "\n\nThis code expires in 10 minutes. If you did not create a VOSI account, ignore this email."
    )
    try:
        with smtplib.SMTP(host, port, timeout=15) as server:
            server.starttls(context=ssl.create_default_context())
            server.login(username, password)
            server.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        raise HTTPException(status_code=502, detail="VOSI could not send the verification email. Check the SMTP configuration.") from exc


def _raise_identity(exc: IdentityError):
    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/register")
def register_account(request: RegisterRequest):
    try:
        challenge_secret = _challenge_secret()
        if not all(os.getenv(key, "").strip() for key in (
            "VOSI_SMTP_HOST", "VOSI_SMTP_USERNAME", "VOSI_SMTP_PASSWORD",
            "VOSI_SMTP_FROM",
        )):
            raise HTTPException(status_code=503, detail="VOSI email delivery is not configured.")
        user, code = store.create_account(request.email, request.password, challenge_secret)
        try:
            _send_verification_email(user["email"], code)
        except HTTPException:
            store.delete_unverified_account(user["email"])
            raise
        return {"success": True, "account": user, "verification_required": True, "message": "Check your email for a six-digit verification code."}
    except IdentityError as exc:
        _raise_identity(exc)


@router.post("/verify-email")
def verify_account_email(request: VerifyEmailRequest):
    try:
        account = store.verify_email(request.email, request.code, _challenge_secret())
        return {"success": True, "account": account, "message": "Email verified. You can now sign in to VOSI."}
    except IdentityError as exc:
        _raise_identity(exc)


@router.post("/login")
def login_account(request: LoginRequest):
    try:
        account, token = store.login(request.email, request.password)
        return {"success": True, "account": account, "access_token": token, "token_type": "bearer"}
    except IdentityError as exc:
        _raise_identity(exc)


@router.post("/logout")
def logout_account(authorization: str | None = Header(default=None)):
    account = _account(authorization)
    token = _session_token(authorization)
    store.revoke_session(token)
    return {"success": True, "user_id": account["user_id"], "logged_out": True}


@router.get("/me")
def get_current_account(authorization: str | None = Header(default=None)):
    account = _account(authorization)
    return {"success": True, "account": {
        "user_id": account["user_id"], "email": account["email"],
        "email_verified": account["email_verified"],
        "session_expires_at": account["session_expires_at"],
    }}


@router.post("/devices/link")
def link_current_device(
    device_id: str = Query(min_length=16, max_length=64),
    authorization: str | None = Header(default=None),
    x_vosi_device_token: str | None = Header(default=None),
):
    account = _account(authorization)
    try:
        device = devices.authenticate(x_vosi_device_token)
        if device["device_id"] != device_id:
            raise IdentityError("Device token does not match the requested device.", 403)
        store.link_device(account["user_id"], device_id)
        sync_store.publish(
            account["user_id"], "device.linked", device_id,
            f"device.linked:{device_id}", {"platform": device["platform"], "label": device["label"]},
        )
        return {"success": True, "device": {"device_id": device_id, "platform": device["platform"], "label": device["label"]}}
    except IdentityError as exc:
        _raise_identity(exc)
    except Exception as exc:
        from agent_runtime import AgentRuntimeError
        if isinstance(exc, AgentRuntimeError):
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        raise


@router.get("/devices")
def list_linked_devices(authorization: str | None = Header(default=None)):
    account = _account(authorization)
    return {"success": True, "devices": store.list_devices(account["user_id"])}


@router.delete("/devices/{device_id}")
def unlink_current_device(device_id: str, authorization: str | None = Header(default=None)):
    account = _account(authorization)
    try:
        linked_device = next(
            (item for item in devices.list_devices(user_id=account["user_id"])
             if item["device_id"] == device_id), None,
        )
        store.revoke_linked_device(account["user_id"], device_id)
        if linked_device:
            sync_store.publish(
                account["user_id"], "device.unlinked", device_id,
                f"device.unlinked:{device_id}",
                {"platform": linked_device["platform"], "label": linked_device["label"]},
            )
        return {"success": True, "device_id": device_id, "revoked": True}
    except IdentityError as exc:
        _raise_identity(exc)


@router.get("/profile")
def get_encrypted_profile(authorization: str | None = Header(default=None)):
    account = _account(authorization)
    return {"success": True, **store.get_profile(account["user_id"])}


def _validate_encrypted_profile_envelope(envelope: Any) -> dict[str, Any]:
    """Validate the opaque client-encrypted profile before persistence."""
    import base64
    import json

    if not isinstance(envelope, dict) or set(envelope) - {"version", "algorithm", "nonce", "ciphertext", "key_id"}:
        raise HTTPException(status_code=422, detail="Encrypted profile envelope contains unsupported fields.")
    if type(envelope.get("version")) is not int or envelope["version"] != 1:
        raise HTTPException(status_code=422, detail="Profile envelope version is unsupported.")
    if envelope.get("algorithm") != "AES-256-GCM":
        raise HTTPException(status_code=422, detail="Profile must use the supported AES-256-GCM algorithm.")
    nonce_text, ciphertext_text = envelope.get("nonce"), envelope.get("ciphertext")
    if not isinstance(nonce_text, str) or not isinstance(ciphertext_text, str):
        raise HTTPException(status_code=422, detail="Profile nonce and ciphertext must be base64 strings.")
    if len(nonce_text) > 32 or len(ciphertext_text) > 43692:
        raise HTTPException(status_code=422, detail="Encrypted profile envelope exceeds the permitted size.")
    try:
        nonce = base64.b64decode(nonce_text, validate=True)
        ciphertext = base64.b64decode(ciphertext_text, validate=True)
        encoded = json.dumps(envelope, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (ValueError, TypeError, UnicodeError):
        raise HTTPException(status_code=422, detail="Profile envelope contains invalid encoded or JSON data.")
    if len(encoded) > 33000 or len(nonce) != 12 or not 16 <= len(ciphertext) <= 32768:
        raise HTTPException(status_code=422, detail="Encrypted profile nonce or ciphertext has an invalid size.")
    if "key_id" in envelope and (
        not isinstance(envelope["key_id"], str) or not 1 <= len(envelope["key_id"]) <= 80
    ):
        raise HTTPException(status_code=422, detail="Profile key identifier is invalid.")
    return envelope


@router.put("/profile")
def save_encrypted_profile(request: EncryptedProfileRequest, authorization: str | None = Header(default=None)):
    account = _account(authorization)
    envelope = _validate_encrypted_profile_envelope(request.encrypted_profile)
    try:
        saved = store.put_profile(account["user_id"], request.expected_revision, envelope)
        sync_store.publish(
            account["user_id"], "profile.updated", "profile",
            f"profile.revision:{saved['revision']}", {"revision": saved["revision"]},
        )
        return {"success": True, **saved}
    except IdentityError as exc:
        _raise_identity(exc)
