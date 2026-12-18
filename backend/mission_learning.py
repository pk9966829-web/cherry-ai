"""Account-scoped, evidence-gated learning from durable agent missions.

This module stores compact strategy evidence only. It never stores prompts,
step arguments, receipt bodies, screen content, or personal-memory records.
Strategies are advisory and cannot authorize or dispatch actions.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

MAX_STEPS = 50
MAX_OUTCOMES_PER_ACCOUNT = 200
MAX_STRATEGIES_PER_ACCOUNT = 100
RETENTION_DAYS = 180


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return None
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def _safe_identity(value: object, limit: int = 128) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _intent_fingerprint(goal: object) -> str:
    text = goal.casefold()[:2000] if isinstance(goal, str) else ""
    tokens = sorted(set(re.findall(r"[a-z0-9]{3,}", text)))
    # Only the digest is retained; raw user goals are deliberately discarded.
    return hashlib.sha256(" ".join(tokens[:80]).encode("utf-8")).hexdigest()


def classify_task_outcome(task: Mapping[str, Any], ledger_integrity: Mapping[str, Any],\n                          audit_events: object = None) -> dict[str, Any]:
    """Classify only from server-loaded task state, receipts and ledger integrity."""
    if not isinstance(task, Mapping) or not isinstance(ledger_integrity, Mapping):
        return {"state": "unverified", "reason": "invalid_task_or_integrity"}
    state = task.get("state")
    steps = task.get("steps")
    if ledger_integrity.get("valid") is not True:
        return {"state": "unverified", "reason": "audit_chain_invalid"}
    if not isinstance(steps, list) or not steps or len(steps) > MAX_STEPS:
        return {"state": "unverified", "reason": "invalid_or_oversized_step_list"}
    ids: set[str] = set()
    fingerprints: list[str] = []
    step_by_id: dict[str, Mapping[str, Any]] = {}
    for step in steps:
        if not isinstance(step, Mapping):
            return {"state": "unverified", "reason": "malformed_step"}
        step_id = _safe_identity(step.get("step_id"), 100)
        if not step_id or step_id in ids:
            return {"state": "unverified", "reason": "missing_or_duplicate_step_id"}
        ids.add(step_id)
        step_by_id[step_id] = step
        receipt = step.get("receipt")
        if not isinstance(receipt, Mapping):
            return {"state": "unverified", "reason": "missing_receipt"}
        if receipt.get("execution_success") is not True:
            return {"state": "failed" if receipt.get("execution_success") is False else "unverified",
                    "reason": "execution_not_successful"}
        if receipt.get("outcome_verified") is not True:
            return {"state": "unverified", "reason": "outcome_not_verified"}
        verification = receipt.get("verification")
        receipt_id = _safe_identity(receipt.get("receipt_id"), 128)
        if isinstance(verification, Mapping):
            method = _safe_identity(verification.get("method"), 64)
            observed_at = _iso(verification.get("observed_at"))
            if not method or observed_at is None or observed_at > _now() + timedelta(minutes=5):
                return {"state": "unverified", "reason": "verification_provenance_invalid"}
            provenance = f"{method}:{observed_at.isoformat()}"
        elif receipt_id:
            # For steps that do not require a separate observation, the runtime's
            # outcome_verified flag is backed by the consumed signed receipt ID.
            provenance = f"signed_receipt:{receipt_id}"
        else:
            return {"state": "unverified", "reason": "verification_provenance_missing"}
        # A digest supports later audit correlation without retaining receipt data.
        fingerprints.append(hashlib.sha256(
            f"{step_id}:{provenance}".encode("utf-8")
        ).hexdigest())

    if not isinstance(audit_events, list):
        return {"state": "unverified", "reason": "audit_event_evidence_missing"}
    if state in {"failed", "rejected"}:
        failed_event = any(
            isinstance(event, Mapping)
            and event.get("event_type") == "step_result_recorded"
            and event.get("step_id") in ids
            and isinstance(event.get("metadata"), Mapping)
            and event["metadata"].get("state") == "failed"
            for event in audit_events[-100:]
        )
        return ({"state": "failed", "reason": "audited_step_failure"}
                if failed_event else {"state": "unverified", "reason": "audited_failure_evidence_missing"})
    if state != "completed":
        return {"state": "unverified", "reason": "task_not_completed"}

    completion_event = next((
        event for event in reversed(audit_events[-100:])
        if isinstance(event, Mapping) and event.get("event_type") == "task_completed"
        and isinstance(event.get("metadata"), Mapping)
    ), None)
    if completion_event is None:
        return {"state": "unverified", "reason": "task_completion_event_missing"}
    audited_results = completion_event["metadata"].get("step_results")
    if not isinstance(audited_results, list) or len(audited_results) != len(step_by_id):
        return {"state": "unverified", "reason": "audited_receipt_set_incomplete"}
    audited_by_id: dict[str, Mapping[str, Any]] = {}
    for item in audited_results:
        if not isinstance(item, Mapping):
            return {"state": "unverified", "reason": "malformed_audited_receipt"}
        step_id = item.get("step_id")
        if not isinstance(step_id, str) or step_id not in step_by_id or step_id in audited_by_id:
            return {"state": "unverified", "reason": "duplicate_or_unexpected_audited_receipt"}
        audited_by_id[step_id] = item
    for step_id, step in step_by_id.items():
        receipt = step.get("receipt")
        audited = audited_by_id.get(step_id)
        if not isinstance(receipt, Mapping) or not isinstance(audited, Mapping):
            return {"state": "unverified", "reason": "receipt_or_audit_record_missing"}
        encoded = json.dumps(dict(receipt), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        if (audited.get("receipt_sha256") != digest
                or audited.get("execution_success") is not True
                or audited.get("outcome_verified") is not True):
            return {"state": "unverified", "reason": "receipt_does_not_match_completion_audit"}
    return {
        "state": "verified_success",
        "reason": "all_steps_have_verified_receipts_and_valid_ledger",
        "step_count": len(steps),
        "receipt_fingerprints": fingerprints,
        "ledger_event_count": max(0, min(int(ledger_integrity.get("event_count", 0)), 10000))
            if isinstance(ledger_integrity.get("event_count", 0), int)
            and not isinstance(ledger_integrity.get("event_count", 0), bool) else 0,
    }


def _strategy_descriptor(task: Mapping[str, Any]) -> tuple[str, dict[str, Any]] | None:
    steps = task.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
        return None
    sequence: list[dict[str, str]] = []
    for step in steps:
        if not isinstance(step, Mapping):
            return None
        capability = _safe_identity(step.get("capability"), 100)
        platform = _safe_identity(step.get("target_platform"), 32)
        if not capability or not platform:
            return None
        sequence.append({"capability": capability, "platform": platform})
    intent = _intent_fingerprint(task.get("goal"))
    canonical = json.dumps({"intent": intent, "sequence": sequence},
                           sort_keys=True, separators=(",", ":"))
    key = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return key, {
        "intent_fingerprint": intent,
        "sequence": sequence,
        "step_count": len(sequence),
    }


class MissionLearningStore:
    """Small SQLite ledger with per-account limits and idempotent mission writes."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)

    def _connect(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(str(self.db_path), timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout = 10000")
        return db

    def initialize(self) -> None:
        with self._connect() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS mission_learning_outcomes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    mission_id TEXT NOT NULL,
                    strategy_key TEXT,
                    outcome_state TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    UNIQUE(user_id, mission_id)
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS mission_learning_strategies (
                    user_id TEXT NOT NULL,
                    strategy_key TEXT NOT NULL,
                    descriptor_json TEXT NOT NULL,
                    success_count INTEGER NOT NULL DEFAULT 0,
                    failure_count INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(user_id, strategy_key)
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS idx_learning_outcomes_user ON mission_learning_outcomes(user_id, id)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_learning_strategies_user ON mission_learning_strategies(user_id, updated_at)")

    def _prune(self, db: sqlite3.Connection, user_id: str, now: datetime) -> None:
        cutoff = (now - timedelta(days=RETENTION_DAYS)).isoformat()
        db.execute("DELETE FROM mission_learning_outcomes WHERE user_id = ? AND created_at < ?", (user_id, cutoff))
        db.execute("""
            DELETE FROM mission_learning_outcomes WHERE user_id = ? AND id NOT IN
            (SELECT id FROM mission_learning_outcomes WHERE user_id = ? ORDER BY id DESC LIMIT ?)
        """, (user_id, user_id, MAX_OUTCOMES_PER_ACCOUNT))
        db.execute("DELETE FROM mission_learning_strategies WHERE user_id = ? AND updated_at < ?", (user_id, cutoff))
        db.execute("""
            DELETE FROM mission_learning_strategies WHERE user_id = ? AND strategy_key NOT IN
            (SELECT strategy_key FROM mission_learning_strategies WHERE user_id = ?
             ORDER BY success_count DESC, updated_at DESC LIMIT ?)
        """, (user_id, user_id, MAX_STRATEGIES_PER_ACCOUNT))

    def record_task(self, user_id: str, task: Mapping[str, Any],
                    ledger_integrity: Mapping[str, Any],
                    audit_events: object = None) -> dict[str, Any]:
        account = _safe_identity(user_id, 256)
        mission_id = _safe_identity(task.get("task_id") if isinstance(task, Mapping) else None, 128)
        if not account or not mission_id:
            raise ValueError("A valid account and mission ID are required.")
        classified = classify_task_outcome(task, ledger_integrity, audit_events)
        descriptor = _strategy_descriptor(task) if classified["state"] in {"verified_success", "failed"} else None
        strategy_key, strategy = descriptor if descriptor else (None, None)
        now = _now()
        evidence = {
            "step_count": classified.get("step_count", len(task.get("steps", []))
                if isinstance(task.get("steps"), list) else 0),
            "ledger_event_count": classified.get("ledger_event_count", 0),
            "receipt_fingerprints": classified.get("receipt_fingerprints", []),
        }
        self.initialize()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT outcome_state, reason FROM mission_learning_outcomes WHERE user_id = ? AND mission_id = ?",
                (account, mission_id),
            ).fetchone()
            if existing:
                self._prune(db, account, now)
                return {"recorded": False, "duplicate": True,
                        "outcome_state": existing["outcome_state"], "reason": existing["reason"]}
            db.execute("""
                INSERT INTO mission_learning_outcomes
                (user_id, mission_id, strategy_key, outcome_state, reason, created_at, evidence_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (account, mission_id, strategy_key, classified["state"], classified["reason"],
                  now.isoformat(), json.dumps(evidence, separators=(",", ":"))))
            if strategy_key and strategy:
                row = db.execute(
                    "SELECT success_count, failure_count FROM mission_learning_strategies WHERE user_id = ? AND strategy_key = ?",
                    (account, strategy_key),
                ).fetchone()
                successes = (row["success_count"] if row else 0) + (1 if classified["state"] == "verified_success" else 0)
                failures = (row["failure_count"] if row else 0) + (1 if classified["state"] == "failed" else 0)
                db.execute("""
                    INSERT INTO mission_learning_strategies
                    (user_id, strategy_key, descriptor_json, success_count, failure_count, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(user_id, strategy_key) DO UPDATE SET
                      descriptor_json=excluded.descriptor_json,
                      success_count=excluded.success_count,
                      failure_count=excluded.failure_count,
                      updated_at=excluded.updated_at
                """, (account, strategy_key, json.dumps(strategy, separators=(",", ":")),
                      successes, failures, now.isoformat()))
            self._prune(db, account, now)
        return {"recorded": True, "duplicate": False,
                "outcome_state": classified["state"], "reason": classified["reason"],
                "strategy_key": strategy_key}

    def list_strategies(self, user_id: str, limit: int = 30) -> dict[str, Any]:
        account = _safe_identity(user_id, 256)
        if not account:
            raise ValueError("A valid account is required.")
        safe_limit = max(1, min(limit, 100)) if isinstance(limit, int) and not isinstance(limit, bool) else 30
        self.initialize()
        now = _now()
        with self._connect() as db:
            self._prune(db, account, now)
            rows = db.execute("""
                SELECT strategy_key, descriptor_json, success_count, failure_count, updated_at
                FROM mission_learning_strategies WHERE user_id = ?
                ORDER BY updated_at DESC LIMIT ?
            """, (account, safe_limit)).fetchall()
            history = db.execute("""
                SELECT mission_id, strategy_key, outcome_state, reason, created_at, evidence_json
                FROM mission_learning_outcomes WHERE user_id = ? ORDER BY id DESC LIMIT 30
            """, (account,)).fetchall()
        strategies = []
        for row in rows:
            successes, failures = row["success_count"], row["failure_count"]
            confidence = round((successes + 1) / (successes + failures + 2), 3)
            status = ("usable" if successes >= 2 and confidence >= 0.60 else
                      "suppressed" if failures >= 2 and failures > successes else
                      "candidate" if successes >= 1 else "insufficient_evidence")
            strategies.append({
                "strategy_key": row["strategy_key"],
                "strategy": json.loads(row["descriptor_json"]),
                "verified_successes": successes,
                "verified_failures": failures,
                "confidence_estimate": confidence,
                "status": status,
                "updated_at": row["updated_at"],
                "automatic_execution": False,
            })
        outcomes = [{
            "mission_id": row["mission_id"],
            "strategy_key": row["strategy_key"],
            "outcome_state": row["outcome_state"],
            "reason": row["reason"],
            "created_at": row["created_at"],
            "evidence": json.loads(row["evidence_json"]),
        } for row in history]
        return {"strategies": strategies, "recent_outcomes": outcomes,
                "retention_days": RETENTION_DAYS,
                "limits": {"outcomes_per_account": MAX_OUTCOMES_PER_ACCOUNT,
                           "strategies_per_account": MAX_STRATEGIES_PER_ACCOUNT}}
