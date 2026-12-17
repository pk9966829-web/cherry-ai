"""Strict, account-bound contracts for delegated CHERRY AI specialist work.

This module validates proposals and results only. It does not execute tools, grant
capabilities, approve actions, or replace AgentRuntime's device/approval/receipt gates.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from agent_runtime import CAPABILITIES

SPECIALIST_ROLES = {
    "researcher",
    "software_engineer",
    "productivity",
    "device_operator",
    "writer",
}
MAX_WORK_ORDER_TTL = timedelta(minutes=30)
MAX_STEPS = 5
MAX_ATTEMPTS = 2
MAX_DELIVERABLES = 8
MAX_RESULT_CHARS = 6000
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,99}$")
_SHA256 = re.compile(r"^[a-f0-9]{64}$")


class WorkOrderValidationError(ValueError):
    """Raised when a delegated work order or result violates its contract."""


def _timestamp(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or len(value) > 64:
        raise WorkOrderValidationError(f"{field} must be an ISO-8601 timestamp.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise WorkOrderValidationError(f"{field} must be an ISO-8601 timestamp.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise WorkOrderValidationError(f"{field} must include a timezone.")
    return parsed.astimezone(timezone.utc)


def _now(value: datetime | None = None) -> datetime:
    current = value or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise WorkOrderValidationError("Current time must include a timezone.")
    return current.astimezone(timezone.utc)


def _parent_capability_targets(task: Mapping[str, Any]) -> set[tuple[str, str]]:
    steps = task.get("steps")
    if not isinstance(steps, list) or not steps or len(steps) > 30:
        raise WorkOrderValidationError("Parent task must contain 1 to 30 validated steps.")
    grants: set[tuple[str, str]] = set()
    for step in steps:
        if not isinstance(step, Mapping):
            raise WorkOrderValidationError("Parent task contains an invalid step.")
        capability = step.get("capability")
        platform = step.get("target_platform")
        if (not isinstance(capability, str) or capability not in CAPABILITIES
                or not isinstance(platform, str) or platform not in CAPABILITIES[capability]["platforms"]):
            raise WorkOrderValidationError("Parent task contains an unsupported capability/platform pair.")
        grants.add((capability, platform))
    return grants


def create_work_order(
    task: Mapping[str, Any],
    *,
    specialist: str,
    requested_capabilities: list[str],
    deliverables: list[str],
    expires_at: str,
    max_steps: int = 3,
    max_attempts: int = 1,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Create a bounded proposal contract; permissions can only narrow the parent task."""
    if not isinstance(task, Mapping):
        raise WorkOrderValidationError("A validated parent task is required.")
    task_id = task.get("task_id")
    account_id = task.get("owner_user_id")
    if not isinstance(task_id, str) or not _ID.fullmatch(task_id):
        raise WorkOrderValidationError("Parent task ID is invalid.")
    if not isinstance(account_id, str) or not account_id.strip() or len(account_id) > 128:
        raise WorkOrderValidationError("Delegated work requires an account-bound parent task.")
    if not isinstance(specialist, str) or specialist not in SPECIALIST_ROLES:
        raise WorkOrderValidationError("Specialist role is not allow-listed.")
    if not isinstance(max_steps, int) or isinstance(max_steps, bool) or not 1 <= max_steps <= MAX_STEPS:
        raise WorkOrderValidationError("max_steps must be between 1 and 5.")
    if not isinstance(max_attempts, int) or isinstance(max_attempts, bool) or not 1 <= max_attempts <= MAX_ATTEMPTS:
        raise WorkOrderValidationError("max_attempts must be between 1 and 2.")

    parent_capabilities = {capability for capability, _platform in _parent_capability_targets(task)}
    if (not isinstance(requested_capabilities, list) or len(requested_capabilities) > len(CAPABILITIES)
            or any(not isinstance(item, str) for item in requested_capabilities)
            or len(set(requested_capabilities)) != len(requested_capabilities)):
        raise WorkOrderValidationError("Requested capabilities must be a unique list.")
    requested = set(requested_capabilities)
    if not requested.issubset(parent_capabilities):
        raise WorkOrderValidationError("Specialist capabilities cannot exceed the parent task's capabilities.")

    if (not isinstance(deliverables, list) or not 1 <= len(deliverables) <= MAX_DELIVERABLES
            or any(not isinstance(item, str) or not item.strip() or len(item.strip()) > 200 for item in deliverables)
            or len({item.strip().casefold() for item in deliverables}) != len(deliverables)):
        raise WorkOrderValidationError("Provide 1 to 8 unique, bounded deliverables.")

    current = _now(now)
    expiry = _timestamp(expires_at, "expires_at")
    if expiry <= current or expiry > current + MAX_WORK_ORDER_TTL:
        raise WorkOrderValidationError("Work order expiry must be in the next 30 minutes.")

    return {
        "schema_version": 1,
        "work_order_id": uuid.uuid4().hex,
        "task_id": task_id,
        "account_id": account_id,
        "specialist": specialist,
        "allowed_capabilities": sorted(requested),
        "deliverables": [item.strip() for item in deliverables],
        "issued_at": current.isoformat(),
        "expires_at": expiry.isoformat(),
        "max_steps": max_steps,
        "max_attempts": max_attempts,
        "status": "assigned",
        "execution_policy": "propose-through-agent-runtime-only",
    }


