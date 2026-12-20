from __future__ import annotations

from types import SimpleNamespace

import pytest

from orchestration.contracts import OrchestrationError
from orchestration.distributed_queue import JobLease
from orchestration.mission_run_authority import (
    sign_mission_run_request,
    verify_mission_run_request,
)
from orchestration.mission_worker import handle_mission_job


SECRET = "test-only-mission-run-signing-key-32-bytes"


def _lease(job_type: str, tenant_id: str, payload: dict) -> JobLease:
    return JobLease(
        job_id="job_test",
        tenant_id=tenant_id,
        queue_name="missions",
        job_type=job_type,
        payload=payload,
        attempt=1,
        max_attempts=5,
        lease_owner="test-worker",
        lease_token="lease-token",
        lease_until="2026-12-20T12:00:00+00:00",
    )


def _signed(account_id: str = "tenant-a") -> dict:
    return sign_mission_run_request(
        account_id=account_id,
        mission_id="msn_test",
        mission_version=1,
        request_id="run_test",
        max_concurrency_override=3,
        secret=SECRET,
    )


def test_signed_run_request_round_trips():
    payload = _signed()
    verified = verify_mission_run_request(payload, secret=SECRET)
    assert verified["execution_requested"] is True
    assert verified["action"] == "mission.run_requested"
    assert verified["account_id"] == "tenant-a"
    assert verified["max_concurrency_override"] == 3


def test_signed_run_request_rejects_tampering():
    payload = _signed()
    payload["mission_id"] = "msn_other"
    with pytest.raises(OrchestrationError, match="signature is invalid"):
        verify_mission_run_request(payload, secret=SECRET)


def test_signed_run_request_requires_long_secret(monkeypatch):
    monkeypatch.delenv("VOSI_MISSION_RUN_SIGNING_KEY", raising=False)
    with pytest.raises(OrchestrationError, match="at least 32 characters"):
        sign_mission_run_request(
            account_id="tenant-a",
            mission_id="msn_test",
            mission_version=1,
            request_id="run_test",
        )


def test_plan_created_event_never_executes_a_mission():
    lease = _lease(
        "mission.created",
        "tenant-a",
        {"account_id": "tenant-a", "mission_id": "msn_test", "execution_requested": False},
    )
    result = handle_mission_job(lease)
    assert result == {"status": "notification_only", "execution_started": False}


def test_plan_created_event_cannot_claim_execution_authority():
    lease = _lease(
        "mission.created",
        "tenant-a",
        {"account_id": "tenant-a", "mission_id": "msn_test", "execution_requested": True},
    )
    with pytest.raises(OrchestrationError, match="not an execution-authority event"):
        handle_mission_job(lease)


def test_worker_rejects_queue_tenant_mismatch_before_database_access(monkeypatch):
    monkeypatch.setenv("VOSI_MISSION_RUN_SIGNING_KEY", SECRET)
    payload = _signed("tenant-a")
    lease = _lease("mission.run_requested", "tenant-b", payload)
    with pytest.raises(OrchestrationError, match="tenant does not match"):
        handle_mission_job(lease)


def test_signed_run_request_expires_after_authority_window():
    payload = sign_mission_run_request(
        account_id="tenant-a",
        mission_id="msn_test",
        mission_version=1,
        request_id="run_old",
        secret=SECRET,
        issued_at="2020-01-01T00:00:00+00:00",
    )
    with pytest.raises(OrchestrationError, match="has expired"):
        verify_mission_run_request(payload, secret=SECRET)
