"""PostgreSQL migration safety tests; executed by the PostgreSQL 16 CI service."""
from __future__ import annotations

import os
import sqlite3

import psycopg
from psycopg import sql
import pytest

from orchestration.contracts import TaskPackage
from orchestration.postgres_migration import MissionMigrationError, migrate_sqlite_missions_to_postgres
from orchestration.distributed_queue import PostgresJobQueue
from orchestration.outbox_dispatcher import dispatch_pending_outbox
from orchestration.store import MissionStore


@pytest.fixture()
def postgres_dsn():
    value = os.getenv("VOSI_TEST_POSTGRES_URL", "").strip()
    if not value:
        pytest.skip("Set VOSI_TEST_POSTGRES_URL to run PostgreSQL migration tests.")
    return value


@pytest.fixture(autouse=True)
def clean_postgres_part3_tables(postgres_dsn):
    with psycopg.connect(postgres_dsn) as pg:
        with pg.cursor() as cur:
            cur.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname=current_schema() AND tablename LIKE 'p3_%'"
            )
            names = [row[0] for row in cur.fetchall()]
            for name in names:
                cur.execute(sql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(sql.Identifier(name)))


def _source_database(path):
    store = MissionStore(path)
    mission = store.create_mission(
        account_id="migration-test-account",
        goal="Preserve mission state during migration",
        packages=[
            TaskPackage(
                package_id="migration-package",
                title="Migration package",
                description="A package with an approval checkpoint",
                specialist_role="writer",
                requires_approval=True,
                approval_action_summary="Approve the migration test package",
            )
        ],
    )
    assert store.verify_audit_chain(mission["mission_id"], account_id="migration-test-account")["valid"]
    return mission


def test_migration_is_idempotent_and_preserves_all_part3_rows(tmp_path, postgres_dsn):
    sqlite_path = tmp_path / "part3-source.db"
    mission = _source_database(sqlite_path)
    with sqlite3.connect(sqlite_path) as source:
        source_counts = {
            name: source.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
            for (name,) in source.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name GLOB 'p3_*'"
            ).fetchall()
        }

    first = migrate_sqlite_missions_to_postgres(sqlite_path, postgres_dsn)
    second = migrate_sqlite_missions_to_postgres(sqlite_path, postgres_dsn)
    assert first["success"] and second["success"]
    assert first["tables"] == source_counts
    assert second["tables"] == source_counts
    assert first["sqlite_unchanged"] is True

    with psycopg.connect(postgres_dsn) as pg:
        with pg.cursor() as cur:
            cur.execute(
                "SELECT account_id, goal FROM p3_missions WHERE mission_id = %s",
                (mission["mission_id"],),
            )
            assert cur.fetchone() == ("migration-test-account", "Preserve mission state during migration")
            cur.execute("SELECT COUNT(*) FROM p3_approvals WHERE mission_id = %s", (mission["mission_id"],))
            assert cur.fetchone()[0] == 1
            cur.execute("SELECT COUNT(*) FROM p3_audit_events WHERE mission_id = %s", (mission["mission_id"],))
            assert cur.fetchone()[0] >= 1
            cur.execute(
                "SELECT COUNT(*) FROM pg_indexes WHERE tablename='p3_audit_events' "
                "AND indexdef ILIKE '%UNIQUE%' AND indexdef ILIKE '%event_id%'"
            )
            assert cur.fetchone()[0] == 1


def test_migration_dry_run_rolls_back_target_schema_and_rows(tmp_path, postgres_dsn):
    sqlite_path = tmp_path / "part3-dry-run.db"
    _source_database(sqlite_path)
    result = migrate_sqlite_missions_to_postgres(sqlite_path, postgres_dsn, dry_run=True)
    assert result["success"] is True
    assert result["dry_run"] is True
    with psycopg.connect(postgres_dsn) as pg:
        with pg.cursor() as cur:
            cur.execute("SELECT to_regclass('public.p3_missions')")
            assert cur.fetchone()[0] is None


