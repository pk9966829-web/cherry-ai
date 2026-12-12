"""Account-authenticated, user-controlled personal memory API for CHERRY AI."""
from __future__ import annotations

import hashlib
import re
from typing import Any, Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

import identity_api
from identity_store import IdentityError
from companion_brain import (
    _save_memory_candidates,
    delete_companion_memory,
    delete_all_companion_memories,
    get_companion_memories,
    get_memory_settings,
    set_memory_enabled,
)

router = APIRouter(prefix="/personal-memory", tags=["CHERRY Personal Memory"])


class MemorySettingsRequest(BaseModel):
    enabled: bool


class MemoryWriteRequest(BaseModel):
    content: str = Field(min_length=3, max_length=300)
    category: Literal["preference", "goal", "project", "workflow", "other"] = "other"
    retention_days: int | None = Field(default=None, ge=1, le=365)


class MemoryCommandRequest(BaseModel):
    command: str = Field(min_length=3, max_length=500)


class ClearMemoryRequest(BaseModel):
    confirm: bool


def _account(authorization: str | None) -> dict[str, Any]:
    scheme, separator, token = (authorization or "").partition(" ")
    if not separator or scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(status_code=401, detail="Sign in to manage personal memory.")
    try:
        return identity_api.store.authenticate(token.strip())
    except IdentityError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


def _memory_key(content: str) -> str:
    digest = hashlib.sha256(" ".join(content.split()).casefold().encode("utf-8")).hexdigest()[:24]
    return f"user_note_{digest}"


def _normalized(content: str) -> str:
    return " ".join(content.split()).casefold().strip()


def _memory_expiry(retention_days: int | None) -> str | None:
    if retention_days is None:
        return None
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) + timedelta(days=retention_days)).isoformat()


@router.get("/settings")
def read_memory_settings(authorization: str | None = Header(default=None)):
    account = _account(authorization)
    return {"success": True, "settings": get_memory_settings(account["user_id"])}


@router.put("/settings")
def update_memory_settings(
    request: MemorySettingsRequest,
    authorization: str | None = Header(default=None),
):
    account = _account(authorization)
    return {
        "success": True,
        "settings": set_memory_enabled(account["user_id"], request.enabled),
    }


@router.get("")
def list_personal_memories(
    limit: int = 50,
    authorization: str | None = Header(default=None),
):
    account = _account(authorization)
    safe_limit = max(1, min(int(limit), 50))
    return {
        "success": True,
        "settings": get_memory_settings(account["user_id"]),
        "memories": get_companion_memories(limit=safe_limit, user_id=account["user_id"]),
    }


@router.post("")
def create_personal_memory(
    request: MemoryWriteRequest,
    authorization: str | None = Header(default=None),
):
    account = _account(authorization)
    content = " ".join(request.content.split()).strip()
    saved = _save_memory_candidates(
        [{"key": _memory_key(content), "category": request.category, "content": content, "source": "manual", "confidence": 1.0, "expires_at": _memory_expiry(request.retention_days)}],
        user_id=account["user_id"],
    )
    if saved != 1:
        raise HTTPException(
            status_code=422,
            detail="This memory is invalid or contains information CHERRY AI is not allowed to store.",
        )
    return {"success": True, "memories": get_companion_memories(user_id=account["user_id"])}


@router.post("/command")
def run_memory_command(
    request: MemoryCommandRequest,
    authorization: str | None = Header(default=None),
):
    """Handle literal Remember/Forget commands without an LLM interpreting account data."""
    account = _account(authorization)
    raw = " ".join(request.command.split()).strip()
    remember = re.fullmatch(r"(?:please\s+)?remember(?:\s+that)?\s*[:,-]?\s*(.+)", raw, re.I)
    forget = re.fullmatch(r"(?:please\s+)?forget(?:\s+that)?\s*[:,-]?\s*(.+)", raw, re.I)

    if remember:
        if not get_memory_settings(account["user_id"])["enabled"]:
            return {
                "success": False,
                "action": "remember",
                "reason": "memory_disabled",
                "message": "Personal Memory is off. Enable it in settings before using conversational Remember commands.",
            }
        content = remember.group(1).strip().rstrip(".")
        if len(content) < 3 or len(content) > 300:
            raise HTTPException(status_code=422, detail="Remember command content must be 3–300 characters.")
        saved = _save_memory_candidates(
            [{"key": _memory_key(content), "category": "other", "content": content, "source": "conversation", "confidence": 0.95}],
            user_id=account["user_id"],
        )
        if saved != 1:
            raise HTTPException(status_code=422, detail="This content is invalid or contains sensitive information.")
        return {"success": True, "action": "remember", "message": "Saved that memory.", "memory": next(
            item for item in get_companion_memories(user_id=account["user_id"])
            if item["memory_key"] == _memory_key(content)
        )}

    if forget:
        target = _normalized(forget.group(1).rstrip("."))
        if len(target) < 3:
            raise HTTPException(status_code=422, detail="Specify the memory text to forget.")
        matches = [
            item for item in get_companion_memories(user_id=account["user_id"])
            if _normalized(item["content"]) == target
        ]
        if len(matches) != 1:
            return {
                "success": False,
                "action": "forget",
                "reason": "not_found" if not matches else "ambiguous",
                "message": "I couldn't find one exact matching memory. Open the memory manager to review and delete it.",
            }
        removed = delete_companion_memory(matches[0]["id"], user_id=account["user_id"])
        return {"success": bool(removed), "action": "forget", "deleted": bool(removed),
                "message": "Deleted that memory." if removed else "Memory was not deleted."}

    return {
        "success": False,
        "reason": "unsupported_command",
        "message": "Use a direct command such as ‘Remember that I prefer concise answers’ or ‘Forget that I prefer concise answers’.",
    }


@router.put("/{memory_id}")
def update_personal_memory(
    memory_id: int,
    request: MemoryWriteRequest,
    authorization: str | None = Header(default=None),
):
    account = _account(authorization)
    user_id = account["user_id"]
    current = next(
        (item for item in get_companion_memories(user_id=user_id) if item["id"] == memory_id),
        None,
    )
    if current is None:
        raise HTTPException(status_code=404, detail="Memory not found.")
    content = " ".join(request.content.split()).strip()
    saved = _save_memory_candidates(
        [{"key": current["memory_key"], "category": request.category, "content": content, "source": "manual", "confidence": 1.0, "expires_at": _memory_expiry(request.retention_days)}],
        user_id=user_id,
    )
    if saved != 1:
        raise HTTPException(
            status_code=422,
            detail="This memory is invalid or contains information CHERRY AI is not allowed to store.",
        )
    return {"success": True, "memory": next(
        item for item in get_companion_memories(user_id=user_id) if item["memory_key"] == current["memory_key"]
    )}



@router.delete("/all")
def clear_all_personal_memories(
    request: ClearMemoryRequest,
    authorization: str | None = Header(default=None),
):
    """Require an explicit confirmation before clearing only this account's memories."""
    account = _account(authorization)
    if request.confirm is not True:
        raise HTTPException(status_code=422, detail="Explicit confirmation is required to clear personal memory.")
    deleted_count = delete_all_companion_memories(account["user_id"])
    return {"success": True, "deleted": True, "deleted_count": deleted_count}


@router.delete("/{memory_id}")
def remove_personal_memory(
    memory_id: int,
    authorization: str | None = Header(default=None),
):
    account = _account(authorization)
    if not delete_companion_memory(memory_id, user_id=account["user_id"]):
        raise HTTPException(status_code=404, detail="Memory not found.")
    return {"success": True, "deleted": True, "memory_id": memory_id}

