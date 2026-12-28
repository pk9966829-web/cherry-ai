"""PostgreSQL runtime adapter for the complete Part 3 mission repository.

The repository deliberately reuses the well-tested MissionStore domain logic.
This adapter supplies PostgreSQL transactions/rows and swaps SQLite quota
admission for the transaction-scoped PostgreSQL advisory-lock implementation.
The schema must first be populated with the operator-run, verified migration.
"""
from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

import psycopg

from .contracts import OrchestrationError
from .postgres_mission_quota import enforce_postgres_mission_quota
from .store import MissionStore


_REQUIRED_TABLES = frozenset({
    "p3_missions",
    "p3_work_packages",
    "p3_checkpoints",
    "p3_artifacts",
    "p3_approvals",
    "p3_verifications",
    "p3_audit_events",
    "p3_outbox_events",
    "p3_resource_locks",
})


class _HybridRow(Mapping[str, Any]):
    """A mapping row that also preserves SQLite-style integer indexing."""

    def __init__(self, names: tuple[str, ...], values: tuple[Any, ...]) -> None:
        self._names = names
        self._values = values
        self._index = {name: index for index, name in enumerate(names)}

    def __getitem__(self, key: str | int) -> Any:
        if isinstance(key, int):
            return self._values[key]
        return self._values[self._index[key]]

    def __iter__(self) -> Iterator[str]:
        return iter(self._names)

    def __len__(self) -> int:
        return len(self._names)


class _CursorAdapter:
    def __init__(self, cursor: Any) -> None:
        self._cursor = cursor

    @property
    def rowcount(self) -> int:
        return self._cursor.rowcount

    def execute(self, statement: str, parameters: Any = ()) -> "_CursorAdapter":
        self._cursor.execute(statement, parameters)
        return self

    def _row(self, values: tuple[Any, ...] | None) -> _HybridRow | None:
        if values is None:
            return None
        names = tuple(column.name for column in (self._cursor.description or ()))
        return _HybridRow(names, tuple(values))

    def fetchone(self) -> _HybridRow | None:
        return self._row(self._cursor.fetchone())

    def fetchall(self) -> list[_HybridRow]:
        return [self._row(row) for row in self._cursor.fetchall()]


class _ConnectionAdapter:
    """Translate the small SQLite DB-API surface used by MissionStore."""

    def __init__(self, connection: Any) -> None:
        self._connection = connection
        self._explicit_transaction = False

    def _sql(self, statement: str) -> str:
        normalized = statement.strip()
        command = normalized.upper()
        if command == "BEGIN IMMEDIATE":
            self._explicit_transaction = True
            return "BEGIN"
        if command == "BEGIN":
            self._explicit_transaction = True
        elif command in {"COMMIT", "ROLLBACK"}:
            self._explicit_transaction = False
        # Serialize read/modify/write decisions on the row being transitioned.
        # SQLite BEGIN IMMEDIATE serialized all writers; PostgreSQL uses row locks
        # so unrelated missions/accounts can continue concurrently.
        upper = normalized.upper()
        if self._explicit_transaction and upper.startswith("SELECT ") and " FOR UPDATE" not in upper:
            guarded_tables = (
                "FROM P3_MISSIONS ",
                "FROM P3_WORK_PACKAGES ",
                "FROM P3_APPROVALS ",
            )
            if any(table in upper for table in guarded_tables) and (
                "SELECT * " in upper or upper.startswith("SELECT STATUS ")
            ):
                normalized = normalized.rstrip().rstrip(";") + " FOR UPDATE"
        # MissionStore SQL contains no question marks inside SQL string literals.
        return normalized.replace("?", "%s")

    def cursor(self) -> _CursorAdapter:
        return _CursorAdapter(self._connection.cursor())

    def execute(self, statement: str, parameters: Any = ()) -> _CursorAdapter:
        cursor = self._connection.cursor()
        cursor.execute(self._sql(statement), parameters)
        return _CursorAdapter(cursor)


