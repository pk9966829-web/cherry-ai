"""Durable, account-isolated SQLite store for CHERRY AI Part 3 missions.

Persists:
- Missions (goals, state, budgets, deadline, optimistic version, deliverable)
- Work packages (DAG dependencies, leases, attempts, dedup keys, results)
- Checkpoints (crash/restart recovery snapshots)
- Shared artifacts (versioned, SHA-256 hashed, role ACL controlled)
- Human approval checkpoints (SHA-256 digest-bound, expiry-checked)
- Independent verification reports
- Append-only hash-chained audit ledger
- Conflict-safe resource locks for parallel repository/file edits
"""
from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

from .quotas import MissionQuotaPolicy, enforce_mission_quota, read_account_usage

from .contracts import (
    ApprovalRequestRecord,
    ApprovalStatus,
    ArtifactRecord,
    CheckpointRecord,
    MissionState,
    OrchestrationError,
    PermissionDeniedError,
    TERMINAL_MISSION_STATES,
    TERMINAL_TASK_STATES,
    TaskPackage,
    TaskState,
    VerificationReport,
    approval_digest,
    parse_utc_iso,
    require_bounded_text,
    require_id,
    safe_json_dumps,
    sha256_text,
    utc_now_iso,
)

DEFAULT_LEASE_SECONDS = 120
DEFAULT_APPROVAL_TTL = timedelta(hours=24)


