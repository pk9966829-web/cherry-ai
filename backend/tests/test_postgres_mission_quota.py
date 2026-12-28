from __future__ import annotations

import os
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from orchestration.contracts import OrchestrationError, TERMINAL_MISSION_STATES
from orchestration.quotas import MissionQuotaExceededError, MissionQuotaPolicy
from orchestration.postgres_mission_quota import enforce_postgres_mission_quota


@pytest.fixture()
def pg_target():
    value = os.getenv("VOSI_TEST_POSTGRES_URL", "").strip()
    if not value:
        pytest.skip("Set VOSI_TEST_POSTGRES_URL to run PostgreSQL mission quota tests.")
    import psycopg
    from psycopg import sql

    schema = "quota_test_" + uuid.uuid4().hex
    with psycopg.connect(value) as conn:
        with conn.cursor() as cur:
            cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    options = f"-c search_path={schema}"
    with psycopg.connect(value, options=options) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE p3_missions (
                    mission_id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL,
                    state TEXT NOT NULL,
                    token_budget BIGINT NOT NULL,
                    cost_budget_usd DOUBLE PRECISION NOT NULL,
                    created_at TEXT NOT NULL,
                    tokens_used BIGINT NOT NULL DEFAULT 0,
                    cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0
                )
                """
            )
    try:
        yield value, options
    finally:
        with psycopg.connect(value) as conn:
            with conn.cursor() as cur:
                cur.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def _admit(target, account, policy, *, tokens=100, cost=1.0):
    import psycopg

    dsn, options = target
    now = "2026-12-20T12:00:00+00:00"
    with psycopg.connect(dsn, options=options) as conn:
        with conn.cursor() as cur:
            usage = enforce_postgres_mission_quota(
                cur,
                account_id=account,
                now=now,
                token_budget=tokens,
                cost_budget_usd=cost,
                policy=policy,
                terminal_states=tuple(TERMINAL_MISSION_STATES),
            )
            cur.execute(
                """
                INSERT INTO p3_missions
                  (mission_id, account_id, state, token_budget, cost_budget_usd, created_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (f"msn_{uuid.uuid4().hex}", account, "planned", tokens, cost, now),
            )
            return usage


def test_postgres_quota_admission_is_account_scoped(pg_target):
    policy = MissionQuotaPolicy(max_active_missions=1, max_daily_missions=10)
    _admit(pg_target, "quota-account-a", policy)
    _admit(pg_target, "quota-account-b", policy)
    with pytest.raises(MissionQuotaExceededError):
        _admit(pg_target, "quota-account-a", policy)


def test_postgres_quota_serializes_concurrent_admissions(pg_target):
    policy = MissionQuotaPolicy(max_active_missions=3, max_daily_missions=100)
    account = "quota-race-" + uuid.uuid4().hex

    def attempt(_):
        try:
            _admit(pg_target, account, policy)
            return True
        except MissionQuotaExceededError:
            return False

    with ThreadPoolExecutor(max_workers=12) as pool:
        admitted = list(pool.map(attempt, range(12)))

    assert sum(admitted) == 3


def test_postgres_quota_enforces_rolling_token_and_cost_reservations(pg_target):
    token_policy = MissionQuotaPolicy(
        max_active_missions=10, max_daily_missions=10, max_daily_token_budget=150
    )
    account = "quota-token-" + uuid.uuid4().hex
    _admit(pg_target, account, token_policy, tokens=100)
    with pytest.raises(MissionQuotaExceededError):
        _admit(pg_target, account, token_policy, tokens=60)

    cost_policy = MissionQuotaPolicy(
        max_active_missions=10, max_daily_missions=10, max_daily_cost_budget_usd=1.5
    )
    cost_account = "quota-cost-" + uuid.uuid4().hex
    _admit(pg_target, cost_account, cost_policy, cost=1.0)
    with pytest.raises(MissionQuotaExceededError):
        _admit(pg_target, cost_account, cost_policy, cost=0.6)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"token_budget": True, "cost_budget_usd": 1.0},
        {"token_budget": 0, "cost_budget_usd": 1.0},
        {"token_budget": 10, "cost_budget_usd": float("nan")},
        {"token_budget": 10, "cost_budget_usd": -1.0},
    ],
)
def test_postgres_quota_rejects_invalid_reservations(pg_target, kwargs):
    import psycopg

    dsn, options = pg_target
    with psycopg.connect(dsn, options=options) as conn:
        with conn.cursor() as cur:
            with pytest.raises(OrchestrationError):
                enforce_postgres_mission_quota(
                    cur,
                    account_id="quota-invalid",
                    now="2026-12-20T12:00:00+00:00",
                    policy=MissionQuotaPolicy(),
                    terminal_states=tuple(TERMINAL_MISSION_STATES),
                    **kwargs,
                )
