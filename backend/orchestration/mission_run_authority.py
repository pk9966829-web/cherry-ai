"""Signed authority envelopes for durable mission-run requests.

A queue job is not execution permission by itself. Only the authenticated API
can mint a signed run request; workers verify the signature and tenant binding
before invoking the existing approval-gated mission orchestrator.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from datetime import datetime, timezone
from typing import Any, Mapping

from .contracts import OrchestrationError, parse_utc_iso, require_id, require_strict_int

_SIGNATURE = re.compile(r"^[0-9a-f]{64}$")
_FIELDS = (
    "schema_version",
    "action",
    "execution_requested",
    "account_id",
    "mission_id",
    "mission_version",
    "max_concurrency_override",
    "request_id",
    "issued_at",
)


def _secret(secret: str | None = None) -> bytes:
    value = (secret if secret is not None else os.getenv("VOSI_MISSION_RUN_SIGNING_KEY", "")).strip()
    if len(value) < 32:
        raise OrchestrationError(
            "Mission run signing is disabled until VOSI_MISSION_RUN_SIGNING_KEY contains at least 32 characters."
        )
    return value.encode("utf-8")


def _canonical(fields: Mapping[str, Any]) -> bytes:
    return json.dumps(
        {name: fields[name] for name in _FIELDS},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def sign_mission_run_request(
    *,
    account_id: str,
    mission_id: str,
    mission_version: int,
    request_id: str,
    max_concurrency_override: int | None = None,
    secret: str | None = None,
    issued_at: str | None = None,
) -> dict[str, Any]:
    account = require_id(account_id, "account_id")
    mission = require_id(mission_id, "mission_id")
    request = require_id(request_id, "request_id")
    version = require_strict_int(mission_version, "mission_version", minimum=1, maximum=2**63 - 1)
    if max_concurrency_override is not None:
        require_strict_int(max_concurrency_override, "max_concurrency_override", minimum=1, maximum=16)
    fields: dict[str, Any] = {
        "schema_version": 1,
        "action": "mission.run_requested",
        "execution_requested": True,
        "account_id": account,
        "mission_id": mission,
        "mission_version": version,
        "max_concurrency_override": max_concurrency_override,
        "request_id": request,
        "issued_at": issued_at or datetime.now(timezone.utc).isoformat(),
    }
    signature = hmac.new(_secret(secret), _canonical(fields), hashlib.sha256).hexdigest()
    return {**fields, "signature": signature}


def verify_mission_run_request(
    payload: Mapping[str, Any],
    *,
    secret: str | None = None,
) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise OrchestrationError("Mission run request must be an object.")
    if any(name not in payload for name in (*_FIELDS, "signature")):
        raise OrchestrationError("Mission run request is missing required authority fields.")
    fields = {name: payload[name] for name in _FIELDS}
    if fields["schema_version"] != 1 or fields["action"] != "mission.run_requested":
        raise OrchestrationError("Unsupported mission run request contract.")
    if fields["execution_requested"] is not True:
        raise OrchestrationError("Mission run request does not explicitly authorize execution.")
    require_id(fields["account_id"], "account_id")
    require_id(fields["mission_id"], "mission_id")
    require_id(fields["request_id"], "request_id")
    require_strict_int(fields["mission_version"], "mission_version", minimum=1, maximum=2**63 - 1)
    if fields["max_concurrency_override"] is not None:
        require_strict_int(fields["max_concurrency_override"], "max_concurrency_override", minimum=1, maximum=16)
    issued = parse_utc_iso(fields["issued_at"], "issued_at")
    age_seconds = (datetime.now(timezone.utc) - issued).total_seconds()
    if age_seconds < -30 or age_seconds > 900:
        raise OrchestrationError("Mission run request signature has expired or is not yet valid.")
    supplied = payload["signature"]
    if not isinstance(supplied, str) or not _SIGNATURE.fullmatch(supplied):
        raise OrchestrationError("Mission run request signature is malformed.")
    expected = hmac.new(_secret(secret), _canonical(fields), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(supplied, expected):
        raise OrchestrationError("Mission run request signature is invalid.")
    return {**fields, "signature": supplied}