def validate_work_order(
    order: Mapping[str, Any],
    *,
    task: Mapping[str, Any],
    now: datetime | None = None,
) -> dict[str, Any]:
    """Revalidate a received order against the live parent task and expiry."""
    if not isinstance(order, Mapping):
        raise WorkOrderValidationError("Work order must be an object.")
    required = {
        "schema_version", "work_order_id", "task_id", "account_id", "specialist",
        "allowed_capabilities", "deliverables", "issued_at", "expires_at",
        "max_steps", "max_attempts", "status", "execution_policy",
    }
    if set(order) != required:
        raise WorkOrderValidationError("Work order fields do not match the supported schema.")
    if order["schema_version"] != 1 or order["execution_policy"] != "propose-through-agent-runtime-only":
        raise WorkOrderValidationError("Work order schema or execution policy is unsupported.")
    if order["status"] != "assigned":
        raise WorkOrderValidationError("Work order is not available for execution.")
    if not isinstance(order["work_order_id"], str) or not re.fullmatch(r"[a-f0-9]{32}", order["work_order_id"]):
        raise WorkOrderValidationError("Work order ID is invalid.")
    if order["task_id"] != task.get("task_id") or order["account_id"] != task.get("owner_user_id"):
        raise WorkOrderValidationError("Work order does not belong to this parent task and account.")
    if not isinstance(order["specialist"], str) or order["specialist"] not in SPECIALIST_ROLES:
        raise WorkOrderValidationError("Specialist role is not allow-listed.")
    issued = _timestamp(order["issued_at"], "issued_at")
    expiry = _timestamp(order["expires_at"], "expires_at")
    current = _now(now)
    if issued > current or expiry <= current or expiry <= issued or expiry > issued + MAX_WORK_ORDER_TTL:
        raise WorkOrderValidationError("Work order is expired or has an invalid lease.")
    if not isinstance(order["max_steps"], int) or isinstance(order["max_steps"], bool) or not 1 <= order["max_steps"] <= MAX_STEPS:
        raise WorkOrderValidationError("Work order step limit is invalid.")
    if not isinstance(order["max_attempts"], int) or isinstance(order["max_attempts"], bool) or not 1 <= order["max_attempts"] <= MAX_ATTEMPTS:
        raise WorkOrderValidationError("Work order attempt limit is invalid.")
    capabilities = order["allowed_capabilities"]
    if (not isinstance(capabilities, list) or len(set(capabilities)) != len(capabilities)
            or any(not isinstance(item, str) for item in capabilities)
            or not set(capabilities).issubset({capability for capability, _platform in _parent_capability_targets(task)})):
        raise WorkOrderValidationError("Work order capability grant exceeds the parent task.")
    deliverables = order["deliverables"]
    if (not isinstance(deliverables, list) or not 1 <= len(deliverables) <= MAX_DELIVERABLES
            or any(not isinstance(item, str) or not item.strip() or len(item) > 200 for item in deliverables)):
        raise WorkOrderValidationError("Work order deliverables are invalid.")
    return dict(order)