class PostgresMissionStore(MissionStore):
    """Drop-in PostgreSQL implementation of the complete MissionStore interface.

    Set VOSI_ORCHESTRATION_STORE=postgres and
    VOSI_ORCHESTRATION_POSTGRES_DSN (or VOSI_DISTRIBUTED_DATABASE_URL).
    Run the SQLite-to-PostgreSQL migration and verify its report before enabling
    this backend. The SQLite source remains untouched and can be used for rollback.
    """

    backend_name = "postgres"

    def __init__(self, dsn: str) -> None:
        if not isinstance(dsn, str) or not dsn.strip() or len(dsn) > 4096:
            raise OrchestrationError("A valid PostgreSQL mission-store DSN is required.")
        self.dsn = dsn.strip()
        self._lock = __import__("threading").RLock()
        self._validate_schema()

    @contextmanager
    def _connect(self):
        # psycopg's connection context commits on success and rolls back on error.
        with psycopg.connect(self.dsn) as connection:
            yield _ConnectionAdapter(connection)

    def _validate_schema(self) -> None:
        try:
            with self._connect() as conn:
                for table in sorted(_REQUIRED_TABLES):
                    row = conn.execute("SELECT to_regclass(%s)", (table,)).fetchone()
                    if row is None or row[0] is None:
                        raise OrchestrationError(
                            "PostgreSQL mission schema is incomplete. Run the verified "
                            "SQLite-to-PostgreSQL migration before selecting this backend."
                        )
                required_columns = {
                    "p3_missions": {"mission_id", "account_id", "goal", "state", "token_budget", "cost_budget_usd"},
                    "p3_work_packages": {"mission_id", "package_id", "account_id", "state", "lease_token"},
                    "p3_audit_events": {"seq", "event_id", "prev_hash", "event_hash"},
                    "p3_outbox_events": {"event_id", "account_id", "mission_id", "payload_json"},
                }
                for table, expected in required_columns.items():
                    rows = conn.execute(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = current_schema() AND table_name = %s",
                        (table,),
                    ).fetchall()
                    actual = {row[0] for row in rows}
                    if not expected.issubset(actual):
                        raise OrchestrationError(
                            f"PostgreSQL mission schema is incompatible: {table} is missing required columns."
                        )
        except OrchestrationError:
            raise
        except Exception as exc:
            raise OrchestrationError(
                "Could not validate the PostgreSQL mission schema or connect to the configured database."
            ) from exc

    @contextmanager
    def execution_guard(self, mission_id: str, account_id: str):
        """Hold a cross-process session lock for one mission's active execution."""
        lock_key = f"cherry-mission-run:{account_id}:{mission_id}"
        with psycopg.connect(self.dsn, autocommit=True) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_try_advisory_lock(hashtextextended(%s, 0))",
                    (lock_key,),
                )
                acquired = bool(cursor.fetchone()[0])
            if not acquired:
                yield False
                return
            try:
                yield True
            finally:
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT pg_advisory_unlock(hashtextextended(%s, 0))",
                        (lock_key,),
                    )

    def _lock_audit_chain(self, conn, mission_id: str) -> None:
        """Serialize audit appends per mission so the hash chain cannot fork."""
        conn.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            ("cherry-audit:" + mission_id,),
        ).fetchone()

    def _lock_resource_keys(self, conn, mission_id: str, resources) -> None:
        """Serialize competing claims for each resource without a global lock."""
        for resource in sorted(set(resources)):
            conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (f"cherry-resource:{mission_id}:{resource}",),
            ).fetchone()

    def _enforce_quota(
        self, conn, *, account_id, now, token_budget, cost_budget_usd, policy, terminal_states
    ):
        """Serialize quota admission and mission insertion in one PG transaction."""
        return enforce_postgres_mission_quota(
            conn.cursor(),
            account_id=account_id,
            now=now,
            token_budget=token_budget,
            cost_budget_usd=cost_budget_usd,
            policy=policy,
            terminal_states=terminal_states,
        )
