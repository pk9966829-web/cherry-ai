from __future__ import annotations

import os
import shutil
import uuid

import pytest

from orchestration.contracts import TaskPackage
from orchestration.postgres_backup import (
    PostgresBackupError,
    backup_postgres_database,
    restore_postgres_backup,
    verify_postgres_backup,
)
from orchestration.postgres_migration import migrate_sqlite_missions_to_postgres
from orchestration.postgres_store import PostgresMissionStore
from orchestration.store import MissionStore


def test_postgres_backup_restore_round_trip(tmp_path):
    base_dsn = os.getenv("VOSI_TEST_POSTGRES_URL", "").strip()
    if not base_dsn:
        pytest.skip("Set VOSI_TEST_POSTGRES_URL to run PostgreSQL backup/restore tests.")
    if not shutil.which("pg_dump") or not shutil.which("pg_restore"):
        pytest.skip("PostgreSQL client utilities are required for backup/restore validation.")

    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    schema = "backup_restore_" + uuid.uuid4().hex[:16]
    target_database = "cherry_restore_" + uuid.uuid4().hex[:12]
    archive = tmp_path / "cherry-missions.dump"
    source_dsn = make_conninfo(base_dsn, options=f"-c search_path={schema}")

    with psycopg.connect(base_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))

    sqlite_path = tmp_path / "backup-source.sqlite"
    MissionStore(sqlite_path)
    migrate_sqlite_missions_to_postgres(sqlite_path, source_dsn)
    source_store = PostgresMissionStore(source_dsn)
    mission = source_store.create_mission(
        account_id="tenant-backup",
        goal="Verify full PostgreSQL backup and restore.",
        packages=[
            TaskPackage(
                package_id="pkg_backup",
                title="Backup verification",
                description="Ensure mission records survive backup and restore.",
                specialist_role="researcher",
                estimated_tokens=100,
                estimated_cost_usd=0.01,
            )
        ],
        mission_id="msn_backup_" + uuid.uuid4().hex[:12],
        token_budget=100,
        cost_budget_usd=0.01,
    )

    target_created = False
    try:
        backup = backup_postgres_database(base_dsn, archive)
        assert backup["success"] is True
        assert archive.stat().st_mode & 0o777 == 0o600
        assert (tmp_path / "cherry-missions.dump.manifest.json").stat().st_mode & 0o777 == 0o600
        verified = verify_postgres_backup(archive)
        assert verified["valid"] is True
        assert verified["sha256"] == backup["sha256"]

        with psycopg.connect(base_dsn, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(target_database)))
        target_created = True
        target_dsn = make_conninfo(
            base_dsn,
            dbname=target_database,
            options=f"-c search_path={schema}",
        )
        with psycopg.connect(target_dsn) as conn:
            conn.execute("CREATE TABLE public.restore_guard (id INTEGER PRIMARY KEY)")
        with pytest.raises(PostgresBackupError, match="not empty"):
            restore_postgres_backup(archive, target_dsn)
        with psycopg.connect(target_dsn) as conn:
            conn.execute("DROP TABLE public.restore_guard")
        restored = restore_postgres_backup(archive, target_dsn)
        assert restored["success"] is True
        assert restored["missions_restored"] >= 1
        assert restored["audit_events_restored"] >= 1

        restored_store = PostgresMissionStore(target_dsn)
        loaded = restored_store.get_mission(
            mission["mission_id"], account_id="tenant-backup"
        )
        assert loaded["goal"] == "Verify full PostgreSQL backup and restore."
        assert restored_store.verify_audit_chain(
            mission["mission_id"], account_id="tenant-backup"
        )["valid"] is True
    finally:
        if target_created:
            with psycopg.connect(base_dsn, autocommit=True) as conn:
                conn.execute(
                    sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(target_database))
                )
        with psycopg.connect(base_dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))
