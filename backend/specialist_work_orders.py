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
    if task.get("state") in {"completed", "failed", "cancelled", "skipped"}:
        raise WorkOrderValidationError("Terminal parent tasks cannot receive or run specialist work.")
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
    if order["status"] not in {"assigned", "claimed"}:
        raise WorkOrderValidationError("Work order is not available for execution.")
    if not isinstance(order["work_order_id"], str) or not re.fullmatch(r"[a-f0-9]{32}", order["work_order_id"]):
        raise WorkOrderValidationError("Work order ID is invalid.")
    if task.get("state") in {"completed", "failed", "cancelled", "skipped"}:
        raise WorkOrderValidationError("Terminal parent tasks cannot receive or run specialist work.")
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

class SpecialistWorkOrderStore:
    """Durable assignment queue sharing the agent runtime SQLite database."""

    def __init__(self, database_path: str):
        import sqlite3
        from pathlib import Path
        self.database_path = str(database_path)
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.database_path) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS specialist_work_orders (
                work_order_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, account_id TEXT NOT NULL,
                specialist TEXT NOT NULL, status TEXT NOT NULL, order_json TEXT NOT NULL,
                result_json TEXT, claimed_by TEXT, claimed_at TEXT, lease_until TEXT,
                attempts INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS idx_specialist_orders_task ON specialist_work_orders(account_id, task_id, created_at)")

    def assign(self, order: Mapping[str, Any], *, task: Mapping[str, Any], now: datetime | None = None) -> dict[str, Any]:
        import sqlite3
        valid = validate_work_order(order, task=task, now=now)
        current = _now(now).isoformat()
        with sqlite3.connect(self.database_path) as db:
            try:
                db.execute("INSERT INTO specialist_work_orders (work_order_id, task_id, account_id, specialist, status, order_json, created_at, updated_at) VALUES (?, ?, ?, ?, 'assigned', ?, ?, ?)",
                    (valid['work_order_id'], valid['task_id'], valid['account_id'], valid['specialist'], json.dumps(valid, ensure_ascii=False, sort_keys=True), current, current))
            except sqlite3.IntegrityError as exc:
                raise WorkOrderValidationError("Work order has already been assigned.") from exc
        return {**valid, 'status': 'assigned'}

    def claim(self, work_order_id: str, *, specialist: str, worker_id: str, task: Mapping[str, Any], lease_seconds: int = 120, now: datetime | None = None) -> dict[str, Any]:
        import sqlite3
        if not isinstance(worker_id, str) or not _ID.fullmatch(worker_id):
            raise WorkOrderValidationError("Worker ID is invalid.")
        if not isinstance(lease_seconds, int) or isinstance(lease_seconds, bool) or not 30 <= lease_seconds <= 300:
            raise WorkOrderValidationError("Worker lease must be between 30 and 300 seconds.")
        current = _now(now)
        with sqlite3.connect(self.database_path, timeout=10) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM specialist_work_orders WHERE work_order_id = ?", (work_order_id,)).fetchone()
            if row is None:
                raise WorkOrderValidationError("Work order not found.")
            order = json.loads(row['order_json'])
            # The dispatcher supplies a task snapshot, but it may become terminal
            # between dispatch and this claim transaction. Re-read the authoritative
            # parent row under the same write lock before allowing provider work.
            parent_table = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_tasks'"
            ).fetchone()
            if parent_table:
                parent = db.execute(
                    "SELECT state, owner_user_id FROM agent_tasks WHERE task_id=?",
                    (row["task_id"],),
                ).fetchone()
                if (parent is None or parent["owner_user_id"] != row["account_id"]
                        or parent["state"] in {"completed", "failed", "cancelled", "skipped"}):
                    db.execute(
                        "UPDATE specialist_work_orders SET status='cancelled', claimed_by=NULL, "
                        "claimed_at=NULL, lease_until=NULL, updated_at=? "
                        "WHERE work_order_id=? AND status IN ('assigned','claimed')",
                        (current.isoformat(), work_order_id),
                    )
                    db.commit()
                    raise WorkOrderValidationError(
                        "Specialist work cannot be claimed because its live parent task is missing, mismatched, or terminal."
                    )
            status = row['status']
            if status == 'claimed' and row['lease_until'] and _timestamp(row['lease_until'], 'lease_until') <= current:
                status = 'assigned'
            order['status'] = status
            validate_work_order(order, task=task, now=current)
            if order['specialist'] != specialist:
                raise WorkOrderValidationError("Work order is assigned to a different specialist role.")
            if status != 'assigned':
                if status == 'claimed' and row['claimed_by']:
                    raise WorkOrderValidationError("Work order is already claimed by an active worker.")
                raise WorkOrderValidationError("Work order is not available to claim.")
            attempts = int(row['attempts']) + 1
            if attempts > order['max_attempts']:
                raise WorkOrderValidationError("Work order has exhausted its allowed attempts.")
            claimed_at = current.isoformat()
            order_expiry = _timestamp(order["expires_at"], "expires_at")
            lease_until = min(current + timedelta(seconds=lease_seconds), order_expiry).isoformat()
            db.execute("UPDATE specialist_work_orders SET status='claimed', claimed_by=?, claimed_at=?, lease_until=?, attempts=?, updated_at=? WHERE work_order_id=?",
                (worker_id, claimed_at, lease_until, attempts, claimed_at, work_order_id))
            db.commit()
        return {**order, 'status':'claimed', 'claimed_by':worker_id, 'claimed_at':claimed_at, 'lease_until':lease_until, 'attempts':attempts}

    def renew_claim(
        self, work_order_id: str, *, worker_id: str, attempt: int,
        lease_seconds: int = 120, now: datetime | None = None,
    ) -> dict[str, Any]:
        """Extend only a live claim held by this exact worker/attempt generation."""
        import sqlite3
        if not isinstance(worker_id, str) or not _ID.fullmatch(worker_id):
            raise WorkOrderValidationError("Worker ID is invalid.")
        if not isinstance(attempt, int) or isinstance(attempt, bool) or attempt < 1:
            raise WorkOrderValidationError("Claim attempt is invalid.")
        if not isinstance(lease_seconds, int) or isinstance(lease_seconds, bool) or not 30 <= lease_seconds <= 300:
            raise WorkOrderValidationError("Worker lease must be between 30 and 300 seconds.")
        current = _now(now)
        with sqlite3.connect(self.database_path, timeout=10) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM specialist_work_orders WHERE work_order_id=?", (work_order_id,)
            ).fetchone()
            if (row is None or row["status"] != "claimed" or row["claimed_by"] != worker_id
                    or row["attempts"] != attempt):
                raise WorkOrderValidationError("Only the active claim generation may renew its lease.")
            if not row["lease_until"] or _timestamp(row["lease_until"], "lease_until") <= current:
                raise WorkOrderValidationError("Expired specialist claim leases cannot be renewed.")
            order = json.loads(row["order_json"])
            order_expiry = _timestamp(order["expires_at"], "expires_at")
            if order_expiry <= current:
                raise WorkOrderValidationError("Expired work orders cannot renew worker leases.")
            task_table = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_tasks'"
            ).fetchone()
            if task_table:
                parent = db.execute(
                    "SELECT state, owner_user_id FROM agent_tasks WHERE task_id=?",
                    (row["task_id"],),
                ).fetchone()
                if (parent is None or parent["owner_user_id"] != row["account_id"]
                        or parent["state"] in {"completed", "failed", "cancelled", "skipped"}):
                    raise WorkOrderValidationError("Parent task is missing or terminal; lease renewal rejected.")
            lease_until = min(current + timedelta(seconds=lease_seconds), order_expiry)
            cursor = db.execute(
                "UPDATE specialist_work_orders SET lease_until=?, updated_at=? "
                "WHERE work_order_id=? AND status='claimed' AND claimed_by=? AND attempts=? AND lease_until>?",
                (lease_until.isoformat(), current.isoformat(), work_order_id, worker_id, attempt, current.isoformat()),
            )
            if cursor.rowcount != 1:
                raise WorkOrderValidationError("Specialist claim changed before lease renewal.")
            db.commit()
        return {"work_order_id": work_order_id, "worker_id": worker_id,
                "attempt": attempt, "lease_until": lease_until.isoformat()}

    def submit_result(self, work_order_id: str, *, worker_id: str, result: Mapping[str, Any], task: Mapping[str, Any], now: datetime | None = None) -> dict[str, Any]:
        import sqlite3
        current = _now(now)
        with sqlite3.connect(self.database_path, timeout=10) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM specialist_work_orders WHERE work_order_id = ?", (work_order_id,)).fetchone()
            if row is None:
                raise WorkOrderValidationError("Work order not found.")
            if row['status'] != 'claimed' or row['claimed_by'] != worker_id:
                raise WorkOrderValidationError("Only the active worker holding this claim may submit a result.")
            if not row['lease_until'] or _timestamp(row['lease_until'], 'lease_until') <= current:
                raise WorkOrderValidationError("Specialist work-order claim lease has expired.")
            # The task runtime and specialist queue share this SQLite database.
            # Read parent state inside the same IMMEDIATE transaction as result
            # persistence: cancellation/completion and this commit are serialized.
            task_table = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_tasks'"
            ).fetchone()
            if task_table:
                parent = db.execute(
                    "SELECT state, owner_user_id FROM agent_tasks WHERE task_id=?",
                    (row["task_id"],),
                ).fetchone()
                if (parent is None or parent["owner_user_id"] != row["account_id"]
                        or parent["state"] in {"completed", "failed", "cancelled", "skipped"}):
                    raise WorkOrderValidationError(
                        "Parent task is missing, belongs to another account, or is terminal; result rejected."
                    )
            order = json.loads(row['order_json'])
            order['status'] = 'claimed'
            validated = validate_work_result(result, order=order, task=task, now=current)
            if result.get('attempt') != row['attempts']:
                raise WorkOrderValidationError("Specialist result attempt does not match the active claim generation.")
            status = result['status']
            cursor = db.execute(
                "UPDATE specialist_work_orders SET status=?, result_json=?, updated_at=? "
                "WHERE work_order_id=? AND status='claimed' AND claimed_by=? AND attempts=?",
                (status, json.dumps(validated, ensure_ascii=False, sort_keys=True),
                 current.isoformat(), work_order_id, worker_id, row["attempts"]),
            )
            if cursor.rowcount != 1:
                raise WorkOrderValidationError("Specialist claim changed before result persistence.")
            db.commit()
        return {'work_order_id':work_order_id, 'status':status, 'result':validated}

    def fail_claim(
        self, work_order_id: str, *, worker_id: str, attempt: int,
        error_code: str = "WORKER_EXECUTION_FAILED", now: datetime | None = None,
    ) -> dict[str, Any]:
        """Release a failed claim for a bounded retry, or persist a safe terminal receipt.

        The active worker and attempt generation must still own the claim. Provider
        exception text is deliberately never stored or returned.
        """
        import sqlite3
        current = _now(now)
        if error_code not in {"WORKER_EXECUTION_FAILED", "INVALID_WORKER_OUTPUT"}:
            error_code = "WORKER_EXECUTION_FAILED"
        with sqlite3.connect(self.database_path, timeout=10) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM specialist_work_orders WHERE work_order_id=?", (work_order_id,)
            ).fetchone()
            if (row is None or row["status"] != "claimed" or row["claimed_by"] != worker_id
                    or row["attempts"] != attempt):
                raise WorkOrderValidationError("Only the active claim generation may record a worker failure.")
            if not row["lease_until"] or _timestamp(row["lease_until"], "lease_until") <= current:
                raise WorkOrderValidationError("Specialist work-order claim lease has expired.")
            # A provider failure must not requeue work after its parent was
            # completed/cancelled. Serialize this check with the queue mutation.
            task_table = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_tasks'"
            ).fetchone()
            if task_table:
                parent = db.execute(
                    "SELECT state, owner_user_id FROM agent_tasks WHERE task_id=?",
                    (row["task_id"],),
                ).fetchone()
                if (parent is None or parent["owner_user_id"] != row["account_id"]
                        or parent["state"] in {"completed", "failed", "cancelled", "skipped"}):
                    db.execute(
                        "UPDATE specialist_work_orders SET status='cancelled', claimed_by=NULL, "
                        "claimed_at=NULL, lease_until=NULL, updated_at=? "
                        "WHERE work_order_id=? AND status='claimed' AND claimed_by=? AND attempts=?",
                        (current.isoformat(), work_order_id, worker_id, attempt),
                    )
                    db.commit()
                    return {"work_order_id": work_order_id, "status": "cancelled",
                            "error_code": "PARENT_TASK_TERMINAL"}
            order = json.loads(row["order_json"])
            retryable = attempt < int(order["max_attempts"])
            if retryable:
                db.execute(
                    "UPDATE specialist_work_orders SET status='assigned', result_json=NULL, "
                    "claimed_by=NULL, claimed_at=NULL, lease_until=NULL, updated_at=? "
                    "WHERE work_order_id=? AND status='claimed' AND claimed_by=? AND attempts=?",
                    (current.isoformat(), work_order_id, worker_id, attempt),
                )
                db.commit()
                return {"work_order_id": work_order_id, "status": "retrying", "error_code": error_code}
            failure = {
                "work_order_id": row["work_order_id"], "task_id": row["task_id"],
                "account_id": row["account_id"], "attempt": attempt, "status": "failed",
                "summary": "Specialist execution failed after the allowed attempts were used.",
                "deliverables": {}, "proposed_actions": [],
                "proposed_actions_untrusted": True, "execution_authority": "none",
                "requires_parent_runtime_revalidation": True,
            }
            db.execute(
                "UPDATE specialist_work_orders SET status='failed', result_json=?, claimed_by=NULL, "
                "claimed_at=NULL, lease_until=NULL, updated_at=? "
                "WHERE work_order_id=? AND status='claimed' AND claimed_by=? AND attempts=?",
                (json.dumps(failure, ensure_ascii=False, sort_keys=True), current.isoformat(),
                 work_order_id, worker_id, attempt),
            )
            db.commit()
        return {"work_order_id": work_order_id, "status": "failed", "error_code": error_code, "result": failure}

    def recover_expired_claims(
        self, task_id: str, *, account_id: str, now: datetime | None = None,
    ) -> dict[str, int]:
        """Requeue live orders with expired leases; terminalize expired/exhausted work."""
        import sqlite3
        current = _now(now)
        requeued = exhausted = 0
        with sqlite3.connect(self.database_path, timeout=10) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            parent_table = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_tasks'"
            ).fetchone()
            if parent_table:
                parent = db.execute(
                    "SELECT state, owner_user_id FROM agent_tasks WHERE task_id=?",
                    (task_id,),
                ).fetchone()
                if (parent is None or parent["owner_user_id"] != account_id
                        or parent["state"] in {"completed", "failed", "cancelled", "skipped"}):
                    db.execute(
                        "UPDATE specialist_work_orders SET status='cancelled', claimed_by=NULL, "
                        "claimed_at=NULL, lease_until=NULL, updated_at=? "
                        "WHERE task_id=? AND account_id=? AND status IN ('assigned','claimed')",
                        (current.isoformat(), task_id, account_id),
                    )
                    db.commit()
                    return {"requeued": 0, "exhausted": 0}
            rows = db.execute(
                "SELECT * FROM specialist_work_orders WHERE task_id=? AND account_id=? AND status IN ('assigned','claimed')",
                (task_id, account_id),
            ).fetchall()
            for row in rows:
                order = json.loads(row["order_json"])
                attempts = int(row["attempts"])
                order_expired = _timestamp(order["expires_at"], "expires_at") <= current
                lease_expired = (
                    row["status"] == "claimed"
                    and (not row["lease_until"] or _timestamp(row["lease_until"], "lease_until") <= current)
                )
                if not order_expired and not lease_expired:
                    continue
                if not order_expired and attempts < int(order["max_attempts"]):
                    db.execute(
                        "UPDATE specialist_work_orders SET status='assigned', claimed_by=NULL, "
                        "claimed_at=NULL, lease_until=NULL, updated_at=? "
                        "WHERE work_order_id=? AND status='claimed' AND claimed_by=? AND attempts=?",
                        (current.isoformat(), row["work_order_id"], row["claimed_by"], attempts),
                    )
                    requeued += 1
                    continue
                failure_reason = "WORK_ORDER_EXPIRED" if order_expired else "LEASE_ATTEMPTS_EXHAUSTED"
                summary = (
                    "Specialist work order expired before completion."
                    if order_expired else
                    "Specialist lease expired after the allowed attempts were used."
                )
                failure = {
                    "work_order_id": row["work_order_id"],
                    "task_id": row["task_id"],
                    "account_id": row["account_id"],
                    "attempt": attempts,
                    "status": "failed",
                    "failure_code": failure_reason,
                    "summary": summary,
                    "deliverables": {},
                    "proposed_actions": [],
                    "proposed_actions_untrusted": True,
                    "execution_authority": "none",
                    "requires_parent_runtime_revalidation": True,
                }
                cursor = db.execute(
                    "UPDATE specialist_work_orders SET status='failed', result_json=?, "
                    "claimed_by=NULL, claimed_at=NULL, lease_until=NULL, updated_at=? "
                    "WHERE work_order_id=? AND status=? AND attempts=?",
                    (json.dumps(failure, ensure_ascii=False, sort_keys=True), current.isoformat(),
                     row["work_order_id"], row["status"], attempts),
                )
                if cursor.rowcount == 1:
                    exhausted += 1
            db.commit()
        return {"requeued": requeued, "exhausted": exhausted}

    def cancel_pending_for_task(
        self, task_id: str, *, account_id: str, now: datetime | None = None,
    ) -> int:
        """Invalidate every unsubmitted specialist claim when its parent becomes terminal."""
        import sqlite3
        if not isinstance(task_id, str) or not task_id or not isinstance(account_id, str) or not account_id:
            raise WorkOrderValidationError("A task and account scope are required for cancellation.")
        current = _now(now).isoformat()
        with sqlite3.connect(self.database_path, timeout=10) as db:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute(
                """UPDATE specialist_work_orders
                   SET status='cancelled', claimed_by=NULL, claimed_at=NULL,
                       lease_until=NULL, updated_at=?
                   WHERE task_id=? AND account_id=? AND status IN ('assigned','claimed')""",
                (current, task_id, account_id),
            )
            db.commit()
        return int(cursor.rowcount)

    def list_pending_task_scopes(self, *, limit: int = 50) -> list[dict[str, str]]:
        """Return bounded account/task scopes that still have assigned or claimed work."""
        import sqlite3
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 200:
            raise ValueError("Pending task scope limit must be between 1 and 200.")
        with sqlite3.connect(self.database_path) as db:
            rows = db.execute(
                "SELECT task_id, account_id FROM specialist_work_orders "
                "WHERE status IN ('assigned', 'claimed') GROUP BY task_id, account_id ORDER BY MIN(created_at) LIMIT ?",
                (limit,),
            ).fetchall()
        return [{"task_id": row[0], "account_id": row[1]} for row in rows]

    def list_for_task(self, task_id: str, *, account_id: str) -> list[dict[str, Any]]:
        """List delegated work for one account, including validated completed output."""
        import sqlite3
        with sqlite3.connect(self.database_path) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                "SELECT work_order_id, task_id, account_id, specialist, status, claimed_by, "
                "claimed_at, lease_until, attempts, created_at, updated_at, result_json "
                "FROM specialist_work_orders WHERE task_id=? AND account_id=? ORDER BY created_at",
                (task_id, account_id),
            ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            raw_result = item.pop("result_json", None)
            item["result"] = json.loads(raw_result) if raw_result else None
            items.append(item)
        return items

    def get_order(self, work_order_id: str) -> dict[str, Any]:
        import sqlite3
        with sqlite3.connect(self.database_path) as db:
            db.row_factory = sqlite3.Row
            row = db.execute(
                "SELECT order_json, status, claimed_by, claimed_at, lease_until, attempts "
                "FROM specialist_work_orders WHERE work_order_id = ?",
                (work_order_id,),
            ).fetchone()
        if row is None:
            raise WorkOrderValidationError("Work order not found.")
        order = json.loads(row["order_json"])
        # The queue columns are authoritative after assignment/claim/recovery;
        # order_json is the immutable work-order contract, not a live status view.
        order.update({
            "status": row["status"],
            "attempts": row["attempts"],
            "claimed_by": row["claimed_by"],
            "claimed_at": row["claimed_at"],
            "lease_until": row["lease_until"],
        })
        return order