class MissionStore:
    """Thread-safe, account-scoped SQLite persistence layer for Part 3."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._local = threading.local()
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(str(self.db_path), timeout=15.0, isolation_level=None, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout=10000")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA synchronous=NORMAL")
            self._local.conn = conn
        yield conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS p3_missions (
                    mission_id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL,
                    goal TEXT NOT NULL,
                    workflow_name TEXT,
                    state TEXT NOT NULL,
                    priority INTEGER NOT NULL DEFAULT 5,
                    max_concurrency INTEGER NOT NULL DEFAULT 7,
                    token_budget INTEGER NOT NULL DEFAULT 200000,
                    cost_budget_usd REAL NOT NULL DEFAULT 5.0,
                    tokens_used INTEGER NOT NULL DEFAULT 0,
                    cost_usd REAL NOT NULL DEFAULT 0.0,
                    deadline_at TEXT,
                    consolidated_json TEXT,
                    metrics_json TEXT NOT NULL DEFAULT '{}',
                    version INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_p3_missions_account ON p3_missions(account_id, updated_at);

                CREATE TABLE IF NOT EXISTS p3_work_packages (
                    mission_id TEXT NOT NULL,
                    package_id TEXT NOT NULL,
                    account_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    specialist_role TEXT NOT NULL,
                    depends_on_json TEXT NOT NULL,
                    priority INTEGER NOT NULL,
                    complexity INTEGER NOT NULL,
                    required_tools_json TEXT NOT NULL,
                    resource_locks_json TEXT NOT NULL,
                    expected_deliverables_json TEXT NOT NULL,
                    input_context_json TEXT NOT NULL,
                    idempotent INTEGER NOT NULL,
                    requires_approval INTEGER NOT NULL,
                    approval_action_summary TEXT NOT NULL DEFAULT '',
                    verification_policy TEXT,
                    state TEXT NOT NULL,
                    assigned_worker TEXT,
                    lease_token TEXT,
                    lease_expires_at TEXT,
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 2,
                    timeout_seconds REAL NOT NULL DEFAULT 60.0,
                    estimated_tokens INTEGER NOT NULL DEFAULT 2000,
                    estimated_cost_usd REAL NOT NULL DEFAULT 0.02,
                    dedup_key TEXT,
                    result_json TEXT,
                    verification_status TEXT,
                    error_code TEXT,
                    error_message TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (mission_id, package_id),
                    FOREIGN KEY (mission_id) REFERENCES p3_missions(mission_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_p3_pkg_state ON p3_work_packages(mission_id, state);

                CREATE TABLE IF NOT EXISTS p3_checkpoints (
                    checkpoint_id TEXT PRIMARY KEY,
                    mission_id TEXT NOT NULL,
                    package_id TEXT,
                    label TEXT NOT NULL,
                    state_snapshot_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (mission_id) REFERENCES p3_missions(mission_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS p3_artifacts (
                    artifact_id TEXT PRIMARY KEY,
                    mission_id TEXT NOT NULL,
                    package_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    content_type TEXT NOT NULL,
                    content_sha256 TEXT NOT NULL,
                    content_json TEXT NOT NULL,
                    allowed_roles_json TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (mission_id) REFERENCES p3_missions(mission_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_p3_artifacts_mission ON p3_artifacts(mission_id, name, version);

                CREATE TABLE IF NOT EXISTS p3_approvals (
                    approval_id TEXT PRIMARY KEY,
                    mission_id TEXT NOT NULL,
                    package_id TEXT NOT NULL,
                    action_summary TEXT NOT NULL,
                    confirmation_digest TEXT NOT NULL,
                    status TEXT NOT NULL,
                    requested_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    decided_at TEXT,
                    decided_by TEXT,
                    FOREIGN KEY (mission_id) REFERENCES p3_missions(mission_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS p3_verifications (
                    verification_id TEXT PRIMARY KEY,
                    mission_id TEXT NOT NULL,
                    package_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    quality_score REAL NOT NULL,
                    report_json TEXT NOT NULL,
                    verified_at TEXT NOT NULL,
                    FOREIGN KEY (mission_id) REFERENCES p3_missions(mission_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS p3_audit_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT UNIQUE NOT NULL,
                    mission_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    package_id TEXT,
                    actor TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    prev_hash TEXT NOT NULL,
                    event_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (mission_id) REFERENCES p3_missions(mission_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_p3_audit_mission ON p3_audit_events(mission_id, seq);

                CREATE TABLE IF NOT EXISTS p3_outbox_events (
                    event_id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL,
                    mission_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    published_at TEXT,
                    queue_job_id TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    next_attempt_at TEXT,
                    last_error TEXT,
                    FOREIGN KEY (mission_id) REFERENCES p3_missions(mission_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_p3_outbox_pending ON p3_outbox_events(published_at, created_at);

                CREATE TABLE IF NOT EXISTS p3_resource_locks (
                    mission_id TEXT NOT NULL,
                    resource_key TEXT NOT NULL,
                    package_id TEXT NOT NULL,
                    worker_id TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    PRIMARY KEY (mission_id, resource_key)
                );
                """
            )

    def _lock_mission(self, conn: Any, mission_id: str) -> None:
        """Backend hook for cross-process mission serialization."""
        return None

    def _lock_outbox_event(self, conn: Any, event_id: str) -> None:
        """Backend hook for cross-process outbox publication serialization."""
        return None

    def _enforce_quota(
        self, conn: Any, *, account_id: str, now: str, token_budget: int,
        cost_budget_usd: float, policy: MissionQuotaPolicy,
    ) -> None:
        enforce_mission_quota(
            conn, account_id=account_id, now=now, token_budget=token_budget,
            cost_budget_usd=cost_budget_usd, policy=policy,
            terminal_states=tuple(sorted(TERMINAL_MISSION_STATES)),
        )

    def _append_audit_locked(
        self,
        conn: sqlite3.Connection,
        *,
        mission_id: str,
        event_type: str,
        actor: str,
        package_id: str | None = None,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._lock_mission(conn, mission_id)
        row = conn.execute(
            "SELECT event_hash FROM p3_audit_events WHERE mission_id = ? ORDER BY seq DESC LIMIT 1",
            (mission_id,),
        ).fetchone()
        prev_hash = str(row["event_hash"]) if row else "0" * 64
        event_id = f"evt_{uuid.uuid4().hex[:16]}"
        created_at = utc_now_iso()
        payload_json = safe_json_dumps(dict(payload or {}))
        chain_input = f"{prev_hash}|{event_id}|{mission_id}|{event_type}|{package_id or ''}|{actor}|{payload_json}|{created_at}"
        event_hash = sha256_text(chain_input)
        conn.execute(
            """
            INSERT INTO p3_audit_events (event_id, mission_id, event_type, package_id, actor, payload_json, prev_hash, event_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (event_id, mission_id, event_type, package_id, actor, payload_json, prev_hash, event_hash, created_at),
        )
        return {
            "event_id": event_id,
            "event_type": event_type,
            "package_id": package_id,
            "actor": actor,
            "prev_hash": prev_hash,
            "event_hash": event_hash,
            "created_at": created_at,
        }

    def verify_audit_chain(self, mission_id: str, *, account_id: str) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            self._require_mission_row(conn, mission_id, account_id)
            rows = conn.execute(
                "SELECT * FROM p3_audit_events WHERE mission_id = ? ORDER BY seq ASC",
                (mission_id,),
            ).fetchall()
        expected_prev = "0" * 64
        for row in rows:
            if row["prev_hash"] != expected_prev:
                return {"valid": False, "event_count": len(rows), "broken_event_id": row["event_id"]}
            chain_input = (
                f"{row['prev_hash']}|{row['event_id']}|{row['mission_id']}|{row['event_type']}|"
                f"{row['package_id'] or ''}|{row['actor']}|{row['payload_json']}|{row['created_at']}"
            )
            computed = sha256_text(chain_input)
            if not hmac.compare_digest(computed, row["event_hash"]):
                return {"valid": False, "event_count": len(rows), "broken_event_id": row["event_id"]}
            expected_prev = computed
        return {"valid": True, "event_count": len(rows), "broken_event_id": None}

    def _require_mission_row(self, conn: sqlite3.Connection, mission_id: str, account_id: str) -> sqlite3.Row:
        self._lock_mission(conn, mission_id)
        row = conn.execute(
            "SELECT * FROM p3_missions WHERE mission_id = ? AND account_id = ?",
            (mission_id, account_id),
        ).fetchone()
        if row is None:
            raise OrchestrationError("Mission not found.")
        return row

    def create_mission(
        self,
        *,
        account_id: str,
        goal: str,
        packages: Sequence[TaskPackage],
        workflow_name: str | None = None,
        priority: int = 5,
        max_concurrency: int = 7,
        token_budget: int = 200_000,
        cost_budget_usd: float = 5.0,
        deadline_at: str | None = None,
        mission_id: str | None = None,
        quota_policy: MissionQuotaPolicy | None = None,
    ) -> dict[str, Any]:
        require_id(account_id, "account_id")
        require_bounded_text(goal, "goal", maximum=4000)
        if deadline_at is not None:
            parse_utc_iso(deadline_at, "deadline_at")
        mid = require_id(mission_id, "mission_id") if mission_id else f"msn_{uuid.uuid4().hex[:16]}"
        now = utc_now_iso()

        # Deduplicate packages by dedup_key within this mission.
        seen_dedup: set[str] = set()
        unique_packages: list[TaskPackage] = []
        skipped_duplicates: list[str] = []
        for pkg in packages:
            if pkg.dedup_key:
                if pkg.dedup_key in seen_dedup:
                    skipped_duplicates.append(pkg.package_id)
                    continue
                seen_dedup.add(pkg.dedup_key)
            unique_packages.append(pkg)

        if not unique_packages:
            raise OrchestrationError("Mission has no unique work packages after deduplication.")

        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if quota_policy is not None:
                    self._enforce_quota(
                        conn, account_id=account_id, now=now, token_budget=token_budget,
                        cost_budget_usd=cost_budget_usd, policy=quota_policy,
                    )
                conn.execute(
                    """
                    INSERT INTO p3_missions (
                        mission_id, account_id, goal, workflow_name, state, priority,
                        max_concurrency, token_budget, cost_budget_usd, deadline_at,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        mid, account_id, goal, workflow_name, MissionState.PLANNED.value,
                        priority, max_concurrency, token_budget, cost_budget_usd,
                        deadline_at, now, now,
                    ),
                )
                for pkg in unique_packages:
                    initial_state = TaskState.READY.value if not pkg.depends_on else TaskState.PENDING.value
                    conn.execute(
                        """
                        INSERT INTO p3_work_packages (
                            mission_id, package_id, account_id, title, description,
                            specialist_role, depends_on_json, priority, complexity,
                            required_tools_json, resource_locks_json, expected_deliverables_json,
                            input_context_json, idempotent, requires_approval,
                            approval_action_summary, verification_policy, state,
                            max_attempts, timeout_seconds, estimated_tokens,
                            estimated_cost_usd, dedup_key, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            mid, pkg.package_id, account_id, pkg.title, pkg.description,
                            pkg.specialist_role, safe_json_dumps(list(pkg.depends_on)),
                            pkg.priority, pkg.complexity, safe_json_dumps(list(pkg.required_tools)),
                            safe_json_dumps(list(pkg.resource_locks)),
                            safe_json_dumps(list(pkg.expected_deliverables)),
                            safe_json_dumps(pkg.input_context), int(pkg.idempotent),
                            int(pkg.requires_approval), pkg.approval_action_summary,
                            pkg.verification_policy, initial_state, pkg.max_attempts,
                            pkg.timeout_seconds, pkg.estimated_tokens, pkg.estimated_cost_usd,
                            pkg.dedup_key, now, now,
                        ),
                    )
                    if pkg.requires_approval:
                        summary = pkg.approval_action_summary or f"Approve {pkg.title}"
                        digest = approval_digest(mid, pkg.package_id, summary, pkg.input_context)
                        expires = (datetime.now(timezone.utc) + DEFAULT_APPROVAL_TTL).isoformat()
                        conn.execute(
                            """
                            INSERT INTO p3_approvals (
                                approval_id, mission_id, package_id, action_summary,
                                confirmation_digest, status, requested_at, expires_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (f"apr_{uuid.uuid4().hex[:14]}", mid, pkg.package_id, summary, digest, ApprovalStatus.PENDING.value, now, expires),
                        )

                self._append_audit_locked(
                    conn,
                    mission_id=mid,
                    event_type="mission_created",
                    actor=account_id,
                    payload={
                        "package_count": len(unique_packages),
                        "workflow_name": workflow_name,
                        "skipped_duplicates": skipped_duplicates,
                    },
                )
                outbox_event_id = f"obx_{uuid.uuid4().hex}"
                outbox_payload = {
                    "event_id": outbox_event_id,
                    "account_id": account_id,
                    "mission_id": mid,
                    "event_type": "mission.created",
                    "execution_requested": False,
                }
                conn.execute(
                    """
                    INSERT INTO p3_outbox_events
                      (event_id, account_id, mission_id, event_type, payload_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (outbox_event_id, account_id, mid, "mission.created", safe_json_dumps(outbox_payload), now),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

        self.save_checkpoint(mid, account_id=account_id, label="mission_created")
        return self.get_mission(mid, account_id=account_id)

    def list_pending_outbox_events(self, *, limit: int = 100) -> list[dict[str, Any]]:
        """Return bounded unpublished events for the trusted outbox dispatcher."""
        safe_limit = max(1, min(500, int(limit)))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT event_id, account_id, mission_id, event_type, payload_json,
                       created_at, attempts
                FROM p3_outbox_events
                WHERE published_at IS NULL
                  AND (next_attempt_at IS NULL OR next_attempt_at <= ?)
                ORDER BY created_at ASC, event_id ASC
                LIMIT ?
                """,
                (utc_now_iso(), safe_limit),
            ).fetchall()
        return [
            {
                "event_id": row["event_id"],
                "account_id": row["account_id"],
                "mission_id": row["mission_id"],
                "event_type": row["event_type"],
                "payload": json.loads(row["payload_json"]),
                "created_at": row["created_at"],
                "attempts": int(row["attempts"]),
            }
            for row in rows
        ]

    def mark_outbox_event_published(self, event_id: str, *, queue_job_id: str) -> bool:
        """Mark an event published only after the durable queue accepts it."""
        if not event_id or len(event_id) > 160 or not queue_job_id or len(queue_job_id) > 100:
            raise OrchestrationError("Invalid outbox publication receipt.")
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._lock_outbox_event(conn, event_id)
                row = conn.execute(
                    "SELECT mission_id, published_at, queue_job_id FROM p3_outbox_events WHERE event_id = ?",
                    (event_id,),
                ).fetchone()
                if row is None:
                    conn.execute("ROLLBACK")
                    return False
                if row["published_at"] is not None:
                    same_receipt = row["queue_job_id"] == queue_job_id
                    conn.execute("COMMIT")
                    return same_receipt
                now = utc_now_iso()
                updated = conn.execute(
                    """
                    UPDATE p3_outbox_events
                    SET published_at = ?, queue_job_id = ?, last_error = NULL, next_attempt_at = NULL
                    WHERE event_id = ? AND published_at IS NULL
                    """,
                    (now, queue_job_id, event_id),
                )
                if updated.rowcount != 1:
                    conn.execute("COMMIT")
                    return False
                self._append_audit_locked(
                    conn,
                    mission_id=row["mission_id"],
                    event_type="outbox_event_published",
                    actor="outbox_dispatcher",
                    payload={"event_id": event_id, "queue_job_id": queue_job_id},
                )
                conn.execute("COMMIT")
                return True
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def mark_outbox_event_failed(self, event_id: str, *, error: str) -> bool:
        """Record a bounded dispatch error without losing the original outbox event."""
        message = str(error or "queue publication failed").strip()[:1000] or "queue publication failed"
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT attempts FROM p3_outbox_events WHERE event_id = ? AND published_at IS NULL",
                (event_id,),
            ).fetchone()
            if row is None:
                return False
            delay = min(3600, 2 ** min(int(row["attempts"]) + 1, 12))
            retry_at = (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat()
            cursor = conn.execute(
                """
                UPDATE p3_outbox_events
                SET attempts = attempts + 1, last_error = ?, next_attempt_at = ?
                WHERE event_id = ? AND published_at IS NULL
                """,
                (message, retry_at, event_id),
            )
            return cursor.rowcount == 1

    def get_mission(self, mission_id: str, *, account_id: str) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = self._require_mission_row(conn, mission_id, account_id)
            return self._row_to_mission(row)

    def get_account_usage(self, *, account_id: str, policy: MissionQuotaPolicy) -> dict[str, int | float]:
        require_id(account_id, "account_id")
        with self._lock, self._connect() as conn:
            return read_account_usage(
                conn, account_id=account_id, now=utc_now_iso(), policy=policy,
                terminal_states=tuple(sorted(TERMINAL_MISSION_STATES)),
            )

    def list_missions(self, *, account_id: str, limit: int = 50) -> list[dict[str, Any]]:
        safe_limit = max(1, min(200, int(limit)))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM p3_missions WHERE account_id = ? ORDER BY updated_at DESC LIMIT ?",
                (account_id, safe_limit),
            ).fetchall()
            return [self._row_to_mission(row) for row in rows]

    def list_packages(self, mission_id: str, *, account_id: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            self._require_mission_row(conn, mission_id, account_id)
            rows = conn.execute(
                "SELECT * FROM p3_work_packages WHERE mission_id = ? ORDER BY priority DESC, created_at ASC, package_id ASC",
                (mission_id,),
            ).fetchall()
            return [self._row_to_package(row) for row in rows]

    def update_mission_state(
        self,
        mission_id: str,
        *,
        account_id: str,
        new_state: str,
        actor: str = "orchestrator",
        consolidated_deliverable: Mapping[str, Any] | None = None,
        metrics: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._require_mission_row(conn, mission_id, account_id)
                updates = ["state = ?", "version = version + 1", "updated_at = ?"]
                params: list[Any] = [new_state, now]
                if consolidated_deliverable is not None:
                    updates.append("consolidated_json = ?")
                    params.append(safe_json_dumps(dict(consolidated_deliverable)))
                if metrics is not None:
                    updates.append("metrics_json = ?")
                    params.append(safe_json_dumps(dict(metrics)))
                params.extend([mission_id, account_id])
                conn.execute(
                    f"UPDATE p3_missions SET {', '.join(updates)} WHERE mission_id = ? AND account_id = ?",
                    params,
                )
                self._append_audit_locked(
                    conn,
                    mission_id=mission_id,
                    event_type=f"mission_state_{new_state}",
                    actor=actor,
                    payload={"previous_state": row["state"], "new_state": new_state},
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return self.get_mission(mission_id, account_id=account_id)

    def add_mission_usage(self, mission_id: str, *, account_id: str, tokens_used: int, cost_usd: float) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE p3_missions
                SET tokens_used = tokens_used + ?, cost_usd = cost_usd + ?, updated_at = ?
                WHERE mission_id = ? AND account_id = ?
                """,
                (max(0, int(tokens_used)), max(0.0, float(cost_usd)), utc_now_iso(), mission_id, account_id),
            )

    def acquire_resource_locks(
        self,
        mission_id: str,
        package_id: str,
        worker_id: str,
        resources: Sequence[str],
        *,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
    ) -> bool:
        if not resources:
            return True
        now = datetime.now(timezone.utc)
        expires = (now + timedelta(seconds=lease_seconds)).isoformat()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._lock_mission(conn, mission_id)
                # Prune expired locks first.
                conn.execute(
                    "DELETE FROM p3_resource_locks WHERE mission_id = ? AND expires_at <= ?",
                    (mission_id, now.isoformat()),
                )
                for resource in sorted(set(resources)):
                    existing = conn.execute(
                        "SELECT package_id, worker_id FROM p3_resource_locks WHERE mission_id = ? AND resource_key = ?",
                        (mission_id, resource),
                    ).fetchone()
                    if existing is not None and existing["package_id"] != package_id:
                        conn.execute("ROLLBACK")
                        return False
                for resource in sorted(set(resources)):
                    conn.execute(
                        """
                        INSERT INTO p3_resource_locks (mission_id, resource_key, package_id, worker_id, expires_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(mission_id, resource_key) DO UPDATE SET
                            package_id = excluded.package_id,
                            worker_id = excluded.worker_id,
                            expires_at = excluded.expires_at
                        """,
                        (mission_id, resource, package_id, worker_id, expires),
                    )
                conn.execute("COMMIT")
                return True
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def release_resource_locks(self, mission_id: str, package_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "DELETE FROM p3_resource_locks WHERE mission_id = ? AND package_id = ?",
                (mission_id, package_id),
            )

    def claim_package(
        self,
        mission_id: str,
        package_id: str,
        *,
        account_id: str,
        worker_id: str,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
    ) -> dict[str, Any] | None:
        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()
        lease_expires = (now + timedelta(seconds=lease_seconds)).isoformat()
        lease_token = uuid.uuid4().hex
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                mission = self._require_mission_row(conn, mission_id, account_id)
                if mission["state"] in TERMINAL_MISSION_STATES | {MissionState.PAUSED.value}:
                    conn.execute("ROLLBACK")
                    return None
                row = conn.execute(
                    "SELECT * FROM p3_work_packages WHERE mission_id = ? AND package_id = ?",
                    (mission_id, package_id),
                ).fetchone()
                if row is None or row["state"] not in {TaskState.READY.value, TaskState.PENDING.value}:
                    conn.execute("ROLLBACK")
                    return None
                if row["attempt_count"] >= row["max_attempts"]:
                    conn.execute("ROLLBACK")
                    return None
                # Check approval gate
                if row["requires_approval"]:
                    apr = conn.execute(
                        "SELECT status FROM p3_approvals WHERE mission_id = ? AND package_id = ? ORDER BY requested_at DESC LIMIT 1",
                        (mission_id, package_id),
                    ).fetchone()
                    if apr is None or apr["status"] != ApprovalStatus.APPROVED.value:
                        conn.execute(
                            "UPDATE p3_work_packages SET state = ?, updated_at = ? WHERE mission_id = ? AND package_id = ?",
                            (TaskState.AWAITING_APPROVAL.value, now_iso, mission_id, package_id),
                        )
                        conn.execute("COMMIT")
                        return None
                # Check resource locks atomically
                resources = json.loads(row["resource_locks_json"])
                if resources:
                    conn.execute(
                        "DELETE FROM p3_resource_locks WHERE mission_id = ? AND expires_at <= ?",
                        (mission_id, now_iso),
                    )
                    for resource in sorted(set(resources)):
                        existing = conn.execute(
                            "SELECT package_id FROM p3_resource_locks WHERE mission_id = ? AND resource_key = ?",
                            (mission_id, resource),
                        ).fetchone()
                        if existing is not None and existing["package_id"] != package_id:
                            conn.execute("ROLLBACK")
                            return None
                    for resource in sorted(set(resources)):
                        conn.execute(
                            """
                            INSERT INTO p3_resource_locks (mission_id, resource_key, package_id, worker_id, expires_at)
                            VALUES (?, ?, ?, ?, ?)
                            ON CONFLICT(mission_id, resource_key) DO UPDATE SET
                                package_id = excluded.package_id,
                                worker_id = excluded.worker_id,
                                expires_at = excluded.expires_at
                            """,
                            (mission_id, resource, package_id, worker_id, lease_expires),
                        )
                conn.execute(
                    """
                    UPDATE p3_work_packages
                    SET state = ?, assigned_worker = ?, lease_token = ?, lease_expires_at = ?,
                        attempt_count = attempt_count + 1, updated_at = ?
                    WHERE mission_id = ? AND package_id = ?
                    """,
                    (TaskState.RUNNING.value, worker_id, lease_token, lease_expires, now_iso, mission_id, package_id),
                )
                self._append_audit_locked(
                    conn,
                    mission_id=mission_id,
                    event_type="package_claimed",
                    package_id=package_id,
                    actor=worker_id,
                    payload={"attempt": row["attempt_count"] + 1, "lease_expires_at": lease_expires},
                )
                updated = conn.execute(
                    "SELECT * FROM p3_work_packages WHERE mission_id = ? AND package_id = ?",
                    (mission_id, package_id),
                ).fetchone()
                conn.execute("COMMIT")
                return self._row_to_package(updated)
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def renew_lease(
        self,
        mission_id: str,
        package_id: str,
        *,
        worker_id: str,
        lease_token: str,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
    ) -> bool:
        now = datetime.now(timezone.utc)
        expires = (now + timedelta(seconds=lease_seconds)).isoformat()
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE p3_work_packages
                SET lease_expires_at = ?, updated_at = ?
                WHERE mission_id = ? AND package_id = ? AND state = ?
                  AND assigned_worker = ? AND lease_token = ? AND lease_expires_at > ?
                """,
                (expires, now.isoformat(), mission_id, package_id, TaskState.RUNNING.value, worker_id, lease_token, now.isoformat()),
            )
            return cursor.rowcount == 1

    def complete_package(
        self,
        mission_id: str,
        package_id: str,
        *,
        account_id: str,
        lease_token: str,
        final_state: str,
        result: Mapping[str, Any] | None = None,
        verification_status: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> bool:
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._require_mission_row(conn, mission_id, account_id)
                row = conn.execute(
                    "SELECT * FROM p3_work_packages WHERE mission_id = ? AND package_id = ?",
                    (mission_id, package_id),
                ).fetchone()
                if row is None or row["lease_token"] != lease_token:
                    conn.execute("ROLLBACK")
                    return False
                conn.execute(
                    """
                    UPDATE p3_work_packages
                    SET state = ?, result_json = ?, verification_status = ?,
                        error_code = ?, error_message = ?,
                        lease_token = NULL, lease_expires_at = NULL, updated_at = ?
                    WHERE mission_id = ? AND package_id = ?
                    """,
                    (
                        final_state,
                        safe_json_dumps(dict(result)) if result is not None else None,
                        verification_status,
                        error_code,
                        error_message[:1000] if isinstance(error_message, str) else None,
                        now,
                        mission_id,
                        package_id,
                    ),
                )
                conn.execute(
                    "DELETE FROM p3_resource_locks WHERE mission_id = ? AND package_id = ?",
                    (mission_id, package_id),
                )
                self._append_audit_locked(
                    conn,
                    mission_id=mission_id,
                    event_type=f"package_{final_state}",
                    package_id=package_id,
                    actor=str(row["assigned_worker"] or "worker"),
                    payload={"verification_status": verification_status, "error_code": error_code},
                )
                conn.execute("COMMIT")
                return True
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def requeue_package(
        self,
        mission_id: str,
        package_id: str,
        *,
        account_id: str,
        lease_token: str,
        error_code: str,
        error_message: str,
    ) -> bool:
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._require_mission_row(conn, mission_id, account_id)
                row = conn.execute(
                    "SELECT * FROM p3_work_packages WHERE mission_id = ? AND package_id = ?",
                    (mission_id, package_id),
                ).fetchone()
                if row is None or row["lease_token"] != lease_token:
                    conn.execute("ROLLBACK")
                    return False
                conn.execute(
                    """
                    UPDATE p3_work_packages
                    SET state = ?, assigned_worker = NULL, lease_token = NULL, lease_expires_at = NULL,
                        error_code = ?, error_message = ?, updated_at = ?
                    WHERE mission_id = ? AND package_id = ?
                    """,
                    (TaskState.READY.value, error_code, error_message[:1000], now, mission_id, package_id),
                )
                conn.execute(
                    "DELETE FROM p3_resource_locks WHERE mission_id = ? AND package_id = ?",
                    (mission_id, package_id),
                )
                self._append_audit_locked(
                    conn,
                    mission_id=mission_id,
                    event_type="package_requeued",
                    package_id=package_id,
                    actor="scheduler",
                    payload={"error_code": error_code, "attempt_count": row["attempt_count"]},
                )
                conn.execute("COMMIT")
                return True
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def mark_package_blocked(self, mission_id: str, package_id: str, *, reason: str) -> None:
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE p3_work_packages
                SET state = ?, error_code = ?, error_message = ?, updated_at = ?
                WHERE mission_id = ? AND package_id = ? AND state IN (?, ?)
                """,
                (
                    TaskState.BLOCKED.value, "upstream_failed", reason[:500], now,
                    mission_id, package_id, TaskState.PENDING.value, TaskState.READY.value,
                ),
            )

    def mark_package_ready(self, mission_id: str, package_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE p3_work_packages SET state = ?, updated_at = ?
                WHERE mission_id = ? AND package_id = ? AND state = ?
                """,
                (TaskState.READY.value, utc_now_iso(), mission_id, package_id, TaskState.PENDING.value),
            )

    def cancel_mission(self, mission_id: str, *, account_id: str, actor: str) -> dict[str, Any]:
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                mission = self._require_mission_row(conn, mission_id, account_id)
                if mission["state"] in TERMINAL_MISSION_STATES:
                    conn.execute("ROLLBACK")
                    return self._row_to_mission(mission)
                conn.execute(
                    "UPDATE p3_missions SET state = ?, version = version + 1, updated_at = ? WHERE mission_id = ?",
                    (MissionState.CANCELLED.value, now, mission_id),
                )
                conn.execute(
                    """
                    UPDATE p3_work_packages
                    SET state = ?, lease_token = NULL, lease_expires_at = NULL, updated_at = ?
                    WHERE mission_id = ? AND state NOT IN (?, ?, ?, ?)
                    """,
                    (
                        TaskState.CANCELLED.value, now, mission_id,
                        TaskState.COMPLETED.value, TaskState.FAILED.value,
                        TaskState.UNVERIFIED.value, TaskState.CANCELLED.value,
                    ),
                )
                conn.execute("DELETE FROM p3_resource_locks WHERE mission_id = ?", (mission_id,))
                self._append_audit_locked(conn, mission_id=mission_id, event_type="mission_cancelled", actor=actor)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return self.get_mission(mission_id, account_id=account_id)

    def recover_expired_leases(self, mission_id: str, *, account_id: str, force_recover_all_running: bool = False) -> dict[str, int]:
        """Recover expired (or restarted) running package leases safely."""
        now_iso = utc_now_iso()
        counters = {"requeued": 0, "failed_unknown": 0}
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._require_mission_row(conn, mission_id, account_id)
                if force_recover_all_running:
                    rows = conn.execute(
                        "SELECT * FROM p3_work_packages WHERE mission_id = ? AND state = ?",
                        (mission_id, TaskState.RUNNING.value),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM p3_work_packages WHERE mission_id = ? AND state = ? AND lease_expires_at <= ?",
                        (mission_id, TaskState.RUNNING.value, now_iso),
                    ).fetchall()
                for row in rows:
                    pkg_id = row["package_id"]
                    can_retry = bool(row["idempotent"]) and row["attempt_count"] < row["max_attempts"]
                    if can_retry:
                        conn.execute(
                            """
                            UPDATE p3_work_packages
                            SET state = ?, assigned_worker = NULL, lease_token = NULL, lease_expires_at = NULL,
                                error_code = ?, error_message = ?, updated_at = ?
                            WHERE mission_id = ? AND package_id = ?
                            """,
                            (TaskState.READY.value, "lease_recovered", "Expired lease requeued safely.", now_iso, mission_id, pkg_id),
                        )
                        self._append_audit_locked(
                            conn, mission_id=mission_id, event_type="lease_requeued",
                            package_id=pkg_id, actor="recovery",
                        )
                        counters["requeued"] += 1
                    else:
                        conn.execute(
                            """
                            UPDATE p3_work_packages
                            SET state = ?, lease_token = NULL, lease_expires_at = NULL,
                                error_code = ?, error_message = ?, updated_at = ?
                            WHERE mission_id = ? AND package_id = ?
                            """,
                            (
                                TaskState.FAILED.value,
                                "outcome_unknown",
                                "Worker lease expired and automatic replay is disabled.",
                                now_iso, mission_id, pkg_id,
                            ),
                        )
                        self._append_audit_locked(
                            conn, mission_id=mission_id, event_type="lease_failed_unknown",
                            package_id=pkg_id, actor="recovery",
                        )
                        counters["failed_unknown"] += 1
                    conn.execute("DELETE FROM p3_resource_locks WHERE mission_id = ? AND package_id = ?", (mission_id, pkg_id))
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return counters

    def save_checkpoint(self, mission_id: str, *, account_id: str, label: str, package_id: str | None = None) -> CheckpointRecord:
        with self._lock, self._connect() as conn:
            mission = self._require_mission_row(conn, mission_id, account_id)
            pkg_rows = conn.execute(
                "SELECT package_id, state, attempt_count, verification_status FROM p3_work_packages WHERE mission_id = ? ORDER BY package_id ASC",
                (mission_id,),
            ).fetchall()
            snapshot = {
                "mission_state": mission["state"],
                "tokens_used": mission["tokens_used"],
                "cost_usd": mission["cost_usd"],
                "packages": {
                    row["package_id"]: {
                        "state": row["state"],
                        "attempt_count": row["attempt_count"],
                        "verification_status": row["verification_status"],
                    }
                    for row in pkg_rows
                },
            }
            cid = f"chk_{uuid.uuid4().hex[:14]}"
            created_at = utc_now_iso()
            conn.execute(
                """
                INSERT INTO p3_checkpoints (checkpoint_id, mission_id, package_id, label, state_snapshot_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (cid, mission_id, package_id, label[:120], safe_json_dumps(snapshot), created_at),
            )
            return CheckpointRecord(
                checkpoint_id=cid,
                mission_id=mission_id,
                package_id=package_id,
                label=label[:120],
                state_snapshot=snapshot,
                created_at=created_at,
            )

    def list_checkpoints(self, mission_id: str, *, account_id: str, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            self._require_mission_row(conn, mission_id, account_id)
            rows = conn.execute(
                "SELECT * FROM p3_checkpoints WHERE mission_id = ? ORDER BY created_at DESC LIMIT ?",
                (mission_id, max(1, min(200, int(limit)))),
            ).fetchall()
            return [
                {
                    "checkpoint_id": r["checkpoint_id"],
                    "mission_id": r["mission_id"],
                    "package_id": r["package_id"],
                    "label": r["label"],
                    "state_snapshot": json.loads(r["state_snapshot_json"]),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def put_artifact(
        self,
        *,
        mission_id: str,
        account_id: str,
        package_id: str,
        name: str,
        content: Mapping[str, Any],
        allowed_roles: Sequence[str] = ("*",),
        content_type: str = "application/json",
    ) -> ArtifactRecord:
        require_bounded_text(name, "artifact name", maximum=160)
        serialized = safe_json_dumps(dict(content))
        digest = sha256_text(serialized)
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._require_mission_row(conn, mission_id, account_id)
                row = conn.execute(
                    "SELECT COALESCE(MAX(version), 0) AS max_ver FROM p3_artifacts WHERE mission_id = ? AND name = ?",
                    (mission_id, name),
                ).fetchone()
                version = int(row["max_ver"]) + 1
                aid = f"art_{uuid.uuid4().hex[:14]}"
                conn.execute(
                    """
                    INSERT INTO p3_artifacts (
                        artifact_id, mission_id, package_id, name, content_type,
                        content_sha256, content_json, allowed_roles_json, version, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (aid, mission_id, package_id, name, content_type, digest, serialized, safe_json_dumps(list(allowed_roles)), version, now),
                )
                self._append_audit_locked(
                    conn, mission_id=mission_id, event_type="artifact_stored",
                    package_id=package_id, actor=package_id,
                    payload={"artifact_id": aid, "name": name, "version": version, "sha256": digest},
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return ArtifactRecord(
            artifact_id=aid, mission_id=mission_id, package_id=package_id,
            name=name, content_type=content_type, content_sha256=digest,
            content=dict(content), allowed_roles=tuple(allowed_roles),
            version=version, created_at=now,
        )

    def list_artifacts(self, mission_id: str, *, account_id: str, role: str | None = None) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            self._require_mission_row(conn, mission_id, account_id)
            rows = conn.execute(
                "SELECT * FROM p3_artifacts WHERE mission_id = ? ORDER BY created_at ASC, version ASC",
                (mission_id,),
            ).fetchall()
        results: list[dict[str, Any]] = []
        for r in rows:
            allowed = json.loads(r["allowed_roles_json"])
            if role is not None and "*" not in allowed and role not in allowed:
                continue
            results.append({
                "artifact_id": r["artifact_id"],
                "mission_id": r["mission_id"],
                "package_id": r["package_id"],
                "name": r["name"],
                "content_type": r["content_type"],
                "content_sha256": r["content_sha256"],
                "content": json.loads(r["content_json"]),
                "allowed_roles": allowed,
                "version": r["version"],
                "created_at": r["created_at"],
            })
        return results

    def record_verification(self, report: VerificationReport, *, account_id: str) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._require_mission_row(conn, report.mission_id, account_id)
                data = report.to_dict()
                conn.execute(
                    """
                    INSERT INTO p3_verifications (verification_id, mission_id, package_id, status, quality_score, report_json, verified_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        report.verification_id, report.mission_id, report.package_id,
                        report.status, report.quality_score, safe_json_dumps(data), report.verified_at,
                    ),
                )
                self._append_audit_locked(
                    conn, mission_id=report.mission_id, event_type=f"verification_{report.status}",
                    package_id=report.package_id, actor=report.reviewer,
                    payload={"quality_score": report.quality_score, "escalate": report.escalate},
                )
                conn.execute("COMMIT")
                return data
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def list_verifications(self, mission_id: str, *, account_id: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            self._require_mission_row(conn, mission_id, account_id)
            rows = conn.execute(
                "SELECT report_json FROM p3_verifications WHERE mission_id = ? ORDER BY verified_at ASC",
                (mission_id,),
            ).fetchall()
            return [json.loads(r["report_json"]) for r in rows]

    def list_approvals(self, mission_id: str, *, account_id: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            self._require_mission_row(conn, mission_id, account_id)
            rows = conn.execute(
                "SELECT * FROM p3_approvals WHERE mission_id = ? ORDER BY requested_at ASC",
                (mission_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def decide_approval(
        self,
        mission_id: str,
        approval_id: str,
        *,
        account_id: str,
        decision: str,
        confirmation_digest: str,
        decided_by: str,
    ) -> dict[str, Any]:
        if decision not in {ApprovalStatus.APPROVED.value, ApprovalStatus.REJECTED.value}:
            raise OrchestrationError("Approval decision must be 'approved' or 'rejected'.")
        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._require_mission_row(conn, mission_id, account_id)
                row = conn.execute(
                    "SELECT * FROM p3_approvals WHERE mission_id = ? AND approval_id = ?",
                    (mission_id, approval_id),
                ).fetchone()
                if row is None:
                    raise OrchestrationError("Approval request not found.")
                if row["status"] != ApprovalStatus.PENDING.value:
                    raise OrchestrationError("Approval request is already decided.")
                if parse_utc_iso(row["expires_at"], "expires_at") <= now:
                    conn.execute(
                        "UPDATE p3_approvals SET status = ?, decided_at = ? WHERE approval_id = ?",
                        (ApprovalStatus.EXPIRED.value, now_iso, approval_id),
                    )
                    conn.execute("COMMIT")
                    raise OrchestrationError("Approval request has expired.")
                if not hmac.compare_digest(str(row["confirmation_digest"]), str(confirmation_digest)):
                    raise PermissionDeniedError("Confirmation digest does not match this action.")
                conn.execute(
                    "UPDATE p3_approvals SET status = ?, decided_at = ?, decided_by = ? WHERE approval_id = ?",
                    (decision, now_iso, decided_by, approval_id),
                )
                pkg_state = TaskState.READY.value if decision == ApprovalStatus.APPROVED.value else TaskState.CANCELLED.value
                conn.execute(
                    "UPDATE p3_work_packages SET state = ?, updated_at = ? WHERE mission_id = ? AND package_id = ? AND state = ?",
                    (pkg_state, now_iso, mission_id, row["package_id"], TaskState.AWAITING_APPROVAL.value),
                )
                self._append_audit_locked(
                    conn, mission_id=mission_id, event_type=f"approval_{decision}",
                    package_id=row["package_id"], actor=decided_by,
                    payload={"approval_id": approval_id},
                )
                updated = conn.execute("SELECT * FROM p3_approvals WHERE approval_id = ?", (approval_id,)).fetchone()
                conn.execute("COMMIT")
                return dict(updated)
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def list_audit_events(self, mission_id: str, *, account_id: str, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            self._require_mission_row(conn, mission_id, account_id)
            rows = conn.execute(
                "SELECT * FROM p3_audit_events WHERE mission_id = ? ORDER BY seq ASC LIMIT ?",
                (mission_id, max(1, min(500, int(limit)))),
            ).fetchall()
            return [
                {
                    "event_id": r["event_id"],
                    "mission_id": r["mission_id"],
                    "event_type": r["event_type"],
                    "package_id": r["package_id"],
                    "actor": r["actor"],
                    "payload": json.loads(r["payload_json"]),
                    "prev_hash": r["prev_hash"],
                    "event_hash": r["event_hash"],
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    @staticmethod
    def _row_to_mission(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "mission_id": row["mission_id"],
            "account_id": row["account_id"],
            "goal": row["goal"],
            "workflow_name": row["workflow_name"],
            "state": row["state"],
            "priority": row["priority"],
            "max_concurrency": row["max_concurrency"],
            "token_budget": row["token_budget"],
            "cost_budget_usd": row["cost_budget_usd"],
            "tokens_used": row["tokens_used"],
            "cost_usd": row["cost_usd"],
            "deadline_at": row["deadline_at"],
            "consolidated_deliverable": json.loads(row["consolidated_json"]) if row["consolidated_json"] else None,
            "metrics": json.loads(row["metrics_json"]) if row["metrics_json"] else {},
            "version": row["version"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _row_to_package(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "mission_id": row["mission_id"],
            "package_id": row["package_id"],
            "account_id": row["account_id"],
            "title": row["title"],
            "description": row["description"],
            "specialist_role": row["specialist_role"],
            "depends_on": json.loads(row["depends_on_json"]),
            "priority": row["priority"],
            "complexity": row["complexity"],
            "required_tools": json.loads(row["required_tools_json"]),
            "resource_locks": json.loads(row["resource_locks_json"]),
            "expected_deliverables": json.loads(row["expected_deliverables_json"]),
            "input_context": json.loads(row["input_context_json"]),
            "idempotent": bool(row["idempotent"]),
            "requires_approval": bool(row["requires_approval"]),
            "approval_action_summary": row["approval_action_summary"],
            "verification_policy": row["verification_policy"],
            "state": row["state"],
            "assigned_worker": row["assigned_worker"],
            "lease_token": row["lease_token"],
            "lease_expires_at": row["lease_expires_at"],
            "attempt_count": row["attempt_count"],
            "max_attempts": row["max_attempts"],
            "timeout_seconds": row["timeout_seconds"],
            "estimated_tokens": row["estimated_tokens"],
            "estimated_cost_usd": row["estimated_cost_usd"],
            "dedup_key": row["dedup_key"],
            "result": json.loads(row["result_json"]) if row["result_json"] else None,
            "verification_status": row["verification_status"],
            "error_code": row["error_code"],
            "error_message": row["error_message"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }