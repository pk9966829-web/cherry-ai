"""PostgreSQL-backed durable queue for distributed CHERRY AI workers.

The queue is a control-plane primitive, not an execution-authority grant. Jobs
carry bounded JSON envelopes/references; handlers must still use the existing
account, capability, approval, and verification checks before side effects.
"""
from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

_NAME = re.compile(r"^[a-z][a-z0-9_.-]{0,62}$")
_MAX_PAYLOAD_BYTES = 64 * 1024
_TERMINAL = frozenset({"succeeded", "dead", "cancelled"})


class QueueError(RuntimeError):
    """Base error for queue configuration and lifecycle failures."""


class QueueNotConfigured(QueueError):
    """Raised when the distributed PostgreSQL queue is not configured."""


class InvalidJob(QueueError):
    """Raised for malformed or over-sized job envelopes."""


class LeaseLost(QueueError):
    """Raised when a worker attempts to mutate a job without its current lease."""


@dataclass(frozen=True)
class JobLease:
    job_id: str
    tenant_id: str
    queue_name: str
    job_type: str
    payload: dict[str, Any]
    attempt: int
    max_attempts: int
    lease_owner: str
    lease_token: str
    lease_until: str


class PostgresJobQueue:
    """Concurrent-safe queue using PostgreSQL row locks and SKIP LOCKED.

    Each operation owns a short-lived connection. No connection or transaction
    is held while user/provider code runs. At-least-once delivery is explicit:
    handlers must be idempotent and use job_id as their idempotency reference.
    """

    def __init__(
        self,
        dsn: str | None = None,
        *,
        connect: Callable[..., Any] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.dsn = (dsn if dsn is not None else os.getenv("VOSI_DISTRIBUTED_DATABASE_URL", "")).strip()
        if not self.dsn:
            raise QueueNotConfigured("Set VOSI_DISTRIBUTED_DATABASE_URL to enable the distributed queue.")
        if connect is None:
            try:
                import psycopg
            except ImportError as exc:
                raise QueueNotConfigured("Install the pinned psycopg[binary] dependency to use the distributed queue.") from exc
            connect = psycopg.connect
        self._connect = connect
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    @staticmethod
    def _name(value: str, field: str) -> str:
        if not isinstance(value, str) or not _NAME.fullmatch(value):
            raise InvalidJob(f"{field} must be a lowercase identifier (letters, digits, dot, dash, underscore).")
        return value

    @staticmethod
    def _json_payload(payload: Mapping[str, Any]) -> str:
        if not isinstance(payload, Mapping):
            raise InvalidJob("payload must be a JSON object.")
        try:
            encoded = json.dumps(dict(payload), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise InvalidJob("payload must contain finite, JSON-serializable values.") from exc
        if len(encoded.encode("utf-8")) > _MAX_PAYLOAD_BYTES:
            raise InvalidJob(f"payload exceeds {_MAX_PAYLOAD_BYTES} bytes.")
        return encoded

    def initialize(self) -> None:
        """Create the queue schema and indexes idempotently."""
        statements = (
            """
            CREATE TABLE IF NOT EXISTS cherry_distributed_jobs (
                job_id UUID PRIMARY KEY,
                tenant_id VARCHAR(100) NOT NULL,
                queue_name VARCHAR(63) NOT NULL,
                job_type VARCHAR(63) NOT NULL,
                payload JSONB NOT NULL,
                idempotency_key VARCHAR(160),
                priority SMALLINT NOT NULL DEFAULT 5 CHECK (priority BETWEEN 1 AND 10),
                status VARCHAR(16) NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending','leased','succeeded','dead','cancelled')),
                run_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
                max_attempts SMALLINT NOT NULL DEFAULT 5 CHECK (max_attempts BETWEEN 1 AND 20),
                lease_owner VARCHAR(100),
                lease_token UUID,
                lease_until TIMESTAMPTZ,
                result JSONB,
                last_error VARCHAR(2000),
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                completed_at TIMESTAMPTZ,
                CONSTRAINT cherry_jobs_idempotency_unique
                    UNIQUE (tenant_id, queue_name, idempotency_key)
            )
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_cherry_jobs_claim
            ON cherry_distributed_jobs (queue_name, priority DESC, run_at, created_at)
            WHERE status = 'pending'
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_cherry_jobs_expired_lease
            ON cherry_distributed_jobs (lease_until)
            WHERE status = 'leased'
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_cherry_jobs_tenant_status
            ON cherry_distributed_jobs (tenant_id, status, created_at DESC)
            """,
        )
        with self._connect(self.dsn) as conn:
            with conn.cursor() as cur:
                # Serialize first-time schema creation when many workers start together.
                cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("cherry_distributed_jobs_schema_v1",))
                for statement in statements:
                    cur.execute(statement)

    def enqueue(
        self,
        *,
        tenant_id: str,
        queue_name: str,
        job_type: str,
        payload: Mapping[str, Any],
        idempotency_key: str | None = None,
        priority: int = 5,
        delay_seconds: float = 0,
        max_attempts: int = 5,
    ) -> dict[str, Any]:
        if not isinstance(tenant_id, str) or not tenant_id.strip() or len(tenant_id) > 100:
            raise InvalidJob("tenant_id must contain 1 to 100 characters.")
        queue_name = self._name(queue_name, "queue_name")
        job_type = self._name(job_type, "job_type")
        if isinstance(priority, bool) or not isinstance(priority, int) or not 1 <= priority <= 10:
            raise InvalidJob("priority must be an integer from 1 to 10.")
        if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or not 1 <= max_attempts <= 20:
            raise InvalidJob("max_attempts must be an integer from 1 to 20.")
        if isinstance(delay_seconds, bool) or not isinstance(delay_seconds, (int, float)) or not 0 <= delay_seconds <= 31_536_000:
            raise InvalidJob("delay_seconds must be between 0 and 31536000.")
        if idempotency_key is not None and (not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key) > 160):
            raise InvalidJob("idempotency_key must contain 1 to 160 characters.")
        payload_json = self._json_payload(payload)
        job_id = str(uuid.uuid4())
        with self._connect(self.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO cherry_distributed_jobs
                      (job_id, tenant_id, queue_name, job_type, payload, idempotency_key,
                       priority, run_at, max_attempts)
                    VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s,
                            NOW() + (%s * INTERVAL '1 second'), %s)
                    ON CONFLICT (tenant_id, queue_name, idempotency_key) DO NOTHING
                    RETURNING job_id, tenant_id, queue_name, job_type, status, attempts,
                              max_attempts, run_at, created_at
                    """,
                    (job_id, tenant_id.strip(), queue_name, job_type, payload_json,
                     idempotency_key, priority, float(delay_seconds), max_attempts),
                )
                row = cur.fetchone()
                if row is None and idempotency_key is not None:
                    cur.execute(
                        """
                        SELECT job_id, tenant_id, queue_name, job_type, status, attempts,
                               max_attempts, run_at, created_at, payload
                        FROM cherry_distributed_jobs
                        WHERE tenant_id = %s AND queue_name = %s AND idempotency_key = %s
                        """,
                        (tenant_id.strip(), queue_name, idempotency_key),
                    )
                    existing = cur.fetchone()
                    if not existing or existing[3] != job_type or dict(existing[9]) != dict(payload):
                        raise InvalidJob("idempotency_key was already used for a different job payload or type.")
                    row = existing[:9]
        return self._row_dict(row)

    def claim(self, *, queue_name: str, worker_id: str, lease_seconds: int = 120) -> JobLease | None:
        queue_name = self._name(queue_name, "queue_name")
        if not isinstance(worker_id, str) or not worker_id.strip() or len(worker_id) > 100:
            raise InvalidJob("worker_id must contain 1 to 100 characters.")
        if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int) or not 15 <= lease_seconds <= 3600:
            raise InvalidJob("lease_seconds must be between 15 and 3600.")
        token = str(uuid.uuid4())
        with self._connect(self.dsn) as conn:
            with conn.cursor() as cur:
                # Expired leases are retried only within their bounded attempt budget.
                cur.execute(
                    """
                    UPDATE cherry_distributed_jobs
                    SET status = CASE WHEN attempts >= max_attempts THEN 'dead' ELSE 'pending' END,
                        lease_owner = NULL, lease_token = NULL, lease_until = NULL,
                        last_error = COALESCE(last_error, 'worker lease expired'),
                        completed_at = CASE WHEN attempts >= max_attempts THEN NOW() ELSE NULL END,
                        updated_at = NOW()
                    WHERE status = 'leased' AND lease_until < NOW()
                    """
                )
                cur.execute(
                    """
                    WITH candidate AS (
                        SELECT job_id
                        FROM cherry_distributed_jobs
                        WHERE queue_name = %s AND status = 'pending' AND run_at <= NOW()
                        ORDER BY priority DESC, run_at ASC, created_at ASC
                        FOR UPDATE SKIP LOCKED
                        LIMIT 1
                    )
                    UPDATE cherry_distributed_jobs AS job
                    SET status = 'leased', attempts = attempts + 1,
                        lease_owner = %s, lease_token = %s::uuid,
                        lease_until = NOW() + (%s * INTERVAL '1 second'),
                        updated_at = NOW()
                    FROM candidate
                    WHERE job.job_id = candidate.job_id
                    RETURNING job.job_id, job.tenant_id, job.queue_name, job.job_type,
                              job.payload, job.attempts, job.max_attempts, job.lease_owner,
                              job.lease_token, job.lease_until
                    """,
                    (queue_name, worker_id.strip(), token, lease_seconds),
                )
                row = cur.fetchone()
        if not row:
            return None
        return JobLease(
            job_id=str(row[0]), tenant_id=row[1], queue_name=row[2], job_type=row[3],
            payload=dict(row[4]), attempt=int(row[5]), max_attempts=int(row[6]),
            lease_owner=row[7], lease_token=str(row[8]), lease_until=row[9].isoformat(),
        )

    def heartbeat(self, *, job_id: str, lease_token: str, lease_seconds: int = 120) -> str:
        if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int) or not 15 <= lease_seconds <= 3600:
            raise InvalidJob("lease_seconds must be an integer between 15 and 3600.")
        with self._connect(self.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE cherry_distributed_jobs
                    SET lease_until = NOW() + (%s * INTERVAL '1 second'), updated_at = NOW()
                    WHERE job_id = %s::uuid AND status = 'leased'
                      AND lease_token = %s::uuid AND lease_until > NOW()
                    RETURNING lease_until
                    """,
                    (lease_seconds, job_id, lease_token),
                )
                row = cur.fetchone()
        if not row:
            raise LeaseLost("The worker lease is no longer current; stop processing this job.")
        return row[0].isoformat()

    def acknowledge(self, *, job_id: str, lease_token: str, result: Mapping[str, Any] | None = None) -> None:
        result_json = self._json_payload(result or {})
        with self._connect(self.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE cherry_distributed_jobs
                    SET status = 'succeeded', result = %s::jsonb,
                        completed_at = NOW(), updated_at = NOW(),
                        lease_owner = NULL, lease_token = NULL, lease_until = NULL
                    WHERE job_id = %s::uuid AND status = 'leased'
                      AND lease_token = %s::uuid AND lease_until > NOW()
                    """,
                    (result_json, job_id, lease_token),
                )
                if cur.rowcount != 1:
                    raise LeaseLost("The worker lease is no longer current; result was not accepted.")

    def fail(
        self,
        *,
        job_id: str,
        lease_token: str,
        error: str,
        retry_delay_seconds: float | None = None,
    ) -> str:
        message = str(error or "worker failed").strip()[:2000] or "worker failed"
        if retry_delay_seconds is not None:
            if isinstance(retry_delay_seconds, bool) or not isinstance(retry_delay_seconds, (int, float)):
                raise InvalidJob("retry_delay_seconds must be a finite number.")
            if not 0 < float(retry_delay_seconds) <= 3600:
                raise InvalidJob("retry_delay_seconds must be greater than 0 and at most 3600.")
        with self._connect(self.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE cherry_distributed_jobs
                    SET status = CASE WHEN attempts >= max_attempts THEN 'dead' ELSE 'pending' END,
                        run_at = CASE WHEN attempts >= max_attempts THEN run_at
                                      ELSE NOW() + (LEAST(GREATEST(COALESCE(%s, POWER(2, attempts)), 1), 3600) * INTERVAL '1 second') END,
                        last_error = %s, updated_at = NOW(),
                        completed_at = CASE WHEN attempts >= max_attempts THEN NOW() ELSE NULL END,
                        lease_owner = NULL, lease_token = NULL, lease_until = NULL
                    WHERE job_id = %s::uuid AND status = 'leased'
                      AND lease_token = %s::uuid AND lease_until > NOW()
                    RETURNING status
                    """,
                    (max(1.0, min(float(retry_delay_seconds), 3600.0)) if retry_delay_seconds is not None else None,
                     message, job_id, lease_token),
                )
                row = cur.fetchone()
        if not row:
            raise LeaseLost("The worker lease is no longer current; failure was not recorded.")
        return str(row[0])

    def cancel(self, *, tenant_id: str, job_id: str) -> bool:
        with self._connect(self.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE cherry_distributed_jobs
                    SET status = 'cancelled', updated_at = NOW(), completed_at = NOW(),
                        lease_owner = NULL, lease_token = NULL, lease_until = NULL
                    WHERE tenant_id = %s AND job_id = %s::uuid
                      AND status = 'pending'
                    """,
                    (tenant_id, job_id),
                )
                return cur.rowcount == 1

    def stats(self, *, tenant_id: str) -> dict[str, int]:
        with self._connect(self.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT status, COUNT(*) FROM cherry_distributed_jobs
                    WHERE tenant_id = %s GROUP BY status
                    """,
                    (tenant_id,),
                )
                counts = {str(status): int(count) for status, count in cur.fetchall()}
        return {key: counts.get(key, 0) for key in ("pending", "leased", "succeeded", "dead", "cancelled")}

    @staticmethod
    def _row_dict(row: Any) -> dict[str, Any]:
        if not row:
            raise QueueError("The queue did not return the inserted job.")
        return {
            "job_id": str(row[0]), "tenant_id": row[1], "queue_name": row[2],
            "job_type": row[3], "status": row[4], "attempts": int(row[5]),
            "max_attempts": int(row[6]),
            "run_at": row[7].isoformat() if hasattr(row[7], "isoformat") else str(row[7]),
            "created_at": row[8].isoformat() if hasattr(row[8], "isoformat") else str(row[8]),
        }