def validate_work_result(
    result: Mapping[str, Any],
    *,
    order: Mapping[str, Any],
    task: Mapping[str, Any],
    now: datetime | None = None,
) -> dict[str, Any]:
    """Validate a specialist's bounded output; proposed actions remain untrusted."""
    valid_order = validate_work_order(order, task=task, now=now)
    if not isinstance(result, Mapping) or set(result) != {
        "work_order_id", "task_id", "account_id", "attempt", "status", "summary",
        "deliverables", "proposed_actions",
    }:
        raise WorkOrderValidationError("Specialist result fields do not match the supported schema.")
    if (result["work_order_id"] != valid_order["work_order_id"]
            or result["task_id"] != valid_order["task_id"]
            or result["account_id"] != valid_order["account_id"]):
        raise WorkOrderValidationError("Specialist result is not bound to this work order and account.")
    attempt = result["attempt"]
    if not isinstance(attempt, int) or isinstance(attempt, bool) or not 1 <= attempt <= valid_order["max_attempts"]:
        raise WorkOrderValidationError("Specialist result exceeds the allowed attempt count.")
    if not isinstance(result["status"], str) or result["status"] not in {"completed", "blocked", "failed"}:
        raise WorkOrderValidationError("Specialist result status is invalid.")
    summary = result["summary"]
    if not isinstance(summary, str) or not summary.strip() or len(summary) > MAX_RESULT_CHARS:
        raise WorkOrderValidationError("Specialist summary must be non-empty and at most 6000 characters.")
    outputs = result["deliverables"]
    if not isinstance(outputs, dict) or set(outputs) - set(valid_order["deliverables"]) or len(outputs) > MAX_DELIVERABLES:
        raise WorkOrderValidationError("Specialist returned an undeclared deliverable.")
    if any(not isinstance(value, str) or len(value) > MAX_RESULT_CHARS for value in outputs.values()):
        raise WorkOrderValidationError("Specialist deliverable content is invalid or too large.")
    actions = result["proposed_actions"]
    if not isinstance(actions, list) or len(actions) > valid_order["max_steps"]:
        raise WorkOrderValidationError("Specialist proposed too many actions.")
    allowed = set(valid_order["allowed_capabilities"])
    parent_targets = _parent_capability_targets(task)
    for action in actions:
        if not isinstance(action, dict) or set(action) != {"capability", "target_platform", "arguments"}:
            raise WorkOrderValidationError("Each proposed action must match the exact action schema.")
        capability = action["capability"]
        platform = action["target_platform"]
        arguments = action["arguments"]
        if (not isinstance(capability, str) or not isinstance(platform, str)
                or capability not in allowed or platform not in CAPABILITIES[capability]["platforms"]
                or (capability, platform) not in parent_targets):
            raise WorkOrderValidationError("Specialist proposed an action outside its delegated capability scope.")
        if not isinstance(arguments, dict):
            raise WorkOrderValidationError("Proposed action arguments must be an object.")
        try:
            encoded = json.dumps(arguments, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise WorkOrderValidationError("Proposed action arguments must be JSON-safe.") from exc
        if len(encoded) > 4000:
            raise WorkOrderValidationError("Proposed action arguments exceed 4 KB.")
    return {
        **dict(result),
        "proposed_actions_untrusted": True,
        "execution_authority": "none",
        "requires_parent_runtime_revalidation": True,
    }