def test_conflicting_target_row_aborts_without_overwriting_it(tmp_path, postgres_dsn):
    sqlite_path = tmp_path / "part3-conflict.db"
    mission = _source_database(sqlite_path)
    migrate_sqlite_missions_to_postgres(sqlite_path, postgres_dsn)
    with psycopg.connect(postgres_dsn) as pg:
        with pg.cursor() as cur:
            cur.execute(
                "UPDATE p3_missions SET goal='target-owned conflicting value' WHERE mission_id=%s",
                (mission["mission_id"],),
            )
    with pytest.raises(MissionMigrationError, match="Target conflict"):
        migrate_sqlite_missions_to_postgres(sqlite_path, postgres_dsn)
    with psycopg.connect(postgres_dsn) as pg:
        with pg.cursor() as cur:
            cur.execute("SELECT goal FROM p3_missions WHERE mission_id=%s", (mission["mission_id"],))
            assert cur.fetchone()[0] == "target-owned conflicting value"



def test_transactional_outbox_dispatch_is_idempotent_after_publish_crash(tmp_path, postgres_dsn):
    sqlite_path = tmp_path / "part3-outbox.db"
    mission = _source_database(sqlite_path)
    store = MissionStore(sqlite_path)
    events = store.list_pending_outbox_events()
    assert len(events) == 1
    event = events[0]
    assert event["mission_id"] == mission["mission_id"]
    assert event["payload"]["account_id"] == "migration-test-account"
    assert event["payload"]["execution_requested"] is False

    queue = PostgresJobQueue(postgres_dsn)
    queue.initialize()
    # Simulate a process crash after queue commit but before the SQLite receipt update.
    first = queue.enqueue(
        tenant_id=event["account_id"],
        queue_name="missions",
        job_type=event["event_type"],
        payload=event["payload"],
        idempotency_key=event["event_id"],
        max_attempts=10,
    )
    result = dispatch_pending_outbox(store, queue)
    assert result == {"examined": 1, "published": 1, "failed": 0}
    assert store.list_pending_outbox_events() == []

    with psycopg.connect(postgres_dsn) as pg:
        with pg.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*), MIN(job_id::text) FROM cherry_distributed_jobs "
                "WHERE tenant_id=%s AND queue_name='missions' AND idempotency_key=%s",
                (event["account_id"], event["event_id"]),
            )
            count, job_id = cur.fetchone()
    assert count == 1
    assert job_id == first["job_id"]


def test_failed_outbox_dispatch_remains_pending_for_retry(tmp_path, postgres_dsn):
    sqlite_path = tmp_path / "part3-outbox-retry.db"
    _source_database(sqlite_path)
    store = MissionStore(sqlite_path)

    class FailingQueue:
        def enqueue(self, **_kwargs):
            raise RuntimeError("temporary queue outage")

    result = dispatch_pending_outbox(store, FailingQueue())
    assert result == {"examined": 1, "published": 0, "failed": 1}
    assert store.list_pending_outbox_events() == []
    with sqlite3.connect(sqlite_path) as source:
        row = source.execute(
            "SELECT attempts, last_error, next_attempt_at FROM p3_outbox_events"
        ).fetchone()
        assert row[0] == 1
        assert "temporary queue outage" in row[1]
        assert row[2] is not None
        source.execute("UPDATE p3_outbox_events SET next_attempt_at='2000-01-01T00:00:00+00:00'")
    class SuccessfulQueue:
        def enqueue(self, **_kwargs):
            return {"job_id": "job-after-retry"}
    retried = dispatch_pending_outbox(store, SuccessfulQueue())
    assert retried == {"examined": 1, "published": 1, "failed": 0}
    assert store.list_pending_outbox_events() == []



def test_incompatible_existing_target_schema_is_rejected(tmp_path, postgres_dsn):
    sqlite_path = tmp_path / "part3-schema-mismatch.db"
    _source_database(sqlite_path)
    with psycopg.connect(postgres_dsn) as pg:
        with pg.cursor() as cur:
            cur.execute("CREATE TABLE p3_missions (mission_id TEXT PRIMARY KEY)")
    with pytest.raises(MissionMigrationError, match="Target schema mismatch"):
        migrate_sqlite_missions_to_postgres(sqlite_path, postgres_dsn)
    with psycopg.connect(postgres_dsn) as pg:
        with pg.cursor() as cur:
            cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name='p3_missions'")
            assert [row[0] for row in cur.fetchall()] == ["mission_id"]
            cur.execute("SELECT to_regclass('public.p3_outbox_events')")
            assert cur.fetchone()[0] is None
