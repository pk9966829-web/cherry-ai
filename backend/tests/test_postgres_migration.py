"""PostgreSQL migration safety tests; executed by the PostgreSQL 16 CI service."""
from __future__ import annotations

import os
import sqlite3

import psycopg
import pytest

from orchestration.contracts import TaskPackage
from orchestration.postgres_migration import MissionMigrationError, migrate_sqlite_missions_to_postgres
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
                "SELECT tablename FROM pg_tables WHERE schemaname=current_schema() AND tablename LIKE 'p3\\_%' ESCAPE '\\\\'"
            )
            names = [row[0] for row in cur.fetchall()]
            for name in names:
                cur.execute(psycopg.sql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(psycopg.sql.Identifier(name)))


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
