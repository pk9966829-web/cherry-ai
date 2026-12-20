"""Account-scoped, configurable mission admission quotas for CHERRY AI."""
from __future__ import annotations
import math
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from .contracts import OrchestrationError

class MissionQuotaExceededError(OrchestrationError):
    """A tenant exhausted its rolling mission/resource reservation."""

@dataclass(frozen=True)
class MissionQuotaPolicy:
    max_active_missions: int = 3
    max_daily_missions: int = 30
    max_daily_token_budget: int = 2_000_000
    max_daily_cost_budget_usd: float = 50.0
    window_hours: int = 24

    def __post_init__(self):
        for name in ("max_active_missions", "max_daily_missions", "max_daily_token_budget", "window_hours"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer.")
        if isinstance(self.max_daily_cost_budget_usd, bool) or not isinstance(self.max_daily_cost_budget_usd, (int, float)):
            raise ValueError("max_daily_cost_budget_usd must be a finite positive number.")
        if not math.isfinite(self.max_daily_cost_budget_usd) or self.max_daily_cost_budget_usd <= 0:
            raise ValueError("max_daily_cost_budget_usd must be a finite positive number.")

    @classmethod
    def from_env(cls):
        def integer(name, default):
            try:
                value = int(os.getenv(name, str(default)).strip())
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{name} must be a positive integer.") from exc
            if value < 1:
                raise ValueError(f"{name} must be a positive integer.")
            return value
        try:
            cost = float(os.getenv("VOSI_ORCHESTRATION_DAILY_COST_USD", "50.0").strip())
        except (TypeError, ValueError) as exc:
            raise ValueError("VOSI_ORCHESTRATION_DAILY_COST_USD must be a finite positive number.") from exc
        return cls(
            max_active_missions=integer("VOSI_ORCHESTRATION_MAX_ACTIVE_MISSIONS", 3),
            max_daily_missions=integer("VOSI_ORCHESTRATION_MAX_DAILY_MISSIONS", 30),
            max_daily_token_budget=integer("VOSI_ORCHESTRATION_DAILY_TOKEN_BUDGET", 2_000_000),
            max_daily_cost_budget_usd=cost,
            window_hours=integer("VOSI_ORCHESTRATION_QUOTA_WINDOW_HOURS", 24),
        )

    def public_dict(self):
        return {
            "max_active_missions": self.max_active_missions,
            "max_daily_missions": self.max_daily_missions,
            "max_daily_token_budget": self.max_daily_token_budget,
            "max_daily_cost_budget_usd": self.max_daily_cost_budget_usd,
            "window_hours": self.window_hours,
        }

def _window_start(now, hours):
    current = datetime.fromisoformat(now)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return (current.astimezone(timezone.utc) - timedelta(hours=hours)).isoformat()

def enforce_mission_quota(conn: sqlite3.Connection, *, account_id, now, token_budget, cost_budget_usd, policy, terminal_states):
    # Reject malformed reservations before they can reduce account usage.
    if type(token_budget) is not int or token_budget < 1:
        raise OrchestrationError("Mission token_budget must be a positive integer.")
    if isinstance(cost_budget_usd, bool) or not isinstance(cost_budget_usd, (int, float)):
        raise OrchestrationError("Mission cost_budget_usd must be a finite non-negative number.")
    if not math.isfinite(cost_budget_usd) or cost_budget_usd < 0:
        raise OrchestrationError("Mission cost_budget_usd must be a finite non-negative number.")
    marks = ",".join("?" for _ in terminal_states)
    active = conn.execute(
        f"SELECT COUNT(*) FROM p3_missions WHERE account_id = ? AND state NOT IN ({marks})",
        (account_id, *terminal_states),
    ).fetchone()[0]
    if active >= policy.max_active_missions:
        raise MissionQuotaExceededError("Active mission quota reached. Finish or cancel an existing mission before creating another.")
    since = _window_start(now, policy.window_hours)
    row = conn.execute(
        """SELECT COUNT(*) AS mission_count, COALESCE(SUM(token_budget), 0) AS reserved_tokens,
                  COALESCE(SUM(cost_budget_usd), 0.0) AS reserved_cost
           FROM p3_missions WHERE account_id = ? AND created_at >= ?""",
        (account_id, since),
    ).fetchone()
    if row["mission_count"] >= policy.max_daily_missions:
        raise MissionQuotaExceededError("Rolling mission creation quota reached. Try again after the quota window.")
    if int(row["reserved_tokens"]) + token_budget > policy.max_daily_token_budget:
        raise MissionQuotaExceededError("Rolling token reservation quota reached for this account.")
    if round(float(row["reserved_cost"]) + cost_budget_usd, 6) > policy.max_daily_cost_budget_usd:
        raise MissionQuotaExceededError("Rolling cost reservation quota reached for this account.")

def read_account_usage(conn: sqlite3.Connection, *, account_id, now, policy, terminal_states):
    marks = ",".join("?" for _ in terminal_states)
    active = conn.execute(
        f"SELECT COUNT(*) FROM p3_missions WHERE account_id = ? AND state NOT IN ({marks})",
        (account_id, *terminal_states),
    ).fetchone()[0]
    row = conn.execute(
        """SELECT COUNT(*) AS mission_count, COALESCE(SUM(token_budget), 0) AS reserved_tokens,
                  COALESCE(SUM(cost_budget_usd), 0.0) AS reserved_cost,
                  COALESCE(SUM(tokens_used), 0) AS tokens_used, COALESCE(SUM(cost_usd), 0.0) AS cost_used
           FROM p3_missions WHERE account_id = ? AND created_at >= ?""",
        (account_id, _window_start(now, policy.window_hours)),
    ).fetchone()
    return {
        "active_missions": int(active), "missions_in_window": int(row["mission_count"]),
        "reserved_token_budget": int(row["reserved_tokens"]),
        "reserved_cost_budget_usd": round(float(row["reserved_cost"]), 6),
        "tokens_used": int(row["tokens_used"]), "cost_used_usd": round(float(row["cost_used"]), 6),
        "window_hours": policy.window_hours,
    }
