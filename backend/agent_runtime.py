"""Durable, permission-aware task state for VOSI's cross-device agent foundation.

This module deliberately does not execute operating-system or browser actions.
Adapters must be registered separately and must return verified execution receipts.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from autonomous_task_intelligence import build_mission_resume_context


CAPABILITIES: dict[str, dict[str, Any]] = {
    "screen.observe": {
        "platforms": ["desktop", "android"],
        "risk": "medium",
        "requires_permission": True,
        "requires_approval": True,
        "reversible": True,
        "description": "Read bounded non-editable UI labels from the foreground Windows window or explicitly enabled Android Accessibility service after task approval.",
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
        "platforms": ["desktop", "android"],
        "risk": "high",
        "requires_permission": True,
        "requires_approval": True,
        "reversible": False,
        "description": "Click one exact, unique, visible, enabled accessible UI control by its user-specified label after paired-device approval and live re-identification; Android requires the explicitly enabled CHERRY AI Accessibility service.",
    },
    "device.ui.click_element": {
        "platforms": ["desktop"],
        "risk": "high",
        "requires_permission": True,
        "requires_approval": True,
        "reversible": False,
        "description": "Click one freshly identified accessible UI element after paired-device approval, local confirmation and live element re-identification.",
    },
    "device.window.list": {
        "platforms": ["desktop"], "risk": "low", "requires_permission": True,
        "requires_approval": False, "reversible": True,
        "description": "List visible window titles only.",
    },
    "device.window.focus": {
        "platforms": ["desktop"], "risk": "medium", "requires_permission": True,
        "requires_approval": True, "reversible": True,
        "description": "Focus one visible window whose title uniquely contains the requested text.",
    },
    "device.clipboard.read": {
        "platforms": ["desktop"], "risk": "high", "requires_permission": True,
        "requires_approval": True, "reversible": True,
        "description": "Read clipboard text after approval. The live receipt stores length only.",
    },
    "device.clipboard.write": {
        "platforms": ["desktop"], "risk": "high", "requires_permission": True,
        "requires_approval": True, "reversible": False,
        "description": "Replace clipboard text after approval.",
    },
    "device.dialog.respond": {
        "platforms": ["desktop"], "risk": "high", "requires_permission": True,
        "requires_approval": True, "reversible": False,
        "description": "Click one allow-listed dialog button after approval.",
    },
    "device.dialog.file": {
        "platforms": ["desktop"], "risk": "high", "requires_permission": True,
        "requires_approval": True, "reversible": False,
        "description": "Type a bounded known-folder path into an already open file dialog.",
    },
    "device.browser.find": {
        "platforms": ["desktop"], "risk": "medium", "requires_permission": True,
        "requires_approval": True, "reversible": True,
        "description": "Open find-on-page and type a short query.",
    },
    "browser.search_products": {
        "platforms": ["browser"],
        "risk": "low",
        "requires_permission": True,
        "requires_approval": False,
        "reversible": True,
        "description": "Search public product listings on a supported site.",
    },
    "browser.research_public_web": {
        "platforms": ["browser"],
        "risk": "low",
        "requires_permission": True,
        "requires_approval": False,
        "reversible": True,
        "description": "Search public web sources and collect bounded research evidence without interacting with websites.",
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
        "requires_approval": True, "reversible": True,
        "description": "Launch one allow-listed Windows app only after the originating device approves it.",
    },
    "device.android.app.launch": {
        "platforms": ["android"], "risk": "low", "requires_permission": True,
        "requires_approval": False, "reversible": True,
        "description": "Launch one uniquely matched installed Android app by its exact visible launcher label; no arbitrary intents or shell commands.",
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

TASK_STATES = {"scheduled", "planned", "awaiting_approval", "awaiting_verification", "ready", "running", "paused", "completed", "failed", "cancelled", "skipped"}
STEP_STATES = {"pending", "awaiting_approval", "awaiting_verification", "ready", "running", "completed", "failed", "skipped"}
_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,99}$")



def _approval_cannot_be_lowered(capability: Any, arguments: Any) -> bool:
    """Send, delete, pay, quit, close, and secrets stay behind approval."""
    import sys
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    try:
        from desktop.secret_policy import approval_cannot_be_lowered
    except Exception:
        return False
    return bool(approval_cannot_be_lowered(capability, arguments))


def _guard_desktop_batch(steps: list[dict[str, Any]]) -> None:
    """Refuse a desktop batch that fails the plan guard before it is stored."""
    desktop_steps = [step for step in steps if step.get("target_platform") == "desktop"]
    if not desktop_steps:
        return
    import sys
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    try:
        from desktop.plan_guard import validate_desktop_plan
        result = validate_desktop_plan(desktop_steps)
    except AgentRuntimeError:
        raise
    except Exception as exc:
        raise AgentRuntimeError("Desktop plan could not be checked.") from exc
    if not result.ok:
        message = result.issues[0].message if result.issues else "Desktop plan was refused."
        raise AgentRuntimeError(f"Desktop plan refused: {message}")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()

CLAIM_LEASE_SECONDS = 300

# Only idempotent, low-risk operations may opt into one bounded retry.
RETRYABLE_CAPABILITIES = {"device.volume.set", "browser.search_products", "browser.research_public_web"}
RETRYABLE_ERROR_CODES = {"network_timeout", "device_busy", "executor_unavailable", "rate_limited"}
RETRY_BACKOFF_SECONDS = (2, 10)
SENSITIVE_RECEIPT_CAPABILITIES = {"screen.observe", "screen.capture_ocr", "screen.inspect_elements", "screen.inspect_context", "screen.verify_text", "screen.verify_control", "screen.verify_change", "device.ui.click_element", "device.ui.click_named_element", "device.files.list", "device.files.preview", "device.keyboard.type_text", "browser.search_products", "browser.research_public_web"}
SENSITIVE_RECEIPT_TTL = timedelta(hours=1)
APPROVAL_TASK_TTL = timedelta(minutes=15)
SENSITIVE_ARGUMENT_CAPABILITIES = {"device.files.create_text", "device.keyboard.type_text", "screen.verify_text", "screen.verify_control", "browser.search_products", "browser.research_public_web"}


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


def _assert_device_active_in_transaction(db: sqlite3.Connection, device_id: str, action: str) -> None:
    """Fence result/verification writes against device revocation in the same transaction."""
    table = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='paired_devices'"
    ).fetchone()
    if not table:
        return
    registered = db.execute(
        "SELECT revoked_at FROM paired_devices WHERE device_id = ?", (device_id,)
    ).fetchone()
    if registered is None or registered["revoked_at"] is not None:
        raise AgentRuntimeError(f"Revoked devices or unregistered devices cannot {action}.")


class AgentRuntimeError(ValueError):
    """Raised when a task or step violates the VOSI agent contract."""


class AgentRuntime:
    """SQLite-backed task plan, approval, and execution-receipt ledger."""

    def __init__(self, database_path: str | Path):
        self.database_path = str(database_path)
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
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
                    error TEXT,
                    checkpoint_step_id TEXT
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
                    dependencies_json TEXT NOT NULL DEFAULT '[]',
                    expected_outcome TEXT,
                    retry_at TEXT,
                    last_error_code TEXT,
                    checkpoint_after INTEGER NOT NULL DEFAULT 0,
                    checkpoint_released INTEGER NOT NULL DEFAULT 0,
                    verification_required INTEGER NOT NULL DEFAULT 0,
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
            if "checkpoint_step_id" not in columns:
                db.execute("ALTER TABLE agent_tasks ADD COLUMN checkpoint_step_id TEXT")
            db.execute("CREATE INDEX IF NOT EXISTS idx_agent_tasks_owner_created ON agent_tasks(owner_user_id, created_at)")
            step_columns = {row["name"] for row in db.execute("PRAGMA table_info(agent_steps)").fetchall()}
            if "attempt_count" not in step_columns:
                db.execute("ALTER TABLE agent_steps ADD COLUMN attempt_count INTEGER NOT NULL DEFAULT 0")
            if "max_attempts" not in step_columns:
                db.execute("ALTER TABLE agent_steps ADD COLUMN max_attempts INTEGER NOT NULL DEFAULT 1")
            if "receipt_expires_at" not in step_columns:
                db.execute("ALTER TABLE agent_steps ADD COLUMN receipt_expires_at TEXT")
            if "dependencies_json" not in step_columns:
                db.execute("ALTER TABLE agent_steps ADD COLUMN dependencies_json TEXT NOT NULL DEFAULT '[]'")
                # Existing tasks were strictly sequential before dependency graphs
                # existed. Preserve that behavior instead of silently treating every
                # migrated legacy step as independent.
                legacy_steps = db.execute(
                    "SELECT task_id, step_id, position FROM agent_steps ORDER BY task_id, position"
                ).fetchall()
                previous_by_task: dict[str, str] = {}
                for legacy_step in legacy_steps:
                    previous = previous_by_task.get(legacy_step["task_id"])
                    db.execute(
                        "UPDATE agent_steps SET dependencies_json = ? WHERE task_id = ? AND step_id = ?",
                        (json.dumps([previous] if previous else []), legacy_step["task_id"], legacy_step["step_id"]),
                    )
                    previous_by_task[legacy_step["task_id"]] = legacy_step["step_id"]
            if "expected_outcome" not in step_columns:
                db.execute("ALTER TABLE agent_steps ADD COLUMN expected_outcome TEXT")
            if "retry_at" not in step_columns:
                db.execute("ALTER TABLE agent_steps ADD COLUMN retry_at TEXT")
            if "last_error_code" not in step_columns:
                db.execute("ALTER TABLE agent_steps ADD COLUMN last_error_code TEXT")
            if "checkpoint_after" not in step_columns:
                db.execute("ALTER TABLE agent_steps ADD COLUMN checkpoint_after INTEGER NOT NULL DEFAULT 0")
            if "checkpoint_released" not in step_columns:
                db.execute("ALTER TABLE agent_steps ADD COLUMN checkpoint_released INTEGER NOT NULL DEFAULT 0")
            if "verification_required" not in step_columns:
                db.execute("ALTER TABLE agent_steps ADD COLUMN verification_required INTEGER NOT NULL DEFAULT 0")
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
            audit_columns = {row["name"] for row in db.execute("PRAGMA table_info(agent_audit_events)").fetchall()}
            if "prev_hash" not in audit_columns:
                db.execute("ALTER TABLE agent_audit_events ADD COLUMN prev_hash TEXT NOT NULL DEFAULT ''")
            if "event_hash" not in audit_columns:
                db.execute("ALTER TABLE agent_audit_events ADD COLUMN event_hash TEXT NOT NULL DEFAULT ''")
            previous_by_task: dict[str, str] = {}
            legacy_events = db.execute(
                """SELECT event_id, task_id, step_id, event_type, actor_device_id,
                          occurred_at, metadata_json, prev_hash, event_hash
                   FROM agent_audit_events ORDER BY task_id, event_id"""
            ).fetchall()
            for event in legacy_events:
                previous = previous_by_task.get(event["task_id"], "")
                if not event["event_hash"]:
                    digest = self._audit_event_digest(
                        event["event_id"], event["task_id"], event["step_id"],
                        event["event_type"], event["actor_device_id"],
                        event["occurred_at"], event["metadata_json"], previous,
                    )
                    db.execute(
                        "UPDATE agent_audit_events SET prev_hash = ?, event_hash = ? WHERE event_id = ?",
                        (previous, digest, event["event_id"]),
                    )
                    previous_by_task[event["task_id"]] = digest
                else:
                    previous_by_task[event["task_id"]] = event["event_hash"]
            db.execute(
                """CREATE TRIGGER IF NOT EXISTS agent_audit_events_no_update
                   BEFORE UPDATE ON agent_audit_events
                   WHEN OLD.event_hash != ''
                   BEGIN SELECT RAISE(ABORT, 'audit events are append-only'); END"""
            )
            db.execute(
                """CREATE TRIGGER IF NOT EXISTS agent_audit_events_no_delete
                   BEFORE DELETE ON agent_audit_events
                   BEGIN SELECT RAISE(ABORT, 'audit events are append-only'); END"""
            )
            db.execute("CREATE INDEX IF NOT EXISTS idx_agent_audit_task_event ON agent_audit_events(task_id, event_id)")
            db.commit()

    def _connect(self):
        db = sqlite3.connect(self.database_path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA busy_timeout = 10000")
        return db

    @staticmethod
    def _audit_event_digest(
        event_id: int, task_id: str, step_id: str | None, event_type: str,
        actor_device_id: str | None, occurred_at: str, metadata_json: str, prev_hash: str,
    ) -> str:
        payload = json.dumps(
            {
                "event_id": event_id, "task_id": task_id, "step_id": step_id,
                "event_type": event_type, "actor_device_id": actor_device_id,
                "occurred_at": occurred_at, "metadata_json": metadata_json,
                "prev_hash": prev_hash,
            },
            ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    def _record_task_state_change(
        db: sqlite3.Connection,
        task_id: str,
        previous_state: str,
        new_state: str,
        *,
        actor_device_id: str | None = None,
        outcome: str = "state_transition",
    ) -> None:
        if previous_state != new_state:
            AgentRuntime._record_audit_event(
                db, task_id, "task_state_changed",
                actor_device_id=actor_device_id,
                metadata={"state": new_state, "outcome": outcome},
            )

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
        # Completion receipts retain only bounded, non-sensitive step summaries.
        # Evidence text and action arguments never enter the audit metadata.
        step_results = (metadata or {}).get("step_results")
        if isinstance(step_results, list) and len(step_results) <= 30:
            safe_results = []
            for item in step_results:
                if not isinstance(item, dict):
                    safe_results = []
                    break
                step_id = item.get("step_id")
                execution_success = item.get("execution_success")
                outcome_verified = item.get("outcome_verified")
                receipt_sha256 = item.get("receipt_sha256")
                if (
                    not isinstance(step_id, str) or not _ID_RE.fullmatch(step_id)
                    or not isinstance(execution_success, bool)
                    or not isinstance(outcome_verified, bool)
                    or not isinstance(receipt_sha256, str)
                    or not re.fullmatch(r"[a-f0-9]{64}", receipt_sha256)
                ):
                    safe_results = []
                    break
                safe_results.append({
                    "step_id": step_id,
                    "execution_success": execution_success,
                    "outcome_verified": outcome_verified,
                    "receipt_sha256": receipt_sha256,
                })
            if len(safe_results) == len(step_results):
                safe_metadata["step_results"] = safe_results
        encoded = json.dumps(safe_metadata, ensure_ascii=False)
        if len(encoded) > 8000:
            encoded = "{}"
        occurred_at = _now()
        previous = db.execute(
            "SELECT event_hash FROM agent_audit_events WHERE task_id = ? ORDER BY event_id DESC LIMIT 1",
            (task_id,),
        ).fetchone()
        previous_hash = previous["event_hash"] if previous else ""
        cursor = db.execute(
            """INSERT INTO agent_audit_events
               (task_id, step_id, event_type, actor_device_id, occurred_at, metadata_json, prev_hash, event_hash)
               VALUES (?, ?, ?, ?, ?, ?, ?, '')""",
            (task_id, step_id, event_type[:64], actor_device_id, occurred_at, encoded, previous_hash),
        )
        event_id = cursor.lastrowid
        digest = AgentRuntime._audit_event_digest(
            event_id, task_id, step_id, event_type[:64], actor_device_id,
            occurred_at, encoded, previous_hash,
        )
        db.execute(
            "UPDATE agent_audit_events SET event_hash = ? WHERE event_id = ? AND event_hash = ''",
            (digest, event_id),
        )

    @staticmethod
    def list_capabilities() -> list[dict[str, Any]]:
        return [{"name": name, **details} for name, details in CAPABILITIES.items()]

    def _publish_live_action(self, task: dict[str, Any] | None, *, step_id: str | None = None, phase: str | None = None) -> None:
        """Notify the desktop island. Display delivery never changes the ledger result."""
        if not isinstance(task, dict):
            return
        try:
            from action_event_bridge import publish_task_transition
            publish_task_transition(task, step_id=step_id, phase=phase)
        except Exception:
            return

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
            # Callers predating Phase 7.2 supplied only an ordered list.
            # Preserve their sequential semantics; an explicit [] means independent.
            dependencies = raw.get(
                "depends_on",
                [normalized[-1]["step_id"]] if normalized else [],
            )
            if (not isinstance(dependencies, list) or len(dependencies) > 5
                    or any(not isinstance(dep, str) or not dep or len(dep) > 100 for dep in dependencies)
                    or len(set(dependencies)) != len(dependencies)
                    or step_id in dependencies
                    or any(dep not in seen_ids for dep in dependencies)):
                raise AgentRuntimeError("Step dependencies must be unique references to earlier steps (maximum 5).")
            verification_required = raw.get("verification_required", False)
            if not isinstance(verification_required, bool):
                raise AgentRuntimeError("verification_required must be a boolean.")
            requested_approval = raw.get("approval_required", False)
            if not isinstance(requested_approval, bool):
                raise AgentRuntimeError("approval_required must be a boolean.")
            approval_required = bool(metadata["requires_approval"] or requested_approval)
            if _approval_cannot_be_lowered(capability, arguments):
                approval_required = True
            if verification_required and not isinstance(raw.get("expected_outcome"), str):
                raise AgentRuntimeError("Steps requiring outcome verification must declare an expected_outcome.")
            checkpoint_after = raw.get("checkpoint_after", False)
            if not isinstance(checkpoint_after, bool):
                raise AgentRuntimeError("checkpoint_after must be a boolean.")
            expected_outcome = raw.get("expected_outcome")
            if expected_outcome is not None and (
                not isinstance(expected_outcome, str) or not expected_outcome.strip()
                or len(expected_outcome.strip()) > 300
            ):
                raise AgentRuntimeError("Expected outcome must be non-empty text up to 300 characters.")
            seen_ids.add(step_id)
            normalized.append({
                "step_id": step_id,
                "position": position,
                "capability": capability,
                "target_platform": platform,
                "title": title,
                "arguments": arguments,
                "depends_on": list(dependencies),
                "expected_outcome": expected_outcome.strip() if isinstance(expected_outcome, str) else None,
                "checkpoint_after": checkpoint_after,
                "verification_required": verification_required,
                "approval_required": approval_required,
                "max_attempts": 2 if capability in RETRYABLE_CAPABILITIES else 1,
                "state": "awaiting_approval" if approval_required else "pending",
                "idempotency_key": uuid.uuid4().hex,
            })


        _guard_desktop_batch(normalized)
        task_id = uuid.uuid4().hex
        now = _now()
        schedule_datetime = None
        if scheduled_at is not None:
            try:
                parsed_schedule = datetime.fromisoformat(str(scheduled_at).replace("Z", "+00:00"))
                if parsed_schedule.tzinfo is None:
                    raise ValueError("timezone required")
                schedule_datetime = parsed_schedule.astimezone(timezone.utc)
            except (TypeError, ValueError) as exc:
                raise AgentRuntimeError("scheduled_at must be an ISO-8601 timestamp with a timezone.") from exc
            schedule_now = datetime.now(timezone.utc)
            if schedule_datetime < schedule_now + timedelta(minutes=1) or schedule_datetime > schedule_now + timedelta(days=30):
                raise AgentRuntimeError("Scheduled tasks must be at least one minute and no more than 30 days in the future.")
            scheduled_at = schedule_datetime.isoformat()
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
            db.execute("BEGIN IMMEDIATE")
            if idempotency_key:
                existing = db.execute(
                    "SELECT task_id FROM agent_tasks WHERE idempotency_key = ?",
                    (stored_idempotency_key,),
                ).fetchone()
                if existing:
                    db.commit()
                    existing_task = self.get_task(existing["task_id"])
                    self._publish_live_action(existing_task)
                    return existing_task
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
                        state, approval_required, idempotency_key, max_attempts,
                        dependencies_json, expected_outcome, checkpoint_after, verification_required)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        task_id, step["step_id"], step["position"], step["capability"],
                        step["target_platform"], step["title"],
                        json.dumps(step["arguments"], ensure_ascii=False),
                        step["state"], int(step["approval_required"]), step["idempotency_key"], step["max_attempts"],
                        json.dumps(step["depends_on"], ensure_ascii=False), step["expected_outcome"], int(step["checkpoint_after"]), int(step["verification_required"]),
                    ),
                )
            db.commit()
        created = self.get_task(task_id)
        self._publish_live_action(created)
        return created

    def approve_step(self, task_id: str, step_id: str) -> dict[str, Any]:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            task = db.execute("SELECT state, scheduled_at FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if not task:
                raise AgentRuntimeError("Task not found.")
            if task["state"] in {"completed", "failed", "cancelled", "skipped"}:
                raise AgentRuntimeError("Terminal tasks cannot accept approval changes.")
            if task["state"] == "paused":
                raise AgentRuntimeError("Task is paused at a checkpoint. Resume it before approving further steps.")
            if self._task_expired(task_id, db):
                now = _now()
                db.execute("UPDATE agent_tasks SET state = 'failed', error = 'Task expired', updated_at = ? WHERE task_id = ?", (now, task_id))
                db.execute("UPDATE agent_steps SET state = 'skipped', finished_at = ?, error = 'Task expired before approval.' WHERE task_id = ? AND state IN ('pending','ready','awaiting_approval')", (now, task_id))
                self._record_task_state_change(db, task_id, task["state"], "failed", outcome="task_expired")
                self._record_audit_event(db, task_id, "task_expired", metadata={"state": "failed", "outcome": "expired"})
                db.commit()
                raise AgentRuntimeError("Task expired. Create a new request before approving.")
            step = db.execute(
                "SELECT state, approval_required, dependencies_json FROM agent_steps WHERE task_id = ? AND step_id = ?",
                (task_id, step_id),
            ).fetchone()
            if not step:
                raise AgentRuntimeError("Step not found.")
            if not step["approval_required"]:
                raise AgentRuntimeError("This step does not require an approval override.")
            dependencies = json.loads(step["dependencies_json"] or "[]")
            if dependencies:
                placeholders = ",".join("?" for _ in dependencies)
                predecessors = db.execute(
                    f"SELECT step_id, state, receipt_json FROM agent_steps WHERE task_id = ? AND step_id IN ({placeholders})",
                    (task_id, *dependencies),
                ).fetchall()
                predecessor_by_id = {item["step_id"]: item for item in predecessors}
                if len(predecessor_by_id) != len(dependencies) or any(
                    predecessor_by_id[dependency]["state"] != "completed"
                    or not isinstance(json.loads(predecessor_by_id[dependency]["receipt_json"] or "null"), dict)
                    or json.loads(predecessor_by_id[dependency]["receipt_json"] or "null").get("execution_success") is not True
                    for dependency in dependencies
                ):
                    raise AgentRuntimeError("This action cannot be approved until earlier task steps (its dependencies) have successful execution receipts.")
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
            running = db.execute(
                "SELECT COUNT(*) AS count FROM agent_steps WHERE task_id = ? AND state = 'running'",
                (task_id,),
            ).fetchone()["count"]
            state = (
                "scheduled" if task["scheduled_at"] and task["scheduled_at"] > _now() else
                "running" if running else
                "awaiting_approval" if remaining else
                "ready"
            )
            db.execute("UPDATE agent_tasks SET state = ?, updated_at = ? WHERE task_id = ?", (state, _now(), task_id))
            self._record_task_state_change(
                db, task_id, task["state"], state, outcome="step_approved"
            )
            db.commit()
        approved = self.get_task(task_id)
        self._publish_live_action(approved, step_id=step_id)
        return approved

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
            if task["state"] in {"completed", "failed", "cancelled", "skipped"}:
                raise AgentRuntimeError("Terminal tasks cannot accept approval changes.")
            if self._task_expired(task_id, db):
                now = _now()
                db.execute("UPDATE agent_tasks SET state = 'failed', error = 'Task expired', updated_at = ? WHERE task_id = ?", (now, task_id))
                db.execute("UPDATE agent_steps SET state = 'skipped', finished_at = ?, error = 'Task expired before rejection.' WHERE task_id = ? AND state IN ('pending','ready','awaiting_approval')", (now, task_id))
                self._record_task_state_change(db, task_id, task["state"], "failed", outcome="task_expired")
                self._record_audit_event(db, task_id, "task_expired", metadata={"state": "failed", "outcome": "expired"})
                db.commit()
                raise AgentRuntimeError("Task expired. It can no longer be approved or rejected.")
            step = db.execute(
                "SELECT state, approval_required, dependencies_json FROM agent_steps WHERE task_id = ? AND step_id = ?",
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
            self._record_task_state_change(
                db, task_id, task["state"], "cancelled", outcome="approval_rejected"
            )
            self._record_audit_event(
                db, task_id, "step_rejected", step_id=step_id,
                metadata={"state": "cancelled", "outcome": "user_rejected"},
            )
            db.commit()
        rejected = self.get_task(task_id)
        self._publish_live_action(rejected, step_id=step_id, phase="REJECTED")
        return rejected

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
            if task["state"] in {"completed", "failed", "cancelled", "skipped", "paused"}:
                db.commit()
                return None
            self._ensure_pause_hold_table(db)
            if db.execute("SELECT 1 FROM agent_task_pause_holds WHERE task_id = ?", (task_id,)).fetchone():
                db.commit()
                return None
            if task["scheduled_at"] and task["scheduled_at"] > _now():
                db.commit()
                return None
            if task["expires_at"] and task["expires_at"] <= _now():
                db.execute("UPDATE agent_tasks SET state = 'failed', error = 'Task expired', updated_at = ? WHERE task_id = ?", (_now(), task_id))
                db.commit()
                return None
            # A stale claim for a non-idempotent action has an unknown external
            # outcome. Never hand it to another worker: invalidate the task and
            # fail closed. Only explicitly allowlisted idempotent operations may
            # be reclaimed, and only while their bounded attempt budget remains.
            stale_running = db.execute(
                """SELECT step_id, capability, attempt_count, max_attempts, claimed_at
                   FROM agent_steps WHERE task_id = ? AND state = 'running'""",
                (task_id,),
            ).fetchall()
            uncertain_claim = next((
                item for item in stale_running
                if _claim_timestamp_is_stale(item["claimed_at"])
                and (
                    item["capability"] not in RETRYABLE_CAPABILITIES
                    or item["attempt_count"] >= item["max_attempts"]
                )
            ), None)
            if uncertain_claim:
                failed_at = _now()
                uncertain_error = (
                    "Execution lease expired while an action was in progress; "
                    "external outcome is unknown. Automatic replay is disabled."
                )
                db.execute(
                    """UPDATE agent_steps SET state = 'failed', finished_at = ?, error = ?,
                       claimed_by = NULL, claimed_at = NULL
                       WHERE task_id = ? AND step_id = ? AND state = 'running'
                         AND attempt_count = ?""",
                    (failed_at, uncertain_error, task_id, uncertain_claim["step_id"],
                     uncertain_claim["attempt_count"]),
                )
                db.execute(
                    """UPDATE agent_steps SET state = 'failed', finished_at = ?,
                       error = ?, claimed_by = NULL, claimed_at = NULL
                       WHERE task_id = ? AND state = 'running' AND step_id <> ?""",
                    (failed_at,
                     "Task stopped after another action outcome became unknown; late results will be rejected.",
                     task_id, uncertain_claim["step_id"]),
                )
                db.execute(
                    """UPDATE agent_steps SET state = 'skipped', finished_at = ?, error = ?
                       WHERE task_id = ? AND state IN
                         ('pending', 'ready', 'awaiting_approval', 'awaiting_verification')""",
                    (failed_at,
                     "Task stopped because a previous action outcome is unknown.",
                     task_id),
                )
                db.execute(
                    "UPDATE agent_tasks SET state = 'failed', error = ?, updated_at = ? WHERE task_id = ?",
                    (uncertain_error, failed_at, task_id),
                )
                self._record_task_state_change(
                    db, task_id, task["state"], "failed", actor_device_id=device_id,
                    outcome="stale_claim_outcome_unknown",
                )
                self._record_audit_event(
                    db, task_id, "stale_claim_outcome_unknown",
                    step_id=uncertain_claim["step_id"], actor_device_id=device_id,
                    metadata={
                        "capability": uncertain_claim["capability"],
                        "attempt": uncertain_claim["attempt_count"],
                        "state": "failed", "automatic_replay": False,
                    },
                )
                db.commit()
                return None

            active_device_claim = db.execute(
                "SELECT claimed_at FROM agent_steps WHERE task_id = ? AND claimed_by = ? AND state = 'running' LIMIT 1",
                (task_id, device_id),
            ).fetchone()
            if active_device_claim and not _claim_timestamp_is_stale(active_device_claim["claimed_at"]):
                db.commit()
                return None
            # A completed checkpoint is a hard barrier: no new work may be
            # claimed after it, even while already-running independent work settles.
            checkpoint_barrier = db.execute(
                "SELECT step_id FROM agent_steps WHERE task_id = ? AND checkpoint_after = 1 AND checkpoint_released = 0 AND state = 'completed' ORDER BY position DESC LIMIT 1",
                (task_id,),
            ).fetchone()
            unfinished_after_checkpoint = db.execute(
                "SELECT 1 FROM agent_steps WHERE task_id = ? AND state IN ('pending','ready','awaiting_approval','awaiting_verification','running') LIMIT 1",
                (task_id,),
            ).fetchone()
            if checkpoint_barrier and unfinished_after_checkpoint:
                running_claims = db.execute(
                    "SELECT COUNT(*) AS count FROM agent_steps WHERE task_id = ? AND state = 'running'",
                    (task_id,),
                ).fetchone()["count"]
                if not running_claims:
                    db.execute(
                        "UPDATE agent_tasks SET state = 'paused', checkpoint_step_id = ?, updated_at = ? WHERE task_id = ?",
                        (checkpoint_barrier["step_id"], _now(), task_id),
                    )
                    self._record_task_state_change(
                        db, task_id, task["state"], "paused", actor_device_id=device_id,
                        outcome="checkpoint_reached",
                    )
                    self._record_audit_event(
                        db, task_id, "checkpoint_reached", step_id=checkpoint_barrier["step_id"],
                        actor_device_id=device_id,
                        metadata={"state": "paused", "outcome": "owner_confirmation_required"},
                    )
                db.commit()
                return None
            candidates = db.execute(
                """SELECT * FROM agent_steps
                   WHERE task_id = ? AND state NOT IN ('completed', 'failed', 'cancelled', 'skipped')
                   ORDER BY position""",
                (task_id,),
            ).fetchall()
            row = None
            stale_running_claim = False
            for candidate in candidates:
                candidate_stale = (
                    candidate["state"] == "running"
                    and _claim_timestamp_is_stale(candidate["claimed_at"])
                )
                if candidate["state"] not in {"pending", "ready"} and not candidate_stale:
                    continue
                if candidate["state"] == "pending" and candidate["retry_at"] and candidate["retry_at"] > _now():
                    continue
                if candidate["approval_required"] and candidate["state"] != "ready" and not (
                    candidate_stale and candidate["approved_at"]
                ):
                    continue
                dependencies = json.loads(candidate["dependencies_json"] or "[]")
                if dependencies:
                    placeholders = ",".join("?" for _ in dependencies)
                    predecessors = db.execute(
                        f"""SELECT step_id, state, receipt_json FROM agent_steps
                            WHERE task_id = ? AND step_id IN ({placeholders})""",
                        (task_id, *dependencies),
                    ).fetchall()
                    predecessor_by_id = {item["step_id"]: item for item in predecessors}
                    if len(predecessor_by_id) != len(dependencies):
                        continue
                    satisfied = True
                    for dependency in dependencies:
                        predecessor = predecessor_by_id[dependency]
                        try:
                            predecessor_receipt = json.loads(predecessor["receipt_json"] or "null")
                        except (TypeError, ValueError):
                            predecessor_receipt = None
                        if (predecessor["state"] != "completed"
                                or not isinstance(predecessor_receipt, dict)
                                or predecessor_receipt.get("execution_success") is not True):
                            satisfied = False
                            break
                    if not satisfied:
                        continue
                # Only a device with the exact registered platform/capability may claim it.
                if candidate["target_platform"] != device_platform or candidate["capability"] not in granted_capabilities:
                    continue
                row = candidate
                stale_running_claim = candidate_stale
                break
            if not row:
                db.commit()
                return None
            if stale_running_claim:
                self._record_audit_event(
                    db, task_id, "step_stale_claim_recovered",
                    step_id=row["step_id"], actor_device_id=device_id,
                    metadata={
                        "capability": row["capability"],
                        "state": "running",
                        "outcome": "bounded_idempotent_retry",
                    },
                )
            claim_cursor = db.execute(
                """UPDATE agent_steps SET state = 'running', claimed_by = ?, claimed_at = ?, attempt_count = attempt_count + 1
                   WHERE task_id = ? AND step_id = ?
                     AND (state IN ('pending', 'ready') OR (state = 'running' AND claimed_at = ?))""",
                (device_id, _now(), task_id, row["step_id"], row["claimed_at"]),
            )
            if claim_cursor.rowcount != 1:
                db.rollback()
                return None
            db.execute("UPDATE agent_tasks SET state = 'running', updated_at = ? WHERE task_id = ?", (_now(), task_id))
            self._record_task_state_change(
                db, task_id, task["state"], "running", actor_device_id=device_id,
                outcome="step_claimed",
            )
            self._record_audit_event(
                db, task_id, "step_claimed", step_id=row["step_id"],
                actor_device_id=device_id,
                metadata={"capability": row["capability"], "state": "running", "attempt": row["attempt_count"] + 1},
            )
            db.commit()
        claimed = self.get_step(task_id, row["step_id"])
        if claimed is not None:
            try:
                self._publish_live_action(self.get_task(task_id), step_id=claimed["step_id"], phase="STARTED")
            except AgentRuntimeError:
                pass
        return claimed

    def renew_step_claim(
        self, task_id: str, step_id: str, device_id: str, claim_attempt: int,
    ) -> dict[str, Any]:
        """Extend a live device claim without reviving an expired or replaced worker."""
        if not isinstance(device_id, str) or not device_id or len(device_id) > 100:
            raise AgentRuntimeError("A valid device ID is required.")
        if isinstance(claim_attempt, bool) or not isinstance(claim_attempt, int) or claim_attempt < 1:
            raise AgentRuntimeError("A valid execution claim attempt is required.")
        now = _now()
        self._expire_task_if_needed(task_id)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            task = db.execute(
                "SELECT state, expires_at FROM agent_tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
            if not task:
                raise AgentRuntimeError("Task not found.")
            if task["state"] != "running":
                raise AgentRuntimeError("Only running tasks can renew execution claims.")
            if task["expires_at"] and task["expires_at"] <= now:
                raise AgentRuntimeError("Task has expired; execution claims cannot be renewed.")
            # Recheck revocation inside this write transaction: a request that
            # authenticated just before revocation must not renew a claim afterward.
            _assert_device_active_in_transaction(db, device_id, "renew execution claims")
            step = db.execute(
                """SELECT state, claimed_by, claimed_at, attempt_count
                   FROM agent_steps WHERE task_id = ? AND step_id = ?""",
                (task_id, step_id),
            ).fetchone()
            if not step:
                raise AgentRuntimeError("Step not found.")
            if (step["state"] != "running" or step["claimed_by"] != device_id
                    or step["attempt_count"] != claim_attempt):
                raise AgentRuntimeError("Execution claim was replaced; renewal is rejected.")
            if _claim_timestamp_is_stale(step["claimed_at"]):
                raise AgentRuntimeError("Execution claim has expired; an expired lease cannot be revived.")
            cursor = db.execute(
                """UPDATE agent_steps SET claimed_at = ?
                   WHERE task_id = ? AND step_id = ? AND state = 'running'
                     AND claimed_by = ? AND attempt_count = ? AND claimed_at = ?""",
                (now, task_id, step_id, device_id, claim_attempt, step["claimed_at"]),
            )
            if cursor.rowcount != 1:
                db.rollback()
                raise AgentRuntimeError("Execution claim changed during renewal.")
            db.commit()
        return {
            "task_id": task_id, "step_id": step_id, "claimed_by": device_id,
            "claim_attempt": claim_attempt, "claimed_at": now,
            "lease_seconds": CLAIM_LEASE_SECONDS,
        }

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
        receipt_id: str | None = None,
        claim_attempt: int | None = None,
    ) -> dict[str, Any]:
        if isinstance(claim_attempt, bool) or not isinstance(claim_attempt, int) or claim_attempt < 1:
            raise AgentRuntimeError("A valid execution claim attempt is required.")
        if not isinstance(receipt or {}, dict) or len(json.dumps(receipt or {}, ensure_ascii=False)) > 10000:
            raise AgentRuntimeError("Execution receipt must be an object under 10 KB.")
        self._expire_task_if_needed(task_id)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            task_row = db.execute("SELECT state FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if not task_row:
                raise AgentRuntimeError("Task not found.")
            if task_row["state"] in {"cancelled", "failed", "completed", "skipped"}:
                raise AgentRuntimeError("Terminal tasks cannot accept execution results.")
            step = db.execute(
                "SELECT state, claimed_by, claimed_at, capability, attempt_count, max_attempts, verification_required FROM agent_steps WHERE task_id = ? AND step_id = ?",
                (task_id, step_id),
            ).fetchone()
            if not step:
                raise AgentRuntimeError("Step not found.")
            if step["state"] != "running" or step["claimed_by"] != device_id:
                raise AgentRuntimeError("Only the device holding the active execution claim can submit a result.")
            if step["attempt_count"] != claim_attempt:
                raise AgentRuntimeError("Execution claim was replaced; stale worker results are rejected.")
            _assert_device_active_in_transaction(db, device_id, "submit execution results")
            if _claim_timestamp_is_stale(step["claimed_at"]):
                raise AgentRuntimeError("Execution claim has expired; stale worker results are rejected.")
            # Executor success and outcome verification are separate facts. Native
            # Windows adapters can confirm that an input/action was accepted without
            # proving the app/system's final state; those successful steps must not
            # be marked failed merely because independent outcome verification is absent.
            receipt_data = dict(receipt or {})
            receipt_data["execution_success"] = bool(success)
            receipt_data["outcome_verified"] = bool(success and verified and not step["verification_required"])
            # A step can record successful input delivery without asserting the
            # resulting application state. Keep that distinction explicit in
            # receipt_data rather than turning delivery into a false failure.
            execution_completed = bool(success and receipt)
            completed = bool(execution_completed and not step["verification_required"])
            awaiting_verification = bool(execution_completed and step["verification_required"])
            if success and receipt and receipt_id:
                # Consume receipt IDs in this write transaction; concurrent replays
                # cannot both commit. Internal trusted runtime calls may omit an ID.
                db.execute(
                    """CREATE TABLE IF NOT EXISTS consumed_execution_receipts (
                        receipt_id TEXT PRIMARY KEY,
                        task_id TEXT NOT NULL,
                        step_id TEXT NOT NULL,
                        device_id TEXT NOT NULL,
                        consumed_at TEXT NOT NULL
                    )"""
                )
                try:
                    db.execute(
                        "INSERT INTO consumed_execution_receipts "
                        "(receipt_id, task_id, step_id, device_id, consumed_at) VALUES (?, ?, ?, ?, ?)",
                        (receipt_id, task_id, step_id, device_id, _now()),
                    )
                except sqlite3.IntegrityError as exc:
                    raise AgentRuntimeError("Execution receipt has already been consumed.") from exc
            error_code = str(receipt_data.get("error_code") or "").strip().lower()
            # The server, not the device-supplied retryable flag, decides retry eligibility.
            should_retry = bool(not success and step["capability"] in RETRYABLE_CAPABILITIES and error_code in RETRYABLE_ERROR_CODES and step["attempt_count"] < step["max_attempts"])
            retry_delay = RETRY_BACKOFF_SECONDS[min(max(step["attempt_count"] - 1, 0), len(RETRY_BACKOFF_SECONDS) - 1)] if should_retry else None
            retry_at = (datetime.now(timezone.utc) + timedelta(seconds=retry_delay)).isoformat() if should_retry else None
            state = "completed" if completed else ("awaiting_verification" if awaiting_verification else ("pending" if should_retry else "failed"))
            db.execute(
                """UPDATE agent_steps
                   SET state = ?, finished_at = ?, receipt_json = ?, error = ?, receipt_expires_at = ?, retry_at = ?, last_error_code = ?,
                       claimed_by = CASE WHEN ? = 'awaiting_verification' THEN claimed_by ELSE NULL END,
                       claimed_at = CASE WHEN ? = 'awaiting_verification' THEN claimed_at ELSE NULL END
                   WHERE task_id = ? AND step_id = ?""", 
                (
                    state,
                    None if should_retry else _now(),
                    json.dumps(receipt_data, ensure_ascii=False),
                    None if (completed or awaiting_verification) else (error or "Execution was not verified."),
                    (
                        (datetime.now(timezone.utc) + SENSITIVE_RECEIPT_TTL).isoformat()
                        if step["capability"] in SENSITIVE_RECEIPT_CAPABILITIES else None
                    ),
                    retry_at,
                    error_code or None,
                    state,
                    state,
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
                    "error_code": error_code or None,
                    "retry_at": retry_at,
                    "retry_delay_seconds": retry_delay,
                    "verified": bool(verified),
                },
            )
            if state == "failed":
                all_steps = db.execute(
                    "SELECT step_id, capability, dependencies_json, state FROM agent_steps WHERE task_id = ? ORDER BY position",
                    (task_id,),
                ).fetchall()
                failed_ids = {step_id}
                dependent_ids: set[str] = set()
                changed = True
                while changed:
                    changed = False
                    for candidate in all_steps:
                        if candidate["step_id"] in failed_ids or candidate["step_id"] in dependent_ids:
                            continue
                        dependencies = json.loads(candidate["dependencies_json"] or "[]")
                        if any(dependency in failed_ids or dependency in dependent_ids for dependency in dependencies):
                            if candidate["state"] in {"pending", "ready", "awaiting_approval"}:
                                dependent_ids.add(candidate["step_id"])
                                changed = True
                downstream = [item for item in all_steps if item["step_id"] in dependent_ids]
                if dependent_ids:
                    placeholders = ",".join("?" for _ in dependent_ids)
                    db.execute(
                        f"""UPDATE agent_steps SET state = 'skipped', finished_at = ?,
                            error = 'Skipped because a required dependency failed.'
                            WHERE task_id = ? AND step_id IN ({placeholders})
                            AND state IN ('pending', 'ready', 'awaiting_approval')""",
                        (_now(), task_id, *sorted(dependent_ids)),
                    )
                for skipped in downstream:
                    self._record_audit_event(
                        db, task_id, "step_skipped", step_id=skipped["step_id"],
                        actor_device_id=device_id,
                        metadata={
                            "capability": skipped["capability"],
                            "state": "skipped",
                            "outcome": "dependency_failure",
                        },
                    )
            remaining = db.execute(
                "SELECT COUNT(*) AS count FROM agent_steps WHERE task_id = ? AND state IN ('pending', 'ready', 'awaiting_approval', 'awaiting_verification', 'running')",
                (task_id,),
            ).fetchone()["count"]
            waiting_verification = db.execute("SELECT COUNT(*) AS count FROM agent_steps WHERE task_id = ? AND state = 'awaiting_verification'", (task_id,)).fetchone()["count"]
            waiting_approval = db.execute(
                "SELECT COUNT(*) AS count FROM agent_steps WHERE task_id = ? AND state = 'awaiting_approval'",
                (task_id,),
            ).fetchone()["count"]
            running = db.execute(
                "SELECT COUNT(*) AS count FROM agent_steps WHERE task_id = ? AND state = 'running'",
                (task_id,),
            ).fetchone()["count"]
            failed = db.execute(
                "SELECT COUNT(*) AS count FROM agent_steps WHERE task_id = ? AND state = 'failed'",
                (task_id,),
            ).fetchone()["count"]
            checkpoint = db.execute("SELECT step_id FROM agent_steps WHERE task_id = ? AND checkpoint_after = 1 AND checkpoint_released = 0 AND state = 'completed' ORDER BY position DESC LIMIT 1", (task_id,)).fetchone()
            has_unfinished = db.execute("SELECT 1 FROM agent_steps WHERE task_id = ? AND state IN ('pending','ready','awaiting_approval','awaiting_verification','running') LIMIT 1", (task_id,)).fetchone()
            pause_at_checkpoint = bool(checkpoint and has_unfinished and not running and not failed)
            task_state = (
                "paused" if pause_at_checkpoint else
                "running" if running else
                "awaiting_verification" if waiting_verification else
                "awaiting_approval" if waiting_approval else
                "ready" if remaining > 0 else
                "failed" if failed else
                "completed"
            )
            db.execute("UPDATE agent_tasks SET state = ?, checkpoint_step_id = ?, updated_at = ? WHERE task_id = ?", (task_state, checkpoint["step_id"] if pause_at_checkpoint else None, _now(), task_id))
            if task_state == "completed":
                receipt_rows = db.execute("SELECT step_id, receipt_json FROM agent_steps WHERE task_id = ? ORDER BY position", (task_id,)).fetchall()
                step_results = []
                for receipt_row in receipt_rows:
                    receipt_data = json.loads(receipt_row["receipt_json"] or "{}")
                    encoded_receipt = json.dumps(receipt_data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                    step_results.append({
                        "step_id": receipt_row["step_id"],
                        "execution_success": receipt_data.get("execution_success") is True,
                        "outcome_verified": receipt_data.get("outcome_verified") is True,
                        "receipt_sha256": hashlib.sha256(encoded_receipt.encode("utf-8")).hexdigest(),
                    })
                self._record_audit_event(db, task_id, "task_completed", actor_device_id=device_id, metadata={"state": "completed", "outcome": "all_steps_terminal_success", "step_results": step_results})
            if awaiting_verification:
                self._record_audit_event(db, task_id, "step_awaiting_verification", step_id=step_id, actor_device_id=device_id, metadata={"state": "awaiting_verification", "outcome": "independent_evidence_required"})
            if pause_at_checkpoint:
                self._record_audit_event(db, task_id, "checkpoint_reached", step_id=checkpoint["step_id"], actor_device_id=device_id, metadata={"state": "paused", "outcome": "owner_confirmation_required"})
            self._record_task_state_change(
                db, task_id, task_row["state"], task_state, actor_device_id=device_id,
                outcome="checkpoint_reached" if pause_at_checkpoint else "step_result_processed",
            )
            db.commit()
        recorded = self.get_task(task_id)
        self._publish_live_action(recorded, step_id=step_id)
        if self._pause_hold(task_id) and not any(step.get("state") == "running" for step in recorded.get("steps") or []):
            self._publish_live_action(recorded, step_id=step_id, phase="PAUSED")
        return recorded

    def record_step_verification(self, task_id: str, step_id: str, device_id: str, evidence: dict[str, Any]) -> dict[str, Any]:
        """Accept independent, bounded outcome evidence for a step awaiting verification."""
        if not isinstance(evidence, dict) or len(json.dumps(evidence, ensure_ascii=False)) > 10000:
            raise AgentRuntimeError("Verification evidence must be an object under 10 KB.")
        method = evidence.get("method")
        detail = evidence.get("evidence")
        observed_at = evidence.get("observed_at")
        if method not in {"screen.verify_text", "screen.verify_control", "screen.verify_change"}:
            raise AgentRuntimeError("Verification method is not allow-listed.")
        if not isinstance(detail, str) or not detail.strip() or len(detail) > 1000:
            raise AgentRuntimeError("Verification evidence must contain bounded observable details.")
        try:
            parsed = datetime.fromisoformat(str(observed_at).replace("Z", "+00:00"))
        except (TypeError, ValueError) as exc:
            raise AgentRuntimeError("Verification evidence must be fresh and observed_at must be ISO-8601 with a timezone.") from exc
        if parsed.tzinfo is None:
            raise AgentRuntimeError("Verification evidence must be fresh and observed_at must be ISO-8601 with a timezone.")
        age_seconds = (datetime.now(timezone.utc) - parsed.astimezone(timezone.utc)).total_seconds()
        if age_seconds < -60 or age_seconds > 300:
            raise AgentRuntimeError("Verification evidence must be fresh (within five minutes).")
        self._expire_task_if_needed(task_id)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            task = db.execute("SELECT state FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone()
            step = db.execute("SELECT state, claimed_by, claimed_at, receipt_json, verification_required, checkpoint_after FROM agent_steps WHERE task_id = ? AND step_id = ?", (task_id, step_id)).fetchone()
            if not task or not step:
                raise AgentRuntimeError("Task or step not found.")
            if task["state"] in {"failed", "cancelled", "completed", "skipped"}:
                raise AgentRuntimeError("Terminal tasks cannot accept verification evidence.")
            if step["state"] != "awaiting_verification" or not step["verification_required"]:
                raise AgentRuntimeError("This step is not awaiting independent outcome verification.")
            if step["claimed_by"] != device_id:
                raise AgentRuntimeError("Only the paired device holding the step claim can submit verification evidence.")
            _assert_device_active_in_transaction(db, device_id, "submit verification evidence")
            if _claim_timestamp_is_stale(step["claimed_at"]):
                raise AgentRuntimeError("Execution claim has expired; verification evidence is rejected.")
            receipt = json.loads(step["receipt_json"] or "{}")
            if not isinstance(receipt, dict) or receipt.get("execution_success") is not True:
                raise AgentRuntimeError("Outcome verification cannot be accepted without a successful execution receipt.")
            receipt["outcome_verified"] = True
            receipt["verification"] = {"verified": True, "method": method, "evidence": detail.strip(), "observed_at": parsed.astimezone(timezone.utc).isoformat()}
            db.execute(
                """UPDATE agent_steps SET state = 'completed', finished_at = ?, receipt_json = ?, error = NULL,
                   claimed_by = NULL, claimed_at = NULL WHERE task_id = ? AND step_id = ?""",
                (_now(), json.dumps(receipt, ensure_ascii=False), task_id, step_id),
            )
            remaining = db.execute("SELECT COUNT(*) AS count FROM agent_steps WHERE task_id = ? AND state IN ('pending','ready','awaiting_approval','awaiting_verification','running')", (task_id,)).fetchone()["count"]
            running = db.execute("SELECT COUNT(*) AS count FROM agent_steps WHERE task_id = ? AND state = 'running'", (task_id,)).fetchone()["count"]
            approvals = db.execute("SELECT COUNT(*) AS count FROM agent_steps WHERE task_id = ? AND state = 'awaiting_approval'", (task_id,)).fetchone()["count"]
            verifications = db.execute("SELECT COUNT(*) AS count FROM agent_steps WHERE task_id = ? AND state = 'awaiting_verification'", (task_id,)).fetchone()["count"]
            failed = db.execute("SELECT COUNT(*) AS count FROM agent_steps WHERE task_id = ? AND state = 'failed'", (task_id,)).fetchone()["count"]
            pause_checkpoint = bool(step["checkpoint_after"] and remaining and not running and not verifications and not approvals and not failed)
            new_state = "paused" if pause_checkpoint else "running" if running else "awaiting_verification" if verifications else "awaiting_approval" if approvals else "ready" if remaining else "failed" if failed else "completed"
            db.execute("UPDATE agent_tasks SET state = ?, checkpoint_step_id = ?, updated_at = ? WHERE task_id = ?", (new_state, step_id if pause_checkpoint else None, _now(), task_id))
            self._record_audit_event(db, task_id, "step_outcome_verified", step_id=step_id, actor_device_id=device_id, metadata={"state": "completed", "method": method, "outcome": "verified"})
            if pause_checkpoint:
                self._record_audit_event(db, task_id, "checkpoint_reached", step_id=step_id, actor_device_id=device_id, metadata={"state": "paused", "outcome": "owner_confirmation_required"})
            if new_state == "completed":
                receipt_rows = db.execute("SELECT step_id, receipt_json FROM agent_steps WHERE task_id = ? ORDER BY position", (task_id,)).fetchall()
                step_results = []
                for receipt_row in receipt_rows:
                    receipt_data = json.loads(receipt_row["receipt_json"] or "{}")
                    encoded_receipt = json.dumps(receipt_data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                    step_results.append({
                        "step_id": receipt_row["step_id"],
                        "execution_success": receipt_data.get("execution_success") is True,
                        "outcome_verified": receipt_data.get("outcome_verified") is True,
                        "receipt_sha256": hashlib.sha256(encoded_receipt.encode("utf-8")).hexdigest(),
                    })
                self._record_audit_event(db, task_id, "task_completed", actor_device_id=device_id, metadata={"state": "completed", "outcome": "all_steps_verified_or_not_required", "step_results": step_results})
            self._record_task_state_change(db, task_id, task["state"], new_state, actor_device_id=device_id, outcome="outcome_verified")
            db.commit()
        verified = self.get_task(task_id)
        self._publish_live_action(verified, step_id=step_id)
        return verified

    def resume_task(self, task_id: str, actor_device_id: str | None = None) -> dict[str, Any]:
        """Resume only a task paused at a completed, successful explicit checkpoint."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            task = db.execute("SELECT state, checkpoint_step_id FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if not task:
                raise AgentRuntimeError("Task not found.")
            if task["state"] != "paused" or not task["checkpoint_step_id"]:
                raise AgentRuntimeError("Task is not waiting at an approval checkpoint.")
            checkpoint = db.execute("SELECT state, receipt_json, verification_required FROM agent_steps WHERE task_id = ? AND step_id = ?", (task_id, task["checkpoint_step_id"])).fetchone()
            receipt = json.loads(checkpoint["receipt_json"] or "null") if checkpoint else None
            if (
                not checkpoint or checkpoint["state"] != "completed"
                or not isinstance(receipt, dict)
                or receipt.get("execution_success") is not True
                or (checkpoint["verification_required"] and receipt.get("outcome_verified") is not True)
            ):
                raise AgentRuntimeError("Checkpoint cannot be resumed without its required successful execution and outcome verification receipts.")
            db.execute("UPDATE agent_steps SET checkpoint_released = 1 WHERE task_id = ? AND step_id = ?", (task_id, task["checkpoint_step_id"]))
            db.execute("UPDATE agent_tasks SET state = 'ready', checkpoint_step_id = NULL, updated_at = ? WHERE task_id = ?", (_now(), task_id))
            self._record_audit_event(db, task_id, "checkpoint_resumed", step_id=task["checkpoint_step_id"], actor_device_id=actor_device_id, metadata={"state": "ready", "outcome": "owner_confirmed_continue"})
            self._record_task_state_change(db, task_id, "paused", "ready", actor_device_id=actor_device_id, outcome="checkpoint_resumed")
            db.commit()
        resumed = self.get_task(task_id)
        self._clear_pause_hold(task_id)
        self._publish_live_action(resumed, phase="APPROVED")
        return resumed

    def reschedule_task(self, task_id: str, scheduled_at: str, actor_device_id: str | None = None) -> dict[str, Any]:
        """Move an entirely unstarted task within a bounded 30-day scheduling window."""
        try:
            parsed = datetime.fromisoformat(str(scheduled_at).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError("timezone required")
            target = parsed.astimezone(timezone.utc)
        except (TypeError, ValueError) as exc:
            raise AgentRuntimeError("scheduled_at must be an ISO-8601 timestamp with a timezone.") from exc
        now = datetime.now(timezone.utc)
        if target < now + timedelta(minutes=1) or target > now + timedelta(days=30):
            raise AgentRuntimeError("Scheduled tasks must be at least one minute and no more than 30 days in the future.")
        normalized = target.isoformat()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            task = db.execute(
                "SELECT state, scheduled_at, expires_at, origin_device_id FROM agent_tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            if not task:
                raise AgentRuntimeError("Task not found.")
            if task["state"] not in {"scheduled", "planned", "awaiting_approval"}:
                raise AgentRuntimeError("Only an unstarted task can be rescheduled.")
            started = db.execute(
                "SELECT 1 FROM agent_steps WHERE task_id = ? AND state NOT IN ('pending','awaiting_approval') LIMIT 1",
                (task_id,),
            ).fetchone()
            if started:
                raise AgentRuntimeError("A task with started or settled steps cannot be rescheduled.")
            previous = task["scheduled_at"]
            if task["expires_at"]:
                try:
                    expiry = datetime.fromisoformat(str(task["expires_at"]).replace("Z", "+00:00"))
                    if expiry.tzinfo is None:
                        expiry = expiry.replace(tzinfo=timezone.utc)
                except ValueError as exc:
                    raise AgentRuntimeError("Task expiry is invalid; create a new task.") from exc
                if expiry.astimezone(timezone.utc) <= target:
                    raise AgentRuntimeError("The new scheduled time must be before the task expiry; create a new task with a suitable expiry window.")
            db.execute(
                "UPDATE agent_tasks SET scheduled_at = ?, state = 'scheduled', updated_at = ? WHERE task_id = ?",
                (normalized, _now(), task_id),
            )
            self._record_audit_event(
                db, task_id, "task_schedule_updated", actor_device_id=actor_device_id,
                metadata={"state": "scheduled", "scheduled_at": normalized, "previous_scheduled_at": previous},
            )
            if task["state"] != "scheduled":
                self._record_task_state_change(
                    db, task_id, task["state"], "scheduled",
                    actor_device_id=actor_device_id, outcome="task_rescheduled",
                )
            db.commit()
        rescheduled = self.get_task(task_id)
        self._publish_live_action(rescheduled, phase="WAITING")
        return rescheduled

    def list_scheduled_tasks(self, user_id: str, limit: int = 50) -> list[dict[str, Any]]:
        """List only this account's future scheduled tasks."""
        if not user_id:
            raise AgentRuntimeError("An authenticated account is required.")
        safe_limit = max(1, min(int(limit), 100))
        now = _now()
        with self._connect() as db:
            rows = db.execute(
                """SELECT task_id FROM agent_tasks
                   WHERE owner_user_id = ? AND state = 'scheduled' AND scheduled_at > ?
                   ORDER BY scheduled_at ASC LIMIT ?""",
                (user_id, now, safe_limit),
            ).fetchall()
        return [self.get_task(row["task_id"]) for row in rows]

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
                "UPDATE agent_tasks SET state = 'cancelled', updated_at = ?, error = 'Cancelled by the task owner.' WHERE task_id = ? AND state NOT IN ('completed', 'failed', 'cancelled', 'skipped')",
                (_now(), task_id),
            )
            if cursor.rowcount > 0:
                self._record_task_state_change(
                    db, task_id, task_row["state"], "cancelled",
                    actor_device_id=task_row["origin_device_id"], outcome="owner_cancelled",
                )
                now = _now()
                db.execute(
                    """UPDATE agent_steps SET state = 'skipped', finished_at = ?,
                       error = 'Skipped because the task was cancelled.'
                       WHERE task_id = ? AND state IN ('pending', 'ready', 'awaiting_approval')""",
                    (now, task_id),
                )
                # An executed action awaiting independent verification is not
                # "skipped": its external outcome may already have happened.
                # Terminalize it as failed/unknown and record why verification ended.
                unverified = db.execute(
                    "SELECT step_id FROM agent_steps WHERE task_id = ? AND state = 'awaiting_verification'",
                    (task_id,),
                ).fetchall()
                db.execute(
                    """UPDATE agent_steps SET state = 'failed', finished_at = ?,
                       error = 'Task cancelled before outcome verification; the external result may be unknown.'
                       WHERE task_id = ? AND state = 'awaiting_verification'""",
                    (now, task_id),
                )
                for step in unverified:
                    self._record_audit_event(
                        db, task_id, "step_verification_abandoned",
                        step_id=step["step_id"],
                        actor_device_id=task_row["origin_device_id"],
                        metadata={"state": "failed", "outcome": "cancelled_unverified"},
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
        cancelled = self.get_task(task_id)
        self._publish_live_action(cancelled, phase="CANCELLED")
        self._clear_pause_hold(task_id)
        return cancelled

    @staticmethod
    def _ensure_pause_hold_table(db: sqlite3.Connection) -> None:
        db.execute(
            """CREATE TABLE IF NOT EXISTS agent_task_pause_holds (
                task_id TEXT PRIMARY KEY,
                requested_at TEXT NOT NULL,
                running_step_id TEXT
            )"""
        )

    def _pause_hold(self, task_id: str) -> bool:
        with self._connect() as db:
            self._ensure_pause_hold_table(db)
            return db.execute(
                "SELECT 1 FROM agent_task_pause_holds WHERE task_id = ?",
                (task_id,),
            ).fetchone() is not None

    def _clear_pause_hold(self, task_id: str) -> None:
        with self._connect() as db:
            self._ensure_pause_hold_table(db)
            db.execute("DELETE FROM agent_task_pause_holds WHERE task_id = ?", (task_id,))

    def request_pause(self, task_id: str) -> dict[str, Any]:
        """Stop scheduling new steps without claiming a running action was interrupted."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._ensure_pause_hold_table(db)
            task = db.execute(
                "SELECT state, checkpoint_step_id FROM agent_tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            if not task:
                raise AgentRuntimeError("Task not found.")
            if task["state"] in {"completed", "failed", "cancelled", "skipped"}:
                raise AgentRuntimeError("Terminal tasks cannot be paused.")
            running = db.execute(
                "SELECT step_id FROM agent_steps WHERE task_id = ? AND state = 'running' ORDER BY position LIMIT 1",
                (task_id,),
            ).fetchone()
            running_step_id = running["step_id"] if running else None
            db.execute(
                """INSERT INTO agent_task_pause_holds (task_id, requested_at, running_step_id)
                   VALUES (?, ?, ?)
                   ON CONFLICT(task_id) DO UPDATE SET
                     requested_at = excluded.requested_at,
                     running_step_id = excluded.running_step_id""",
                (task_id, _now(), running_step_id),
            )
            db.commit()
            checkpoint_available = task["state"] == "paused" and bool(task["checkpoint_step_id"])
        view = self.get_task(task_id)
        phase = "PAUSE_REQUESTED" if running_step_id else "PAUSED"
        self._publish_live_action(view, step_id=running_step_id, phase=phase)
        if running_step_id:
            message = "Pause requested. The current step will finish. New steps will not start. The action already running is not interrupted or undone."
        elif checkpoint_available:
            message = "This task is already paused at a checkpoint. New steps will not start until that checkpoint is resumed."
        else:
            message = "Paused. Steps that have not started will not run. No checkpoint was saved, and nothing already finished was undone."
        return {
            "success": True,
            "task_id": task_id,
            "pause_state": phase,
            "running_step_id": running_step_id,
            "checkpoint_available": checkpoint_available,
            "interrupts_running_action": False,
            "message": message,
        }

    def resume_paused_task(self, task_id: str, actor_device_id: str | None = None) -> dict[str, Any]:
        task = self.get_task(task_id)
        if task.get("state") == "paused" and task.get("checkpoint_step_id"):
            self._publish_live_action(task, phase="RESUME_REQUESTED")
            return self.resume_task(task_id, actor_device_id)
        raise AgentRuntimeError(
            "No checkpoint is saved. Pause only stopped steps that had not started. "
            "It does not undo a step that already ran, and there is no execution context to restore."
        )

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
            if task["state"] in {"completed", "failed", "cancelled", "skipped"} or not task["expires_at"] or task["expires_at"] > now:
                db.commit()
                return False
            db.execute(
                """UPDATE agent_tasks SET state = 'failed', error = 'Task expired',
                   updated_at = ? WHERE task_id = ? AND state NOT IN ('completed','failed','cancelled','skipped')""",
                (now, task_id),
            )
            db.execute(
                """UPDATE agent_steps SET state = 'skipped', finished_at = ?,
                   error = 'Task expired before this step could start.'
                   WHERE task_id = ? AND state IN ('pending','ready','awaiting_approval')""",
                (now, task_id),
            )
            # An action already dispatched but awaiting independent verification
            # must be represented as an unknown/failed outcome, never left active.
            unverified = db.execute(
                "SELECT step_id FROM agent_steps WHERE task_id = ? AND state = 'awaiting_verification'",
                (task_id,),
            ).fetchall()
            db.execute(
                """UPDATE agent_steps SET state = 'failed', finished_at = ?,
                   error = 'Task expired before outcome verification; the external result may be unknown.'
                   WHERE task_id = ? AND state = 'awaiting_verification'""",
                (now, task_id),
            )
            for step in unverified:
                self._record_audit_event(
                    db, task_id, "step_verification_abandoned",
                    step_id=step["step_id"],
                    metadata={"state": "failed", "outcome": "expired_unverified"},
                )
            db.execute(
                """UPDATE agent_steps SET state = 'failed', finished_at = ?,
                   error = 'Task expired while execution was in progress; the late result will be discarded.',
                   claimed_by = NULL, claimed_at = NULL
                   WHERE task_id = ? AND state = 'running'""",
                (now, task_id),
            )
            self._record_task_state_change(
                db, task_id, task["state"], "failed", outcome="task_expired"
            )
            self._record_audit_event(
                db, task_id, "task_expired",
                metadata={"state": "failed", "outcome": "expired"},
            )
            db.commit()
            return True

    def verify_audit_chain(self, task_id: str) -> dict[str, Any]:
        """Verify the append-only hash chain for one task's complete event history."""
        with self._connect() as db:
            if not db.execute("SELECT 1 FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone():
                raise AgentRuntimeError("Task not found.")
            rows = db.execute(
                """SELECT event_id, task_id, step_id, event_type, actor_device_id,
                          occurred_at, metadata_json, prev_hash, event_hash
                   FROM agent_audit_events WHERE task_id = ? ORDER BY event_id""",
                (task_id,),
            ).fetchall()
        previous = ""
        for row in rows:
            expected = self._audit_event_digest(
                row["event_id"], row["task_id"], row["step_id"], row["event_type"],
                row["actor_device_id"], row["occurred_at"], row["metadata_json"], previous,
            )
            if row["prev_hash"] != previous or row["event_hash"] != expected:
                return {"valid": False, "event_count": len(rows), "invalid_event_id": row["event_id"]}
            previous = row["event_hash"]
        return {"valid": True, "event_count": len(rows), "invalid_event_id": None}

    def list_audit_events(
        self, task_id: str, limit: int = 50, before_event_id: int | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Return a bounded chronological page from the durable audit ledger."""
        limit = max(1, min(int(limit), 100))
        with self._connect() as db:
            task = db.execute("SELECT owner_user_id FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if not task or (user_id is not None and task["owner_user_id"] != user_id):
                raise AgentRuntimeError("Task not found.")
            total = db.execute(
                "SELECT COUNT(*) AS count FROM agent_audit_events WHERE task_id = ?", (task_id,)
            ).fetchone()["count"]
            if before_event_id is None:
                rows = db.execute(
                    "SELECT * FROM agent_audit_events WHERE task_id = ? ORDER BY event_id DESC LIMIT ?",
                    (task_id, limit + 1),
                ).fetchall()
            else:
                if not isinstance(before_event_id, int) or before_event_id < 1:
                    raise AgentRuntimeError("before_event_id must be a positive event ID.")
                rows = db.execute(
                    """SELECT * FROM agent_audit_events WHERE task_id = ? AND event_id < ?
                       ORDER BY event_id DESC LIMIT ?""",
                    (task_id, before_event_id, limit + 1),
                ).fetchall()
        has_more = len(rows) > limit
        page = list(reversed(rows[:limit]))
        events = [{
            "event_id": row["event_id"], "event_type": row["event_type"],
            "step_id": row["step_id"], "actor_device_id": row["actor_device_id"],
            "occurred_at": row["occurred_at"], "metadata": json.loads(row["metadata_json"]),
            "prev_hash": row["prev_hash"], "event_hash": row["event_hash"],
        } for row in page]
        return {
            "events": events, "total": total, "has_more": has_more,
            "next_before_event_id": events[0]["event_id"] if has_more and events else None,
        }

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
            audit_event_count = db.execute(
                "SELECT COUNT(*) AS count FROM agent_audit_events WHERE task_id = ?", (task_id,)
            ).fetchone()["count"]
            audit_rows = db.execute(
                """SELECT event_id, event_type, step_id, actor_device_id, occurred_at,
                          metadata_json, prev_hash, event_hash
                   FROM agent_audit_events WHERE task_id = ?
                   ORDER BY event_id DESC LIMIT 100""",
                (task_id,),
            ).fetchall()
            completion_event = db.execute(
                "SELECT occurred_at, event_hash, metadata_json FROM agent_audit_events WHERE task_id = ? AND event_type = 'task_completed' ORDER BY event_id DESC LIMIT 1",
                (task_id,),
            ).fetchone()
        audit_rows = list(reversed(audit_rows))
        step_items = [self._step_dict(row) for row in steps]
        completion_receipt = None
        if task["state"] == "completed" and completion_event:
            completion_metadata = json.loads(completion_event["metadata_json"] or "{}")
            step_results = completion_metadata.get("step_results", [])
            receipt_payload = {
                "task_id": task["task_id"],
                "goal": task["goal"],
                "completed_at": completion_event["occurred_at"],
                "completion_event_hash": completion_event["event_hash"],
                "step_results": step_results,
            }
            canonical = json.dumps(receipt_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            completion_receipt = {**receipt_payload, "receipt_hash": hashlib.sha256(canonical.encode("utf-8")).hexdigest()}
        step_by_id = {item["step_id"]: item for item in step_items}
        for item in step_items:
            blocked_by = [
                dependency for dependency in item["depends_on"]
                if dependency not in step_by_id
                or step_by_id[dependency]["state"] != "completed"
                or not isinstance(step_by_id[dependency].get("receipt"), dict)
                or step_by_id[dependency]["receipt"].get("execution_success") is not True
            ]
            item["blocked_by"] = blocked_by
            item["dependencies_satisfied"] = not blocked_by
        terminal = {"completed", "failed", "cancelled", "skipped"}
        completed_count = sum(1 for item in step_items if item["state"] == "completed")
        remaining = [item for item in step_items if item["state"] not in terminal]
        active = next((item for item in remaining if item["state"] == "running"), None)
        runnable = [
            item for item in remaining
            if item["dependencies_satisfied"]
            and item["state"] in {"pending", "ready"}
        ]
        terminal_task = task["state"] in {"completed", "failed", "cancelled", "skipped"}
        next_item = None if terminal_task else (active or (runnable[0] if runnable else (remaining[0] if remaining else None)))
        task_error = task["error"] or next((
            item["error"] for item in step_items
            if item["state"] == "failed" and item.get("error")
        ), None)
        total = len(step_items)
        completed_items = [item for item in step_items if item["state"] == "completed"]
        failed_items = [item for item in step_items if item["state"] == "failed"]
        skipped_items = [item for item in step_items if item["state"] == "skipped"]
        approval_items = [item for item in step_items if item["state"] == "awaiting_approval"]
        verification_items = [item for item in step_items if item["state"] == "awaiting_verification"]
        running_items = [item for item in step_items if item["state"] == "running"]
        pending_items = [item for item in step_items if item["state"] == "pending"]
        unverified_items = [
            item for item in step_items if item["state"] == "awaiting_verification"
        ] + [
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
        elif task["state"] == "skipped":
            outcome = "skipped"
        elif verification_items:
            outcome = "awaiting_verification"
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
            "checkpoint_step_id": task["checkpoint_step_id"],
            "completion_receipt": completion_receipt,
            "mission_resume": build_mission_resume_context({
                "task_id": task["task_id"], "goal": task["goal"],
                "state": task["state"], "steps": step_items,
            }),
            "error": task_error,
            "progress": {
                "completed": completed_count,
                "total": total,
                "percent": int(completed_count * 100 / total) if total else 0,
                "settled": total - len(remaining),
                "remaining": len(remaining),
                "state_counts": {
                    "pending": len(pending_items), "awaiting_approval": len(approval_items),
                    "awaiting_verification": len(verification_items),
                    "running": len(running_items), "completed": len(completed_items),
                    "failed": len(failed_items), "skipped": len(skipped_items),
                },
            },
            "current_step": active,
            "next_step": next_item,
            "waiting_for_approval": any(item["state"] == "awaiting_approval" for item in step_items),
            "waiting_for_verification": bool(verification_items),
            "waiting_for_checkpoint": task["state"] == "paused",
            "audit_events": [
                {
                    "event_id": row["event_id"],
                    "event_type": row["event_type"],
                    "step_id": row["step_id"],
                    "actor_device_id": row["actor_device_id"],
                    "occurred_at": row["occurred_at"],
                    "metadata": json.loads(row["metadata_json"]),
                    "prev_hash": row["prev_hash"],
                    "event_hash": row["event_hash"],
                }
                for row in audit_rows
            ],
            "audit_event_count": audit_event_count,
            "audit_events_has_more": audit_event_count > len(audit_rows),
            "audit_events_next_before_id": audit_rows[0]["event_id"] if audit_event_count > len(audit_rows) and audit_rows else None,
            "summary": {
                "outcome": outcome,
                "total": total,
                "completed": len(completed_items),
                "failed": len(failed_items),
                "skipped": len(skipped_items),
                "unverified": len(unverified_items),
                "awaiting_approval": len(approval_items),
                **({"awaiting_verification": len(verification_items)} if outcome == "failed" and not completed_items else {}),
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
            "retry_at": row["retry_at"],
            "last_error_code": row["last_error_code"],
            "finished_at": row["finished_at"],
            "receipt": json.loads(row["receipt_json"]) if row["receipt_json"] else None,
            "error": row["error"],
            "depends_on": json.loads(row["dependencies_json"] or "[]"),
            "expected_outcome": row["expected_outcome"],
            "checkpoint_after": bool(row["checkpoint_after"]),
            "checkpoint_released": bool(row["checkpoint_released"]),
            "verification_required": bool(row["verification_required"]),
        }

