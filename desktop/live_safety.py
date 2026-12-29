"""Low-latency safety gate for live-loop actions.

Every proposed step still goes through the capability allow-list, plan_guard,
risk classification, observation barriers, and approval holds. This module
never posts OS input.
"""
from __future__ import annotations

import json
import time
import uuid
from typing import Any, Iterable

from desktop.action_risk import (
    requires_explicit_approval,
    requires_fresh_observation_after,
    risk_for_step,
)
from desktop.plan_guard import (
    INPUT_CAPABILITIES,
    OBSERVATION_CAPABILITIES,
    insert_observation_barriers,
    validate_desktop_plan,
)

# Imported lazily so unit tests can supply an allow-list without constructing
# a Windows executor. The live loop always uses the executor allow-list.
_DEFAULT_ALLOWED: frozenset[str] | None = None
_GATE_CACHE: dict[tuple[Any, ...], dict[str, Any]] = {}


def executor_allow_list() -> frozenset[str]:
    global _DEFAULT_ALLOWED
    if _DEFAULT_ALLOWED is None:
        from desktop.executor import SUPPORTED_CAPABILITIES

        _DEFAULT_ALLOWED = frozenset(SUPPORTED_CAPABILITIES)
    return _DEFAULT_ALLOWED


def _step_id(step: dict[str, Any]) -> str:
    existing = step.get("step_id")
    if isinstance(existing, str) and existing.strip():
        return existing.strip()[:80]
    return "live-" + uuid.uuid4().hex[:12]


def normalize_live_steps(raw_steps: Any) -> list[dict[str, Any]]:
    if raw_steps is None:
        return []
    if not isinstance(raw_steps, list):
        return []
    steps: list[dict[str, Any]] = []
    for item in raw_steps[:12]:
        if not isinstance(item, dict):
            continue
        capability = str(item.get("capability") or item.get("action") or "").strip()
        arguments = item.get("arguments") if isinstance(item.get("arguments"), dict) else {}
        title = item.get("title") if isinstance(item.get("title"), str) else capability
        steps.append(
            {
                "step_id": _step_id(item),
                "capability": capability,
                "arguments": dict(arguments),
                "title": title[:180],
            }
        )
    return steps


def gate_live_steps(
    raw_steps: Any,
    *,
    allowed_capabilities: Iterable[str] | None = None,
    approved_step_ids: Iterable[str] | None = None,
    input_since_observe: int = 0,
) -> dict[str, Any]:
    """Validate proposed live steps and split them into ready / held / rejected."""
    allowed = frozenset(allowed_capabilities) if allowed_capabilities is not None else executor_allow_list()
    approved = {str(item) for item in (approved_step_ids or [])}
    proposed = normalize_live_steps(raw_steps)
    cache_key = (
        json.dumps(proposed, sort_keys=True, default=str),
        tuple(sorted(allowed)),
        tuple(sorted(approved)),
        int(input_since_observe),
    )
    cached = _GATE_CACHE.get(cache_key)
    if cached is not None:
        return dict(cached)
    prefix: list[dict[str, Any]] = []
    if input_since_observe > 0:
        # Carry observation debt across planner turns so split batches cannot
        # bypass the barrier that plan_guard enforces inside one batch.
        prefix = [
            {
                "step_id": "live-observe-debt",
                "capability": "screen.observe",
                "arguments": {},
                "title": "Refresh the screen after earlier input",
            }
        ]
    combined = prefix + proposed

    guarded = insert_observation_barriers(combined)
    result = validate_desktop_plan(guarded, allowed_capabilities=allowed)
    rejected: list[dict[str, Any]] = []
    held: list[dict[str, Any]] = []
    ready: list[dict[str, Any]] = []
    if not result.ok:
        failed = {
            "ok": False,
            "ready": [],
            "held": [],
            "rejected": proposed,
            "guarded": guarded,
            "issues": result.error_messages,
            "max_risk": int(result.max_risk),
            "execution_authorized": False,
        }
        _remember_gate(cache_key, failed)
        return failed

    visible = guarded
    for step in visible:
        capability = str(step.get("capability") or "")
        risk = risk_for_step(step)
        record = {
            **step,
            "risk": int(risk),
            "requires_approval": requires_explicit_approval(risk),
            "requires_fresh_observation_after": (
                capability in INPUT_CAPABILITIES and requires_fresh_observation_after(risk)
            ),
        }
        if capability not in allowed:
            rejected.append({**record, "reason": "capability_not_allow_listed"})
            continue
        if record["requires_approval"] and record["step_id"] not in approved:
            held.append({**record, "reason": "approval_required"})
            continue
        ready.append(record)

    passed = {
        "ok": True,
        "ready": ready,
        "held": held,
        "rejected": rejected,
        "guarded": visible,
        "issues": [],
        "max_risk": int(result.max_risk),
        "execution_authorized": False,
        "observation_capabilities": sorted(OBSERVATION_CAPABILITIES),
        "input_capabilities": sorted(INPUT_CAPABILITIES),
    }
    _remember_gate(cache_key, passed)
    return passed


def _remember_gate(cache_key: tuple[Any, ...], result: dict[str, Any]) -> None:
    _GATE_CACHE[cache_key] = dict(result)
    if len(_GATE_CACHE) > 64:
        _GATE_CACHE.clear()


def build_live_receipt(
    step: dict[str, Any],
    outcome: dict[str, Any],
    *,
    signing_private_key_pem: str | None = None,
    account_id: str = "local-live",
    device_id: str = "live-loop",
    task_id: str = "live-session",
) -> dict[str, Any]:
    """Create a signed receipt when a device key is present; otherwise a hashed local receipt."""
    from backend.receipt_security import arguments_sha256, sign_receipt

    arguments = step.get("arguments") if isinstance(step.get("arguments"), dict) else {}
    issued_at = int(time.time())
    payload = {
        "version": 1,
        "receipt_id": str(uuid.uuid4()),
        "account_id": account_id,
        "device_id": device_id,
        "task_id": task_id,
        "step_id": str(step.get("step_id") or ""),
        "claim_attempt": 1,
        "capability": str(step.get("capability") or ""),
        "args_sha256": arguments_sha256(arguments),
        "success": bool(outcome.get("success")),
        "verified": bool(outcome.get("verified")),
        "issued_at": issued_at,
        "expires_at": issued_at + 120,
        "evidence": {
            "live_loop": True,
            "dry_run": bool(outcome.get("dry_run")),
            "screenshot_retained": False,
        },
    }
    if signing_private_key_pem:
        signed = sign_receipt(payload, signing_private_key_pem)
        signed["signed"] = True
        return signed
    payload["signed"] = False
    payload["signature"] = None
    return payload
