"""Durable, permission-aware task state for VOSI's cross-device agent foundation.

This module deliberately does not execute operating-system or browser actions.
Adapters must be registered separately and must return verified execution receipts.
"""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


CAPABILITIES: dict[str, dict[str, Any]] = {
    "screen.observe": {
        "platforms": ["desktop"],
        "risk": "medium",
        "requires_permission": True,
        "requires_approval": True,
        "reversible": True,
        "description": "Read bounded accessible UI text from the foreground window after explicit approval; editable text fields are excluded.",
    },
    "screen.capture_ocr": {
        "platforms": ["desktop"],
        "risk": "medium",
        "requires_permission": True,
        "requires_approval": True,
        "reversible": True,
        "description": "Capture only the active Windows window after explicit approval, run OCR locally, and return bounded text and regions without retaining the screenshot.",
    },
    "screen.inspect_elements": {
        "platforms": ["desktop"],
        "risk": "medium",
        "requires_permission": True,
        "requires_approval": True,
        "reversible": True,
        "description": "Enumerate enabled accessible Windows buttons, links, menus, tabs, checkboxes and radio buttons in the foreground window after local approval.",
    },
    "screen.inspect_context": {
        "platforms": ["desktop"],
        "risk": "medium",
        "requires_permission": True,
        "requires_approval": True,
        "reversible": True,
        "description": "Collect separately consented local OCR and Windows UI Automation observations, preserving source timestamps, confidence, and coordinate provenance without retaining screenshots.",
    },
    "screen.verify_text": {
        "platforms": ["desktop"],
        "risk": "medium",
        "requires_permission": True,
        "requires_approval": True,
        "reversible": True,
        "description": "After explicit approval, independently inspect the current foreground app and verify a user-specified exact text phrase using fresh local OCR with a minimum confidence threshold.",
    },
    "screen.verify_control": {
        "platforms": ["desktop"],
        "risk": "medium",
        "requires_permission": True,
        "requires_approval": True,
        "reversible": True,
        "description": "After explicit approval and native Windows consent, verify that exactly one visible and enabled accessible control matches a user-specified exact label and optional control type.",
    },
    "screen.verify_change": {
        "platforms": ["desktop"],
        "risk": "medium",
        "requires_permission": True,
        "requires_approval": True,
        "reversible": True,
        "description": "Compare a fresh separately consented OCR/UI Automation observation with a prior screen.inspect_context baseline from the same task; use conservative hashed token/control change scores and fail closed when a reliable baseline is unavailable.",
    },
    "device.ui.click_named_element": {
        "platforms": ["desktop"],
        "risk": "high",
        "requires_permission": True,
        "requires_approval": True,
        "reversible": False,
        "description": "Click one exact, unique, visible, enabled accessible UI control by its user-specified label after paired-device approval, native Windows confirmation and live re-identification.",
    },
    "device.ui.click_element": {
        "platforms": ["desktop"],
        "risk": "high",
        "requires_permission": True,
        "requires_approval": True,
        "reversible": False,
        "description": "Click one freshly identified accessible UI element after paired-device approval, local confirmation and live element re-identification.",
    },
    "browser.search_products": {
        "platforms": ["browser"],
        "risk": "low",
        "requires_permission": True,
        "requires_approval": False,
        "reversible": True,
        "description": "Search public product listings on a supported site.",
    },
    "phone.contacts.read": {
        "platforms": ["android"],
        "risk": "medium",
        "requires_permission": True,
        "requires_approval": False,
        "reversible": True,
        "description": "Look up a contact after Android contacts permission is granted.",
    },
    "agent.task.request": {
        "platforms": ["android"],
        "risk": "low",
        "requires_permission": True,
        "requires_approval": False,
        "reversible": True,
        "description": "Request a low-risk task on another paired VOSI device.",
    },
    "phone.call": {
        "platforms": ["android"],
        "risk": "high",
        "requires_permission": True,
        "requires_approval": True,
        "reversible": False,
        "description": "Place a phone call after the user confirms the target number.",
    },
    "phone.whatsapp.quick_reply": {
        "platforms": ["android"],
        "risk": "high",
        "requires_permission": True,
        "requires_approval": True,
        "reversible": False,
        "description": "Send a WhatsApp reply through a supported notification action.",
    },
    "email.send": {
        "platforms": ["desktop"],
        "risk": "high",
        "requires_permission": True,
        "requires_approval": True,
        "reversible": False,
        "description": "Send an email after the user reviews and confirms it.",
    },
    "device.alarm.create": {
        "platforms": ["desktop", "android"],
        "risk": "low",
        "requires_permission": True,
        "requires_approval": False,
        "reversible": True,
        "description": "Create a local alarm using the platform's supported API.",
    },
    "device.volume.set": {
        "platforms": ["desktop", "android"],
        "risk": "low",
        "requires_permission": True,
        "requires_approval": False,
        "reversible": True,
        "description": "Set device volume within the platform's supported limits.",
    },
    "device.app.launch": {
        "platforms": ["desktop"], "risk": "low", "requires_permission": True,
        "requires_approval": False, "reversible": True,
        "description": "Launch one application from the Windows desktop executor allow-list.",
    },
    "device.app.wait_foreground": {
        "platforms": ["desktop"], "risk": "low", "requires_permission": True,
        "requires_approval": False, "reversible": True,
        "description": "Wait briefly until the requested allow-listed Windows app is the foreground window.",
    },
    "device.explorer.open_known_folder": {
        "platforms": ["desktop"], "risk": "low", "requires_permission": True,
        "requires_approval": False, "reversible": True,
        "description": "Open one fixed Windows user folder through a built-in Explorer shell location.",
    },
    "device.mouse.click": {
        "platforms": ["desktop"], "risk": "medium", "requires_permission": True,
        "requires_approval": True, "reversible": False,
        "description": "Perform one locally approved left-click within primary-display bounds in the foreground Windows app.",
    },
    "device.mouse.scroll": {
        "platforms": ["desktop"], "risk": "medium", "requires_permission": True,
        "requires_approval": True, "reversible": True,
        "description": "Scroll the foreground Windows app by one to three notches after local approval.",
    },
    "device.keyboard.shortcut": {
        "platforms": ["desktop"], "risk": "medium", "requires_permission": True,
        "requires_approval": True, "reversible": True,
        "description": "Send a fixed allow-listed keyboard shortcut to a foreground Windows app after local approval.",
    },
    "device.keyboard.type_text": {
        "platforms": ["desktop"], "risk": "medium", "requires_permission": True,
        "requires_approval": True, "reversible": True,
        "description": "Type bounded plain text into the foreground Windows application after local OS approval.",
    },
    "device.files.create_text": {
        "platforms": ["desktop"], "risk": "medium", "requires_permission": True,
        "requires_approval": True, "reversible": False,
        "description": "Create a new TXT or Markdown file in an existing known user folder after exact-target approval; overwriting is disabled.",
    },
    "device.files.preview": {
        "platforms": ["desktop"], "risk": "medium", "requires_permission": True,
        "requires_approval": True, "reversible": True,
        "description": "Preview up to 4,000 characters from an approved UTF-8 TXT, Markdown, CSV, or LOG file in a known user folder.",
    },
    "device.files.list": {
        "platforms": ["desktop"], "risk": "medium", "requires_permission": True,
        "requires_approval": True, "reversible": True,
        "description": "List names and basic metadata in an explicitly approved Desktop, Documents, or Downloads folder.",
    },
    "device.browser.open_url": {
        "platforms": ["desktop"], "risk": "low", "requires_permission": True,
        "requires_approval": False, "reversible": True,
        "description": "Open a validated HTTPS page in the user's default browser.",
    },
    "device.volume.action": {
        "platforms": ["desktop"],
        "risk": "low",
        "requires_permission": True,
        "requires_approval": False,
        "reversible": True,
        "description": "Adjust Windows volume up, down, mute, or unmute.",
    },
    "device.timer.create": {
        "platforms": ["desktop"],
        "risk": "low",
        "requires_permission": True,
        "requires_approval": False,
        "reversible": True,
        "description": "Start a one-time Windows timer.",
    },
    "device.bluetooth.settings.open": {
        "platforms": ["desktop"], "risk": "low", "requires_permission": True,
        "requires_approval": False, "reversible": True,
        "description": "Open Windows Bluetooth settings for the user to manage the radio.",
    },
    "device.wifi.settings.open": {
        "platforms": ["desktop"], "risk": "low", "requires_permission": True,
        "requires_approval": False, "reversible": True,
        "description": "Open Windows Wi-Fi settings for the user to manage the connection.",
    },
    "device.pc.shutdown": {
        "platforms": ["desktop"], "risk": "high", "requires_permission": True,
        "requires_approval": True, "reversible": False,
        "description": "Shut down Windows only after explicit confirmation on the PC.",
    },
    "device.pc.restart": {
        "platforms": ["desktop"], "risk": "high", "requires_permission": True,
        "requires_approval": True, "reversible": False,
        "description": "Restart Windows only after explicit confirmation on the PC.",
    },
}

