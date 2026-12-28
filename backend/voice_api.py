"""Authenticated tap-to-talk voice turns for paired VOSI Android and desktop companions.

Each platform performs speech recognition and speech playback locally; only the recognized
transcript is sent to this API. Raw microphone audio is not uploaded by this module.
"""
import os
import uuid
from typing import Any

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

import agent_api
from agent_runtime import AgentRuntimeError
from companion_brain import answer_companion
from database import get_active_task, get_recent_interactions, save_interaction
from account_companion_store import claim_voice_request, complete_voice_request, get_recent_turns, release_voice_request, save_turn
from companion_core_api import _paired_account_device

router = APIRouter(prefix="/companion", tags=["VOSI Companion Voice"])


class VoiceTurnRequest(BaseModel):
    transcript: str = Field(min_length=1, max_length=4000)
    request_id: str | None = Field(default=None, min_length=36, max_length=36)


def _authenticate_voice_device(authorization: str | None) -> dict[str, Any]:
    scheme, separator, token = (authorization or "").partition(" ")
    if not separator or scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(status_code=401, detail="Pair this device with VOSI first.")
    try:
        device = agent_api.devices.authenticate(token.strip())
    except AgentRuntimeError as exc:
        raise HTTPException(status_code=401, detail="The paired-device credential is invalid or revoked.") from exc
    if device.get("platform") not in {"android", "desktop"}:
        raise HTTPException(status_code=403, detail="Voice companion turns are available only to paired Android and desktop devices.")
    return device


@router.post("/voice")
def create_voice_turn(
    request: VoiceTurnRequest,
    authorization: str | None = Header(default=None),
    x_vosi_account_token: str | None = Header(default=None),
):
    """Process one transcript with account-owned history when a session is supplied."""
    transcript = request.transcript.strip()
    if not transcript:
        raise HTTPException(status_code=422, detail="Speak a message before sending it to VOSI.")

    user_id = None
    if x_vosi_account_token:
        device, account = _paired_account_device(
            authorization,
            f"Bearer {x_vosi_account_token.strip()}",
        )
        user_id = account["user_id"]
        recent = get_recent_turns(user_id, limit=8)
        account_tasks = agent_api.runtime.list_tasks(100, user_id=user_id)
        task_state = next(
            (task for task in account_tasks if task["state"] not in {"completed", "failed", "cancelled"}),
            {},
        )
        paired_devices = agent_api.devices.list_devices(user_id=user_id)
    else:
        if os.getenv("VOSI_MULTI_TENANT", "").strip().lower() in {"1", "true", "yes"}:
            raise HTTPException(status_code=401, detail="Sign in to your VOSI account before using shared voice chat.")
        device = _authenticate_voice_device(authorization)
        # Merge legacy non-idempotent turns with durable replay-safe turns.
        # The durable shared-mode rows are written in the same transaction as
        # the idempotency response, so retries cannot create duplicate context.
        legacy_recent = get_recent_interactions(limit=8)
        shared_recent = get_recent_turns("__shared__", limit=8)
        recent = sorted(
            legacy_recent + [
                {
                    "timestamp": turn.get("timestamp"),
                    "question": turn.get("question", ""),
                    "answer": turn.get("answer", ""),
                    "screens_considered": 0,
                    "task": {},
                }
                for turn in shared_recent
            ],
            key=lambda turn: str(turn.get("timestamp") or ""),
        )[-8:]
        task_state = get_active_task() or {}
        paired_devices = agent_api.devices.list_devices()

    request_id = None
    if request.request_id:
        try:
            request_id = str(uuid.UUID(request.request_id))
        except (ValueError, AttributeError) as exc:
            raise HTTPException(status_code=422, detail="Voice request ID must be a valid UUID.") from exc
        try:
            reservation, cached_response = claim_voice_request(
                device.get("device_id", ""), request_id, transcript, user_id=user_id
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if reservation == "completed" and cached_response is not None:
            return cached_response
        if reservation == "processing":
            raise HTTPException(
                status_code=409,
                detail="This voice request is still processing. Retry with the same request ID.",
                headers={"Retry-After": "2"},
            )

    try:
        result = answer_companion(
            transcript,
            recent_interactions=recent,
            task_state=task_state,
            runtime=agent_api.runtime,
            paired_devices=paired_devices,
            origin_device_id=device.get("device_id"),
            user_id=user_id,
            request_id=f"{device.get('device_id', '')}:{request_id}" if request_id else None,
        )
    except Exception as exc:
        if request_id:
            release_voice_request(device.get("device_id", ""), request_id, user_id=user_id)
        # Keep provider/database implementation details out of the companion API.
        # A failed generation must never be recorded as a successful voice turn.
        raise HTTPException(
            status_code=503,
            detail="Voice service is temporarily unavailable. Please try again.",
        ) from exc

    if not isinstance(result, dict):
        if request_id:
            release_voice_request(device.get("device_id", ""), request_id, user_id=user_id)
        raise HTTPException(
            status_code=503,
            detail="Voice service returned an invalid response. Please try again.",
        )
    response_text = str(result.get("understanding") or "I couldn't prepare a response. Please try again.")
    if not result.get("success"):
        if request_id:
            release_voice_request(device.get("device_id", ""), request_id, user_id=user_id)
    elif not request_id:
        if user_id:
            save_turn(user_id, transcript, response_text)
        else:
            save_interaction(transcript, response_text, screens_considered=0, task={}, user_id=None)

    from approval_card import approval_card
    response_payload = {
        "success": bool(result.get("success")),
        "device_id": device.get("device_id"),
        "transcript": transcript,
        "response": response_text[:12000],
        "task": result.get("task_plan"),
        "approval_card": approval_card(result.get("task_plan")),
        "provider": result.get("provider"),
        "memory_count": result.get("memory_count", 0),
        "voice_mode": "tap_to_talk",
    }
    if request_id and result.get("success"):
        try:
            # complete_voice_request persists the response and conversation
            # history together for both account and shared single-tenant mode.
            complete_voice_request(
                device.get("device_id", ""), request_id, transcript, response_payload, user_id=user_id
            )
        except Exception as exc:
            release_voice_request(device.get("device_id", ""), request_id, user_id=user_id)
            raise HTTPException(
                status_code=503,
                detail="Voice response could not be safely saved. Retry the same request.",
            ) from exc
    account_id = user_id or device.get("user_id")
    if account_id:
        try:
            from action_event_bridge import publish_observed_action
            publish_observed_action(
                account_id=account_id,
                action_name="voice.think",
                status="COMPLETED" if result.get("success") else "FAILED",
                description="Answered an Android voice turn" if device.get("platform") == "android" else "Answered a desktop voice turn",
                application="Android" if device.get("platform") == "android" else "Windows",
                agent_id=str(device.get("device_id") or ""),
                source="voice",
                error=None if result.get("success") else "Voice service could not answer.",
            )
        except Exception:
            pass
    return response_payload
