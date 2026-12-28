"""Atomic PostgreSQL mission-quota admission for the Part 4.2 migration.

Call this helper inside the same PostgreSQL transaction that inserts the
mission row. A transaction-scoped advisory lock serializes admissions for one
account while allowing unrelated accounts to proceed independently.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence

from .contracts import OrchestrationError
from .quotas import MissionQuotaExceededError, MissionQuotaPolicy


def _window_start(now: str, hours: int) -> str:
    current = datetime.fromisoformat(now)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return (current.astimezone(timezone.utc) - timedelta(hours=hours)).isoformat()


def _row_values(row: Any) -> list[Any]:
    """Read tuple-row and dict-row cursor factories without changing query semantics."""
    if isinstance(row, Mapping):
        return list(row.values())
    return list(row)


def enforce_postgres_mission_quota(
    cursor: Any,
    *,
    account_id: str,
    now: str,
    token_budget: int,
    cost_budget_usd: float,
    policy: MissionQuotaPolicy,
    terminal_states: Sequence[str],
) -> dict[str, int | float]:
    """Lock one account's quota lane and validate its current reservations.

    The caller MUST insert the admitted mission before committing this same
    transaction. The advisory lock is released automatically on commit/rollback.
    """
    if not isinstance(account_id, str) or not account_id.strip() or len(account_id) > 128:
        raise OrchestrationError("Mission account_id is invalid.")
    if type(token_budget) is not int or token_budget < 1:
        raise OrchestrationError("Mission token_budget must be a positive integer.")
    if isinstance(cost_budget_usd, bool) or not isinstance(cost_budget_usd, (int, float)):
        raise OrchestrationError("Mission cost_budget_usd must be a finite non-negative number.")
    if not math.isfinite(cost_budget_usd) or cost_budget_usd < 0:
        raise OrchestrationError("Mission cost_budget_usd must be a finite non-negative number.")
    if not terminal_states or any(not isinstance(state, str) or not state for state in terminal_states):
        raise OrchestrationError("Mission terminal states are invalid.")

    # A hash collision only serializes unrelated tenants; it cannot weaken quotas.
    cursor.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (account_id,),
    )
    cursor.execute(
        """
        SELECT COUNT(*)
        FROM p3_missions
        WHERE account_id = %s AND state <> ALL(%s)
        """,
        (account_id, list(terminal_states)),
    )
    active = int(_row_values(cursor.fetchone())[0])
    if active >= policy.max_active_missions:
        raise MissionQuotaExceededError(
            "Active mission quota reached. Finish or cancel an existing mission before creating another."
        )

    since = _window_start(now, policy.window_hours)
    cursor.execute(
        """
        SELECT COUNT(*) AS mission_count,
               COALESCE(SUM(token_budget), 0) AS reserved_tokens,
               COALESCE(SUM(cost_budget_usd), 0.0) AS reserved_cost
        FROM p3_missions
        WHERE account_id = %s AND created_at >= %s
        """,
        (account_id, since),
    )
    row = _row_values(cursor.fetchone())
    mission_count, reserved_tokens, reserved_cost = int(row[0]), int(row[1]), float(row[2])
    if mission_count >= policy.max_daily_missions:
        raise MissionQuotaExceededError(
            "Rolling mission creation quota reached. Try again after the quota window."
        )
    if reserved_tokens + token_budget > policy.max_daily_token_budget:
        raise MissionQuotaExceededError("Rolling token reservation quota reached for this account.")
    if round(reserved_cost + float(cost_budget_usd), 6) > policy.max_daily_cost_budget_usd:
        raise MissionQuotaExceededError("Rolling cost reservation quota reached for this account.")

    return {
        "active_missions": active,
        "missions_in_window": mission_count,
        "reserved_token_budget": reserved_tokens,
        "reserved_cost_budget_usd": round(reserved_cost, 6),
    }