TASK_STATES = {"scheduled", "planned", "awaiting_approval", "ready", "running", "completed", "failed", "cancelled"}
STEP_STATES = {"pending", "awaiting_approval", "ready", "running", "completed", "failed", "skipped"}
_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,99}$")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()

CLAIM_LEASE_SECONDS = 300

# Only idempotent, low-risk operations may opt into one bounded retry.
RETRYABLE_CAPABILITIES = {"device.volume.set", "browser.search_products"}
SENSITIVE_RECEIPT_CAPABILITIES = {"screen.observe", "screen.capture_ocr", "screen.inspect_elements", "screen.inspect_context", "screen.verify_text", "screen.verify_control", "screen.verify_change", "device.ui.click_element", "device.ui.click_named_element", "device.files.list", "device.files.preview", "device.keyboard.type_text", "browser.search_products"}
SENSITIVE_RECEIPT_TTL = timedelta(hours=1)
APPROVAL_TASK_TTL = timedelta(minutes=15)
SENSITIVE_ARGUMENT_CAPABILITIES = {"device.files.create_text", "device.keyboard.type_text", "screen.verify_text", "screen.verify_control", "browser.search_products"}


def _claim_timestamp_is_stale(claimed_at: str | None) -> bool:
    if not claimed_at:
        return True
    try:
        claimed = datetime.fromisoformat(claimed_at.replace("Z", "+00:00"))
        if claimed.tzinfo is None:
            claimed = claimed.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - claimed.astimezone(timezone.utc)).total_seconds()
        return age >= CLAIM_LEASE_SECONDS
    except (TypeError, ValueError):
        return True


class AgentRuntimeError(ValueError):
    """Raised when a task or step violates the VOSI agent contract."""


