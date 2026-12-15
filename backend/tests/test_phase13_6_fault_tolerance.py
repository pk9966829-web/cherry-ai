import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

import database
import pairing_api
import cloud_worker
import companion_brain
from agent_runtime import AgentRuntime


def test_sqlite_connection_uses_bounded_busy_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "busy-timeout.sqlite3")
    with database.get_connection() as connection:
        assert connection.execute("PRAGMA busy_timeout").fetchone()[0] == 10_000


def test_smtp_timeout_is_bounded_and_failure_message_does_not_leak_credentials(monkeypatch):
    monkeypatch.setenv("VOSI_SMTP_HOST", "smtp.example.invalid")
    monkeypatch.setenv("VOSI_SMTP_PORT", "587")
    monkeypatch.setenv("VOSI_SMTP_USERNAME", "mail-user")
    monkeypatch.setenv("VOSI_SMTP_PASSWORD", "mail-secret-value")
    monkeypatch.setenv("VOSI_SMTP_FROM", "no-reply@example.invalid")
    calls = []

    def fail_smtp(host, port, timeout):
        calls.append((host, port, timeout))
        raise TimeoutError("mail-secret-value")

    monkeypatch.setattr(pairing_api.smtplib, "SMTP", fail_smtp)
    with pytest.raises(HTTPException) as error:
        pairing_api._send_approval_email(
            "owner@example.invalid",
            "Android phone",
            "https://api.example.invalid/approve",
        )

    assert calls == [("smtp.example.invalid", 587, 15)]
    assert error.value.status_code == 502
    assert "mail-secret-value" not in error.value.detail



def test_provider_candidates_keep_distinct_credentials_and_ignore_invalid_chain(monkeypatch):
    monkeypatch.setenv("VOSI_PROVIDER_CHAIN", "primary,duplicate,missing")
    monkeypatch.setenv("VOSI_PRIMARY_API_KEY", "primary-secret")
    monkeypatch.setenv("VOSI_PRIMARY_BASE_URL", "https://provider.example/v1/")
    monkeypatch.setenv("VOSI_PRIMARY_MODEL", "model-a")
    monkeypatch.setenv("VOSI_DUPLICATE_API_KEY", "duplicate-secret")
    monkeypatch.setenv("VOSI_DUPLICATE_BASE_URL", "https://provider.example/v1")
    monkeypatch.setenv("VOSI_DUPLICATE_MODEL", "model-a")
    monkeypatch.setenv("OPENAI_API_KEY", "default-secret")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://provider.example/v1")
    monkeypatch.setenv("VOSI_MODEL", "model-a")

    providers = companion_brain._provider_candidates()

    # Different credentials remain available as failover candidates even when
    # they share an endpoint and model; exact duplicate credentials are deduped.
    assert [provider["name"] for provider in providers] == ["primary", "duplicate", "default"]
    assert [provider["api_key"] for provider in providers] == [
        "primary-secret", "duplicate-secret", "default-secret",
    ]
    assert all(provider["model"] == "model-a" for provider in providers)


def _seed_expired_cloud_claim(tmp_path, monkeypatch, capability, arguments):
    runtime = AgentRuntime(tmp_path / "agent.sqlite3")
    monkeypatch.setattr(cloud_worker, "runtime", runtime)
    task = runtime.create_task(
        goal="Recover expired worker task",
        owner_user_id="account-a",
        steps=[{
            "step_id": "step-1",
            "capability": capability,
            "target_platform": "browser" if capability == "browser.search_products" else "desktop",
            "title": "Previously claimed action",
            "arguments": arguments,
            "depends_on": [],
            "expected_outcome": "A bounded result is recorded",
        }],
    )
    old_claim = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    with runtime._connect() as db:
        db.execute("UPDATE agent_tasks SET state = 'running' WHERE task_id = ?", (task["task_id"],))
        db.execute(
            """UPDATE agent_steps SET state = 'running', claimed_by = ?,
               claimed_at = ? WHERE task_id = ? AND step_id = 'step-1'""",
            ("cloud-worker:primary", old_claim, task["task_id"]),
        )
    return runtime, task["task_id"]


def test_expired_low_risk_reversible_claim_is_requeued_for_same_account(tmp_path, monkeypatch):
    runtime, task_id = _seed_expired_cloud_claim(
        tmp_path, monkeypatch, "browser.search_products", {"query": "weatherproof backpack"}
    )

    recovered = cloud_worker._recover_expired_safe_claims(30, user_id="account-a")

    assert recovered == 1
    with runtime._connect() as db:
        task = db.execute("SELECT state FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone()
        step = db.execute(
            "SELECT state, claimed_by, claimed_at FROM agent_steps WHERE task_id = ? AND step_id = 'step-1'",
            (task_id,),
        ).fetchone()
    assert task["state"] == "ready"
    assert step["state"] == "pending"
    assert step["claimed_by"] is None
    assert step["claimed_at"] is None


def test_expired_approval_gated_claim_is_held_for_reconciliation(tmp_path, monkeypatch):
    runtime, task_id = _seed_expired_cloud_claim(
        tmp_path, monkeypatch, "device.ui.click_named_element", {"name": "Submit"}
    )

    recovered = cloud_worker._recover_expired_safe_claims(30, user_id="account-a")

    assert recovered == 0
    with runtime._connect() as db:
        task = db.execute("SELECT state FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone()
        step = db.execute(
            "SELECT state, claimed_by FROM agent_steps WHERE task_id = ? AND step_id = 'step-1'",
            (task_id,),
        ).fetchone()
    assert task["state"] == "running"
    assert step["state"] == "running"
    assert step["claimed_by"] == "cloud-worker:primary"


def test_expired_claim_recovery_does_not_cross_account_boundary(tmp_path, monkeypatch):
    runtime, task_id = _seed_expired_cloud_claim(
        tmp_path, monkeypatch, "browser.search_products", {"query": "weatherproof backpack"}
    )

    recovered = cloud_worker._recover_expired_safe_claims(30, user_id="account-b")

    assert recovered == 0
    with runtime._connect() as db:
        task = db.execute("SELECT state FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone()
        step = db.execute(
            "SELECT state FROM agent_steps WHERE task_id = ? AND step_id = 'step-1'",
            (task_id,),
        ).fetchone()
    assert task["state"] == "running"
    assert step["state"] == "running"
