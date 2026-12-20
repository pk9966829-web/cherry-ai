from __future__ import annotations

import os
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from orchestration.contracts import TaskPackage
from orchestration.quotas import MissionQuotaExceededError, MissionQuotaPolicy
from orchestration.store import MissionStore
from orchestration.postgres_migration import migrate_sqlite_missions_to_postgres
from orchestration.postgres_store import PostgresMissionStore


@pytest.fixture()
def postgres_store(tmp_path):
    base_dsn = os.getenv("VOSI_TEST_POSTGRES_URL", "").strip()
    if not base_dsn:
        pytest.skip("Set VOSI_TEST_POSTGRES_URL to run PostgreSQL mission-store tests.")

    import psycopg
    from psycopg.conninfo import make_conninfo
    from psycopg import sql

    schema = "mission_store_test_" + uuid.uuid4().hex
    with psycopg.connect(base_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))

    scoped_dsn = make_conninfo(base_dsn, options=f"-c search_path={schema}")
    sqlite_path = tmp_path / "source-missions.db"
    MissionStore(sqlite_path)  # Create the authoritative Part 3 schema without test data.
    migrate_sqlite_missions_to_postgres(sqlite_path, scoped_dsn)

    try:
        yield PostgresMissionStore(scoped_dsn)
    finally:
        with psycopg.connect(base_dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def _package(package_id: str) -> TaskPackage:
    return TaskPackage(
        package_id=package_id,
        title="Research task",
        description="A bounded persistence integration test task.",
        specialist_role="researcher",
        estimated_tokens=100,
        estimated_cost_usd=0.01,
    )


def _create(store, account_id: str, policy: MissionQuotaPolicy, suffix: str):
    return store.create_mission(
        account_id=account_id,
        goal="Verify PostgreSQL mission persistence.",
        packages=[_package("pkg_" + suffix)],
        mission_id="msn_" + suffix,
        token_budget=100,
        cost_budget_usd=0.01,
        quota_policy=policy,
    )


def test_postgres_store_persists_full_mission_and_outbox(postgres_store):
    policy = MissionQuotaPolicy()
    mission = _create(postgres_store, "tenant-postgres-a", policy, uuid.uuid4().hex[:16])

    loaded = postgres_store.get_mission(mission["mission_id"], account_id="tenant-postgres-a")
    packages = postgres_store.list_packages(mission["mission_id"], account_id="tenant-postgres-a")
    events = postgres_store.list_pending_outbox_events()

    assert loaded["mission_id"] == mission["mission_id"]
    assert loaded["account_id"] == "tenant-postgres-a"
    assert len(packages) == 1
    assert packages[0]["package_id"].startswith("pkg_")
    assert any(event["mission_id"] == mission["mission_id"] for event in events)
    assert postgres_store.verify_audit_chain(
        mission["mission_id"], account_id="tenant-postgres-a"
    )["valid"] is True


def test_postgres_store_enforces_quota_in_same_transaction_under_concurrency(postgres_store):
    account_id = "tenant-race-" + uuid.uuid4().hex
    policy = MissionQuotaPolicy(
        max_active_missions=2,
        max_daily_missions=100,
        max_daily_token_budget=100_000,
        max_daily_cost_budget_usd=100.0,
    )

    def attempt(index: int) -> bool:
        suffix = uuid.uuid4().hex[:16]
        try:
            _create(postgres_store, account_id, policy, suffix)
            return True
        except MissionQuotaExceededError:
            return False

    with ThreadPoolExecutor(max_workers=10) as pool:
        admitted = list(pool.map(attempt, range(10)))

    assert sum(admitted) == 2
    assert len(postgres_store.list_missions(account_id=account_id, limit=50)) == 2


def test_postgres_store_keeps_tenant_isolation(postgres_store):
    policy = MissionQuotaPolicy(max_active_missions=1)
    first = _create(postgres_store, "tenant-isolated-a", policy, uuid.uuid4().hex[:16])
    second = _create(postgres_store, "tenant-isolated-b", policy, uuid.uuid4().hex[:16])

    assert first["mission_id"] != second["mission_id"]
    assert len(postgres_store.list_missions(account_id="tenant-isolated-a")) == 1
    assert len(postgres_store.list_missions(account_id="tenant-isolated-b")) == 1


def test_postgres_store_execution_guard_is_shared_across_connections(postgres_store):
    mission_id = "msn_guard_" + uuid.uuid4().hex[:16]
    account_id = "tenant-guard"
    with postgres_store.execution_guard(mission_id, account_id) as acquired:
        assert acquired is True
        with postgres_store.execution_guard(mission_id, account_id) as second:
            assert second is False

    with postgres_store.execution_guard(mission_id, account_id) as after_release:
        assert after_release is True


def test_postgres_store_serializes_competing_resource_claims(postgres_store):
    suffix = uuid.uuid4().hex[:16]
    mission = _create(postgres_store, "tenant-resource", MissionQuotaPolicy(), suffix)
    mission_id = mission["mission_id"]

    def claim(index: int) -> bool:
        return postgres_store.acquire_resource_locks(
            mission_id,
            "pkg_" + str(index),
            "worker_" + str(index),
            ["shared-browser-session"],
            lease_seconds=30,
        )

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(claim, range(10)))

    assert sum(results) == 1


def test_postgres_store_keeps_audit_hash_chain_under_concurrent_appends(postgres_store):
    suffix = uuid.uuid4().hex[:16]
    mission = _create(postgres_store, "tenant-audit", MissionQuotaPolicy(), suffix)
    mission_id = mission["mission_id"]

    def append(index: int) -> None:
        with postgres_store._connect() as conn:
            conn.execute("BEGIN")
            postgres_store._append_audit_locked(
                conn,
                mission_id=mission_id,
                event_type="concurrent_test_event",
                actor="test-worker-" + str(index),
                payload={"index": index},
            )
            conn.execute("COMMIT")

    with ThreadPoolExecutor(max_workers=12) as pool:
        list(pool.map(append, range(24)))

    integrity = postgres_store.verify_audit_chain(
        mission_id, account_id="tenant-audit"
    )
    assert integrity["valid"] is True
    assert integrity["event_count"] == 25