class AgentRuntime:
    """SQLite-backed task plan, approval, and execution-receipt ledger."""

    def __init__(self, database_path: str | Path):
        self.database_path = str(database_path)
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_tasks (
                    task_id TEXT PRIMARY KEY,
                    idempotency_key TEXT UNIQUE,
                    goal TEXT NOT NULL,
                    origin_device_id TEXT,
                    owner_user_id TEXT,
                    state TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    expires_at TEXT,
                    scheduled_at TEXT,
                    error TEXT
                )
                """
            )
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_steps (
                    task_id TEXT NOT NULL,
                    step_id TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    capability TEXT NOT NULL,
                    target_platform TEXT NOT NULL,
                    title TEXT NOT NULL,
                    arguments_json TEXT NOT NULL,
                    state TEXT NOT NULL,
                    approval_required INTEGER NOT NULL,
                    approved_at TEXT,
                    idempotency_key TEXT NOT NULL,
                    claimed_by TEXT,
                    claimed_at TEXT,
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 1,
                    finished_at TEXT,
                    receipt_json TEXT,
                    error TEXT,
                    PRIMARY KEY (task_id, step_id),
                    FOREIGN KEY (task_id) REFERENCES agent_tasks(task_id)
                )
                """
            )
            columns = {row["name"] for row in db.execute("PRAGMA table_info(agent_tasks)").fetchall()}
            if "scheduled_at" not in columns:
                db.execute("ALTER TABLE agent_tasks ADD COLUMN scheduled_at TEXT")
            if "owner_user_id" not in columns:
                db.execute("ALTER TABLE agent_tasks ADD COLUMN owner_user_id TEXT")
            db.execute("CREATE INDEX IF NOT EXISTS idx_agent_tasks_owner_created ON agent_tasks(owner_user_id, created_at)")
            step_columns = {row["name"] for row in db.execute("PRAGMA table_info(agent_steps)").fetchall()}
            if "attempt_count" not in step_columns:
                db.execute("ALTER TABLE agent_steps ADD COLUMN attempt_count INTEGER NOT NULL DEFAULT 0")
            if "max_attempts" not in step_columns:
                db.execute("ALTER TABLE agent_steps ADD COLUMN max_attempts INTEGER NOT NULL DEFAULT 1")
            if "receipt_expires_at" not in step_columns:
                db.execute("ALTER TABLE agent_steps ADD COLUMN receipt_expires_at TEXT")
            db.execute("CREATE INDEX IF NOT EXISTS idx_agent_steps_ready ON agent_steps(task_id, position, state)")
            db.execute(
                """CREATE TABLE IF NOT EXISTS agent_audit_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    step_id TEXT,
                    event_type TEXT NOT NULL,
                    actor_device_id TEXT,
                    occurred_at TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    FOREIGN KEY (task_id) REFERENCES agent_tasks(task_id)
                )"""
            )
            db.execute("CREATE INDEX IF NOT EXISTS idx_agent_audit_task_event ON agent_audit_events(task_id, event_id)")

    def _connect(self):
        db = sqlite3.connect(self.database_path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA busy_timeout = 10000")
        return db

    @staticmethod
    def _record_audit_event(
        db: sqlite3.Connection,
        task_id: str,
        event_type: str,
        *,
        step_id: str | None = None,
        actor_device_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Append a bounded, content-minimized audit event within the caller's transaction."""
        allowed_metadata = {"capability", "state", "outcome", "step_count", "attempt", "verified"}
        safe_metadata = {
            key: value for key, value in (metadata or {}).items()
            if key in allowed_metadata and isinstance(value, (str, int, float, bool))
        }
        encoded = json.dumps(safe_metadata, ensure_ascii=False)
        if len(encoded) > 2000:
            encoded = "{}"
        db.execute(
            """INSERT INTO agent_audit_events
               (task_id, step_id, event_type, actor_device_id, occurred_at, metadata_json)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (task_id, step_id, event_type[:64], actor_device_id, _now(), encoded),
        )
        # Keep only the most recent 100 events per task. The audit records
        # lifecycle facts and never store raw screen text, arguments, or receipts.
        db.execute(
            """DELETE FROM agent_audit_events WHERE task_id = ? AND event_id NOT IN
               (SELECT event_id FROM agent_audit_events WHERE task_id = ?
                ORDER BY event_id DESC LIMIT 100)""",
            (task_id, task_id),
        )

    @staticmethod
    def list_capabilities() -> list[dict[str, Any]]:
        return [{"name": name, **details} for name, details in CAPABILITIES.items()]

    def create_task(
        self,
        goal: str,
        steps: list[dict[str, Any]],
        origin_device_id: str | None = None,
        idempotency_key: str | None = None,
        expires_at: str | None = None,
        scheduled_at: str | None = None,
        owner_user_id: str | None = None,
    ) -> dict[str, Any]:
        goal = str(goal or "").strip()
        if not goal or len(goal) > 2000:
            raise AgentRuntimeError("Goal must contain 1 to 2000 characters.")
        if not isinstance(steps, list) or not 1 <= len(steps) <= 30:
            raise AgentRuntimeError("A task must contain between 1 and 30 steps.")
        if idempotency_key is not None and (not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 128):
            raise AgentRuntimeError("Invalid idempotency key.")

        stored_idempotency_key = (
            f"{owner_user_id or 'legacy'}:{idempotency_key}" if idempotency_key else None
        )
        normalized: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for position, raw in enumerate(steps):
            if not isinstance(raw, dict):
                raise AgentRuntimeError("Each step must be an object.")
            step_id = raw.get("step_id") or f"step-{position + 1}"
            capability = raw.get("capability")
            platform = raw.get("target_platform")
            title = str(raw.get("title") or "").strip()
            arguments = raw.get("arguments") or {}
            if not isinstance(step_id, str) or not _ID_RE.fullmatch(step_id) or step_id in seen_ids:
                raise AgentRuntimeError("Step IDs must be unique and use letters, numbers, '.', '_', ':', or '-'.")
            if capability not in CAPABILITIES:
                raise AgentRuntimeError(f"Unsupported capability: {capability!r}.")
            metadata = CAPABILITIES[capability]
            if platform not in metadata["platforms"]:
                raise AgentRuntimeError(f"Capability {capability} is not available on {platform!r}.")
            if not title or len(title) > 200:
                raise AgentRuntimeError("Each step needs a title of 1 to 200 characters.")
            if not isinstance(arguments, dict) or len(json.dumps(arguments, ensure_ascii=False)) > 10000:
                raise AgentRuntimeError("Step arguments must be an object under 10 KB.")
            seen_ids.add(step_id)
            normalized.append({
                "step_id": step_id,
                "position": position,
                "capability": capability,
                "target_platform": platform,
                "title": title,
                "arguments": arguments,
                "approval_required": bool(metadata["requires_approval"]),
                "max_attempts": 2 if capability in RETRYABLE_CAPABILITIES else 1,
                "state": "awaiting_approval" if metadata["requires_approval"] else "pending",
                "idempotency_key": uuid.uuid4().hex,
            })

        task_id = uuid.uuid4().hex
        now = _now()
        schedule_datetime = None
        if scheduled_at is not None:
            try:
                parsed_schedule = datetime.fromisoformat(str(scheduled_at).replace("Z", "+00:00"))
                if parsed_schedule.tzinfo is None:
                    raise ValueError("timezone required")
                schedule_datetime = parsed_schedule.astimezone(timezone.utc)
                scheduled_at = schedule_datetime.isoformat()
            except (TypeError, ValueError) as exc:
                raise AgentRuntimeError("scheduled_at must be an ISO-8601 timestamp with a timezone.") from exc
        has_approval = any(step["approval_required"] for step in normalized)
        has_sensitive_arguments = any(step["capability"] in SENSITIVE_ARGUMENT_CAPABILITIES for step in normalized)
        expiry_base = schedule_datetime or datetime.now(timezone.utc)
        default_ttl = min(
            ttl for enabled, ttl in (
                (has_approval, APPROVAL_TASK_TTL),
                (has_sensitive_arguments, SENSITIVE_RECEIPT_TTL),
            ) if enabled
        ) if has_approval or has_sensitive_arguments else None
        if expires_at is not None:
            try:
                parsed_expiry = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
                if parsed_expiry.tzinfo is None:
                    raise ValueError("timezone required")
                parsed_expiry = parsed_expiry.astimezone(timezone.utc)
                if parsed_expiry <= datetime.now(timezone.utc) or (schedule_datetime and parsed_expiry <= expiry_base):
                    raise ValueError("expiry must be in the future and after the scheduled start")
                if default_ttl is not None and parsed_expiry > expiry_base + default_ttl:
                    raise ValueError("approval and sensitive task data may be retained for no more than their short expiry window")
                expires_at = parsed_expiry.isoformat()
            except (TypeError, ValueError) as exc:
                raise AgentRuntimeError("expires_at must be a future ISO-8601 timestamp within the permitted retention window.") from exc
        elif default_ttl is not None:
            expires_at = (expiry_base + default_ttl).isoformat()
        is_future = bool(scheduled_at and scheduled_at > now)
        initial_state = "scheduled" if is_future else ("awaiting_approval" if any(s["approval_required"] for s in normalized) else "planned")
        with self._connect() as db:
            if idempotency_key:
                existing = db.execute(
                    "SELECT task_id FROM agent_tasks WHERE idempotency_key = ?",
                    (stored_idempotency_key,),
                ).fetchone()
                if existing:
                    return self.get_task(existing["task_id"])
            db.execute(
                """INSERT INTO agent_tasks
                   (task_id, idempotency_key, goal, origin_device_id, owner_user_id, state, created_at, updated_at, expires_at, scheduled_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (task_id, stored_idempotency_key, goal, origin_device_id, owner_user_id, initial_state, now, now, expires_at, scheduled_at),
            )
            self._record_audit_event(
                db, task_id, "task_created", actor_device_id=origin_device_id,
                metadata={"state": initial_state, "step_count": len(normalized)},
            )
            for step in normalized:
                self._record_audit_event(
                    db, task_id, "step_planned", step_id=step["step_id"],
                    actor_device_id=origin_device_id,
                    metadata={"capability": step["capability"], "state": step["state"]},
                )
                db.execute(
                    """INSERT INTO agent_steps
                       (task_id, step_id, position, capability, target_platform, title, arguments_json,
                        state, approval_required, idempotency_key, max_attempts)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        task_id, step["step_id"], step["position"], step["capability"],
                        step["target_platform"], step["title"],
                        json.dumps(step["arguments"], ensure_ascii=False),
                        step["state"], int(step["approval_required"]), step["idempotency_key"], step["max_attempts"],
                    ),
                )
        return self.get_task(task_id)

    def approve_step(self, task_id: str, step_id: str) -> dict[str, Any]:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            task = db.execute("SELECT state, scheduled_at FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if not task:
                raise AgentRuntimeError("Task not found.")
            if self._task_expired(task_id, db):
                db.execute("UPDATE agent_tasks SET state = 'failed', error = 'Task expired', updated_at = ? WHERE task_id = ?", (_now(), task_id))
                db.execute("UPDATE agent_steps SET state = 'skipped', finished_at = ?, error = 'Task expired before approval.' WHERE task_id = ? AND state IN ('pending','ready','awaiting_approval')", (_now(), task_id))
                db.commit()
                raise AgentRuntimeError("Task expired. Create a new request before approving.")
            step = db.execute(
                "SELECT state, approval_required FROM agent_steps WHERE task_id = ? AND step_id = ?",
                (task_id, step_id),
            ).fetchone()
            if not step:
                raise AgentRuntimeError("Step not found.")
            if not step["approval_required"]:
                raise AgentRuntimeError("This step does not require an approval override.")
            earlier = db.execute(
                "SELECT COUNT(*) AS count FROM agent_steps WHERE task_id = ? AND position < "
                "(SELECT position FROM agent_steps WHERE task_id = ? AND step_id = ?) AND state != 'completed'",
                (task_id, task_id, step_id),
            ).fetchone()["count"]
            if earlier:
                raise AgentRuntimeError("This action cannot be approved until all earlier task steps are completed.")
            if step["state"] != "awaiting_approval":
                raise AgentRuntimeError("This step is not awaiting approval.")
            db.execute(
                "UPDATE agent_steps SET state = 'ready', approved_at = ? WHERE task_id = ? AND step_id = ?",
                (_now(), task_id, step_id),
            )
            self._record_audit_event(
                db, task_id, "step_approved", step_id=step_id,
                metadata={"state": "ready"},
            )
            remaining = db.execute(
                "SELECT COUNT(*) AS count FROM agent_steps WHERE task_id = ? AND state = 'awaiting_approval'",
                (task_id,),
            ).fetchone()["count"]
            state = "scheduled" if task["scheduled_at"] and task["scheduled_at"] > _now() else ("awaiting_approval" if remaining else "ready")
            db.execute("UPDATE agent_tasks SET state = ?, updated_at = ? WHERE task_id = ?", (state, _now(), task_id))
            db.commit()
        return self.get_task(task_id)

    @staticmethod
    def _task_expired(task_id: str, db: sqlite3.Connection) -> bool:
        row = db.execute("SELECT expires_at FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone()
        return bool(row and row["expires_at"] and row["expires_at"] <= _now())

    def reject_step(self, task_id: str, step_id: str) -> dict[str, Any]:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            task = db.execute("SELECT state FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if not task:
                raise AgentRuntimeError("Task not found.")
            if self._task_expired(task_id, db):
                db.execute("UPDATE agent_tasks SET state = 'failed', error = 'Task expired', updated_at = ? WHERE task_id = ?", (_now(), task_id))
                db.execute("UPDATE agent_steps SET state = 'skipped', finished_at = ?, error = 'Task expired before rejection.' WHERE task_id = ? AND state IN ('pending','ready','awaiting_approval')", (_now(), task_id))
                db.commit()
                raise AgentRuntimeError("Task expired. It can no longer be approved or rejected.")
            step = db.execute(
                "SELECT state, approval_required FROM agent_steps WHERE task_id = ? AND step_id = ?",
                (task_id, step_id),
            ).fetchone()
            if not step:
                raise AgentRuntimeError("Step not found.")
            if not step["approval_required"] or step["state"] != "awaiting_approval":
                raise AgentRuntimeError("This step is not awaiting approval.")
            now = _now()
            db.execute(
                "UPDATE agent_steps SET state = 'skipped', finished_at = ?, error = ? WHERE task_id = ? AND step_id = ?",
                (now, "User declined this approval request.", task_id, step_id),
            )
            db.execute(
                "UPDATE agent_tasks SET state = 'cancelled', error = ?, updated_at = ? WHERE task_id = ?",
                ("User declined this approval request.", now, task_id),
            )
            self._record_audit_event(
                db, task_id, "step_rejected", step_id=step_id,
                metadata={"state": "cancelled", "outcome": "user_rejected"},
            )
            db.commit()
        return self.get_task(task_id)

    @staticmethod
    def is_claim_stale(step: dict[str, Any]) -> bool:
        return step.get("state") == "running" and _claim_timestamp_is_stale(step.get("claimed_at"))

    def claim_next_step(self, task_id: str, device_id: str, device_platform: str, granted_capabilities: set[str]) -> dict[str, Any] | None:
        if not device_id or len(device_id) > 100:
            raise AgentRuntimeError("A valid device ID is required.")
        self._expire_task_if_needed(task_id)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            task = db.execute("SELECT state, expires_at, scheduled_at FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if not task:
                raise AgentRuntimeError("Task not found.")
            if task["state"] in {"completed", "failed", "cancelled"}:
                db.commit()
                return None
            if task["scheduled_at"] and task["scheduled_at"] > _now():
                db.commit()
                return None
            if task["expires_at"] and task["expires_at"] <= _now():
                db.execute("UPDATE agent_tasks SET state = 'failed', error = 'Task expired', updated_at = ? WHERE task_id = ?", (_now(), task_id))
                db.commit()
                return None
            row = db.execute(
                """SELECT * FROM agent_steps
                   WHERE task_id = ? AND state NOT IN ('completed', 'failed', 'skipped')
                   ORDER BY position LIMIT 1""",
                (task_id,),
            ).fetchone()
            stale_running_claim = bool(
                row
                and row["state"] == "running"
                and _claim_timestamp_is_stale(row["claimed_at"])
            )
            if not row or (
                row["state"] not in {"pending", "ready"}
                and not stale_running_claim
            ):
                db.commit()
                return None
            if row["approval_required"] and row["state"] != "ready" and not (
                stale_running_claim and row["approved_at"]
            ):
                db.commit()
                return None
            # Platform identity must come from the paired-device registry, not the model plan.
            if row["target_platform"] != device_platform or row["capability"] not in granted_capabilities:
                db.commit()
                return None
            db.execute(
                """UPDATE agent_steps SET state = 'running', claimed_by = ?, claimed_at = ?, attempt_count = attempt_count + 1
                   WHERE task_id = ? AND step_id = ?
                     AND (state IN ('pending', 'ready') OR (state = 'running' AND claimed_at = ?))""",
                (device_id, _now(), task_id, row["step_id"], row["claimed_at"]),
            )
            db.execute("UPDATE agent_tasks SET state = 'running', updated_at = ? WHERE task_id = ?", (_now(), task_id))
            self._record_audit_event(
                db, task_id, "step_claimed", step_id=row["step_id"],
                actor_device_id=device_id,
                metadata={"capability": row["capability"], "state": "running", "attempt": row["attempt_count"] + 1},
            )
            db.commit()
        return self.get_step(task_id, row["step_id"])

    def record_step_result(
        self,
        task_id: str,
        step_id: str,
        device_id: str,
        success: bool,
        verified: bool,
        receipt: dict[str, Any] | None = None,
        error: str | None = None,
        retryable: bool = False,
    ) -> dict[str, Any]:
        if not isinstance(receipt or {}, dict) or len(json.dumps(receipt or {}, ensure_ascii=False)) > 10000:
            raise AgentRuntimeError("Execution receipt must be an object under 10 KB.")
        self._expire_task_if_needed(task_id)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            task_row = db.execute("SELECT state FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if not task_row:
                raise AgentRuntimeError("Task not found.")
            if task_row["state"] in {"cancelled", "failed", "completed"}:
                raise AgentRuntimeError("Terminal tasks cannot accept execution results.")
            step = db.execute(
                "SELECT state, claimed_by, capability, attempt_count, max_attempts FROM agent_steps WHERE task_id = ? AND step_id = ?",
                (task_id, step_id),
            ).fetchone()
            if not step:
                raise AgentRuntimeError("Step not found.")
            if step["state"] != "running" or step["claimed_by"] != device_id:
                raise AgentRuntimeError("Only the device holding the active execution claim can submit a result.")
            # Executor success and outcome verification are separate facts. Native
            # Windows adapters can confirm that an input/action was accepted without
            # proving the app/system's final state; those successful steps must not
            # be marked failed merely because independent outcome verification is absent.
            receipt_data = dict(receipt or {})
            receipt_data["execution_success"] = bool(success)
            receipt_data["outcome_verified"] = bool(verified)
            # A step can record successful input delivery without asserting the
            # resulting application state. Keep that distinction explicit in
            # receipt_data rather than turning delivery into a false failure.
            completed = bool(success and receipt)
            should_retry = bool(
                not success
                and retryable
                and step["capability"] in RETRYABLE_CAPABILITIES
                and step["attempt_count"] < step["max_attempts"]
            )
            state = "completed" if completed else ("pending" if should_retry else "failed")
            db.execute(
                """UPDATE agent_steps
                   SET state = ?, finished_at = ?, receipt_json = ?, error = ?, receipt_expires_at = ?
                   WHERE task_id = ? AND step_id = ?""",
                (
                    state,
                    None if should_retry else _now(),
                    json.dumps(receipt_data, ensure_ascii=False),
                    None if completed else (error or "Execution was not verified."),
                    (
                        (datetime.now(timezone.utc) + SENSITIVE_RECEIPT_TTL).isoformat()
                        if step["capability"] in SENSITIVE_RECEIPT_CAPABILITIES else None
                    ),
                    task_id,
                    step_id,
                ),
            )
            # A terminal failure invalidates downstream work. Explicitly mark
            # unstarted steps skipped so progress and summaries do not leave
            # orphaned pending/approval states on a failed task.
            self._record_audit_event(
                db, task_id, "step_result_recorded", step_id=step_id,
                actor_device_id=device_id,
                metadata={
                    "capability": step["capability"],
                    "state": state,
                    "outcome": "verified" if completed else ("retry_scheduled" if should_retry else "unverified_or_failed"),
                    "verified": bool(verified),
                },
            )
            if state == "failed":
                downstream = db.execute(
                    """SELECT step_id, capability FROM agent_steps
                       WHERE task_id = ? AND position > (
                           SELECT position FROM agent_steps WHERE task_id = ? AND step_id = ?
                       ) AND state IN ('pending', 'ready', 'awaiting_approval')
                       ORDER BY position""",
                    (task_id, task_id, step_id),
                ).fetchall()
                db.execute(
                    """UPDATE agent_steps
                       SET state = 'skipped', finished_at = ?,
                           error = 'Skipped because an earlier task step failed.'
                       WHERE task_id = ? AND position > (
                           SELECT position FROM agent_steps WHERE task_id = ? AND step_id = ?
                       ) AND state IN ('pending', 'ready', 'awaiting_approval')""",
                    (_now(), task_id, task_id, step_id),
                )
                for skipped in downstream:
                    self._record_audit_event(
                        db, task_id, "step_skipped", step_id=skipped["step_id"],
                        actor_device_id=device_id,
                        metadata={
                            "capability": skipped["capability"],
                            "state": "skipped",
                            "outcome": "downstream_failure",
                        },
                    )
            remaining = db.execute(
                "SELECT COUNT(*) AS count FROM agent_steps WHERE task_id = ? AND state IN ('pending', 'ready', 'awaiting_approval', 'running')",
                (task_id,),
            ).fetchone()["count"]
            waiting_approval = db.execute(
                "SELECT COUNT(*) AS count FROM agent_steps WHERE task_id = ? AND state = 'awaiting_approval'",
                (task_id,),
            ).fetchone()["count"]
            failed = db.execute(
                "SELECT COUNT(*) AS count FROM agent_steps WHERE task_id = ? AND state = 'failed'",
                (task_id,),
            ).fetchone()["count"]
            task_state = (
                "failed" if failed else
                "awaiting_approval" if waiting_approval else
                "completed" if remaining == 0 else
                "ready"
            )
            db.execute("UPDATE agent_tasks SET state = ?, updated_at = ? WHERE task_id = ?", (task_state, _now(), task_id))
            db.commit()
        return self.get_task(task_id)

    def cancel_task(self, task_id: str) -> dict[str, Any]:
        """Cancel future work and invalidate active claims without claiming the OS action was stopped."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            task_row = db.execute(
                "SELECT state, origin_device_id FROM agent_tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
            if not task_row:
                raise AgentRuntimeError("Task not found.")
            cursor = db.execute(
                "UPDATE agent_tasks SET state = 'cancelled', updated_at = ?, error = 'Cancelled by the task owner.' WHERE task_id = ? AND state NOT IN ('completed', 'failed', 'cancelled')",
                (_now(), task_id),
            )
            if cursor.rowcount > 0:
                now = _now()
                db.execute(
                    """UPDATE agent_steps SET state = 'skipped', finished_at = ?,
                       error = 'Skipped because the task was cancelled.'
                       WHERE task_id = ? AND state IN ('pending', 'ready', 'awaiting_approval')""",
                    (now, task_id),
                )
                # A running external action cannot necessarily be interrupted.
                # Invalidate its lease and mark its outcome indeterminate so a
                # late worker receipt cannot turn a cancelled task into success.
                running = db.execute(
                    "SELECT step_id, capability FROM agent_steps WHERE task_id = ? AND state = 'running'",
                    (task_id,),
                ).fetchall()
                db.execute(
                    """UPDATE agent_steps SET state = 'failed', finished_at = ?,
                       error = 'Task cancelled while this action was running; external outcome may be unknown and late results are rejected.',
                       claimed_by = NULL, claimed_at = NULL
                       WHERE task_id = ? AND state = 'running'""",
                    (now, task_id),
                )
                for step in running:
                    self._record_audit_event(
                        db, task_id, "step_interrupted_by_cancellation",
                        step_id=step["step_id"],
                        actor_device_id=task_row["origin_device_id"],
                        metadata={"capability": step["capability"], "state": "failed", "outcome": "cancelled_outcome_unknown"},
                    )
                self._record_audit_event(
                    db, task_id, "task_cancelled",
                    actor_device_id=task_row["origin_device_id"],
                    metadata={"state": "cancelled", "outcome": "cancelled_by_origin_or_owner"},
                )
            db.commit()
        return self.get_task(task_id)

    def get_step(self, task_id: str, step_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM agent_steps WHERE task_id = ? AND step_id = ?",
                (task_id, step_id),
            ).fetchone()
        return self._step_dict(row) if row else None

    def _purge_expired_sensitive_task_data(self) -> None:
        """Redact sensitive receipts and task arguments after their short retention window."""
        redacted = json.dumps({
            "evidence_redacted": True,
            "redaction_reason": "Sensitive screen/file evidence expired after one hour.",
        })
        with self._connect() as db:
            db.execute(
                """UPDATE agent_steps
                   SET receipt_json = ?, receipt_expires_at = NULL
                   WHERE receipt_expires_at IS NOT NULL AND receipt_expires_at <= ?""",
                (redacted, _now()),
            )
            sensitive_capabilities = sorted(SENSITIVE_ARGUMENT_CAPABILITIES)
            capability_placeholders = ", ".join("?" for _ in sensitive_capabilities)
            db.execute(
                f"""UPDATE agent_steps SET arguments_json = ?
                   WHERE capability IN ({capability_placeholders})
                     AND task_id IN (
                         SELECT task_id FROM agent_tasks
                         WHERE expires_at IS NOT NULL AND expires_at <= ?
                     )""",
                ('{"evidence_redacted":true}', *sensitive_capabilities, _now()),
            )

    def _expire_task_if_needed(self, task_id: str) -> bool:
        """Atomically fail expired tasks and invalidate every unstarted step."""
        now = _now()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            task = db.execute(
                "SELECT state, expires_at FROM agent_tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            if not task:
                db.commit()
                return False
            if task["state"] in {"completed", "failed", "cancelled"} or not task["expires_at"] or task["expires_at"] > now:
                db.commit()
                return False
            db.execute(
                """UPDATE agent_tasks SET state = 'failed', error = 'Task expired',
                   updated_at = ? WHERE task_id = ? AND state NOT IN ('completed','failed','cancelled')""",
                (now, task_id),
            )
            db.execute(
                """UPDATE agent_steps SET state = 'skipped', finished_at = ?,
                   error = 'Task expired before this step could start.'
                   WHERE task_id = ? AND state IN ('pending','ready','awaiting_approval')""",
                (now, task_id),
            )
            db.execute(
                """UPDATE agent_steps SET state = 'failed', finished_at = ?,
                   error = 'Task expired while execution was in progress; the late result will be discarded.'
                   WHERE task_id = ? AND state = 'running'""",
                (now, task_id),
            )
            self._record_audit_event(
                db, task_id, "task_expired",
                metadata={"state": "failed", "outcome": "expired"},
            )
            db.commit()
            return True

    def get_task(self, task_id: str) -> dict[str, Any]:
        self._expire_task_if_needed(task_id)
        self._purge_expired_sensitive_task_data()
        with self._connect() as db:
            task = db.execute("SELECT * FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if not task:
                raise AgentRuntimeError("Task not found.")
            steps = db.execute(
                "SELECT * FROM agent_steps WHERE task_id = ? ORDER BY position",
                (task_id,),
            ).fetchall()
            audit_rows = db.execute(
                """SELECT event_id, event_type, step_id, actor_device_id, occurred_at, metadata_json
                   FROM agent_audit_events WHERE task_id = ? ORDER BY event_id""",
                (task_id,),
            ).fetchall()
        step_items = [self._step_dict(row) for row in steps]
        terminal = {"completed", "failed", "skipped"}
        completed_count = sum(1 for item in step_items if item["state"] == "completed")
        remaining = [item for item in step_items if item["state"] not in terminal]
        active = next((item for item in remaining if item["state"] == "running"), None)
        terminal_task = task["state"] in {"completed", "failed", "cancelled"}
        next_item = None if terminal_task else (active or (remaining[0] if remaining else None))
        task_error = task["error"] or next((
            item["error"] for item in step_items
            if item["state"] == "failed" and item.get("error")
        ), None)
        total = len(step_items)
        completed_items = [item for item in step_items if item["state"] == "completed"]
        failed_items = [item for item in step_items if item["state"] == "failed"]
        skipped_items = [item for item in step_items if item["state"] == "skipped"]
        approval_items = [item for item in step_items if item["state"] == "awaiting_approval"]
        running_items = [item for item in step_items if item["state"] == "running"]
        pending_items = [item for item in step_items if item["state"] == "pending"]
        unverified_items = [
            item for item in failed_items
            if isinstance(item.get("receipt"), dict)
            and isinstance(item["receipt"].get("verification"), dict)
            and item["receipt"]["verification"].get("verified") is False
        ]
        if completed_count and (failed_items or skipped_items or task["state"] == "cancelled"):
            outcome = "partial_completion"
        elif task["state"] == "completed":
            outcome = "completed"
        elif task["state"] == "failed":
            outcome = "failed"
        elif task["state"] == "cancelled":
            outcome = "cancelled"
        elif approval_items:
            outcome = "awaiting_approval"
        else:
            outcome = "in_progress"
        return {
            "task_id": task["task_id"],
            "goal": task["goal"],
            "origin_device_id": task["origin_device_id"],
            "owner_user_id": task["owner_user_id"],
            "state": task["state"],
            "created_at": task["created_at"],
            "updated_at": task["updated_at"],
            "expires_at": task["expires_at"],
            "scheduled_at": task["scheduled_at"],
            "error": task_error,
            "progress": {
                "completed": completed_count,
                "total": total,
                "percent": int(completed_count * 100 / total) if total else 0,
                "remaining": len(remaining),
            },
            "current_step": active,
            "next_step": next_item,
            "waiting_for_approval": any(item["state"] == "awaiting_approval" for item in step_items),
            "audit_events": [
                {
                    "event_id": row["event_id"],
                    "event_type": row["event_type"],
                    "step_id": row["step_id"],
                    "actor_device_id": row["actor_device_id"],
                    "occurred_at": row["occurred_at"],
                    "metadata": json.loads(row["metadata_json"]),
                }
                for row in audit_rows
            ],
            "summary": {
                "outcome": outcome,
                "total": total,
                "completed": len(completed_items),
                "failed": len(failed_items),
                "skipped": len(skipped_items),
                "unverified": len(unverified_items),
                "awaiting_approval": len(approval_items),
                "running": len(running_items),
                "pending": len(pending_items),
                "remaining": len(remaining),
            },
            "steps": step_items,
        }

    def list_tasks(self, limit: int = 20, user_id: str | None = None) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 100))
        with self._connect() as db:
            if user_id is None:
                rows = db.execute("SELECT task_id FROM agent_tasks ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
            elif user_id == "":
                rows = db.execute(
                    "SELECT task_id FROM agent_tasks WHERE owner_user_id IS NULL ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT task_id FROM agent_tasks WHERE owner_user_id = ? ORDER BY created_at DESC LIMIT ?",
                    (user_id, limit),
                ).fetchall()
        return [self.get_task(row["task_id"]) for row in rows]

    @staticmethod
    def _step_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "step_id": row["step_id"],
            "position": row["position"],
            "capability": row["capability"],
            "target_platform": row["target_platform"],
            "title": row["title"],
            "arguments": json.loads(row["arguments_json"]),
            "state": row["state"],
            "approval_required": bool(row["approval_required"]),
            "approved_at": row["approved_at"],
            "idempotency_key": row["idempotency_key"],
            "claimed_by": row["claimed_by"],
            "claimed_at": row["claimed_at"],
            "attempt_count": row["attempt_count"],
            "max_attempts": row["max_attempts"],
            "finished_at": row["finished_at"],
            "receipt": json.loads(row["receipt_json"]) if row["receipt_json"] else None,
            "error": row["error"],
        }
