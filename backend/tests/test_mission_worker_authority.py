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


def test_authenticated_api_enqueues_signed_background_run(monkeypatch):
    import orchestration_api as api
    import orchestration.distributed_queue as distributed_queue

    captured = {}
    secret = SECRET

    class FakeStore:
        backend_name = "postgres"
        dsn = "postgresql://test-only"

        def get_mission(self, mission_id, *, account_id):
            assert mission_id == "msn_test"
            assert account_id == "tenant-a"
            return {"mission_id": mission_id, "account_id": account_id, "state": "planned", "version": 7}

    class FakeOrchestrator:
        def get_mission_snapshot(self, mission_id, *, account_id):
            return {"mission_id": mission_id, "account_id": account_id, "state": "planned"}

    class FakeQueue:
        def __init__(self, dsn):
            assert dsn == "postgresql://test-only"

        def enqueue(self, **kwargs):
            captured.update(kwargs)
            return {"job_id": "job_signed_run", "status": "pending"}

    monkeypatch.setenv("VOSI_AGENT_TOKEN", "service-token")
    monkeypatch.setenv("VOSI_ORCHESTRATION_ASYNC_EXECUTION", "true")
    monkeypatch.setenv("VOSI_MISSION_RUN_SIGNING_KEY", secret)
    monkeypatch.setattr(api, "store", FakeStore())
    monkeypatch.setattr(api, "orchestrator", FakeOrchestrator())
    monkeypatch.setattr(api, "_require_account", lambda account_id, token=None: account_id)
    monkeypatch.setattr(distributed_queue, "PostgresJobQueue", FakeQueue)

    response = api.run_mission(
        "msn_test",
        request=None,
        authorization="Bearer service-token",
        x_cherry_account_id="tenant-a",
        x_vosi_account_token=None,
    )

    assert response["success"] is True
    assert response["queued"] is True
    assert captured["tenant_id"] == "tenant-a"
    assert captured["job_type"] == "mission.run_requested"
    assert captured["payload"]["execution_requested"] is True
    verified = verify_mission_run_request(captured["payload"], secret=secret)
    assert verified["mission_version"] == 7


def test_signed_worker_job_invokes_existing_orchestrator(monkeypatch):
    from contextlib import contextmanager
    import orchestration.mission_worker as mission_worker
    import orchestration.orchestrator as orchestrator_module
    import orchestration.provider_workers as provider_workers

    class FakeStore:
        dsn = "postgresql://test-only"

        def __init__(self, dsn):
            assert dsn == self.dsn

        def get_mission(self, mission_id, *, account_id):
            return {"mission_id": mission_id, "account_id": account_id, "state": "planned", "version": 1}

        @contextmanager
        def execution_guard(self, mission_id, account_id):
            yield True

    class FakeOrchestrator:
        def __init__(self, **kwargs):
            self.recovered = False

        def run_mission(self, mission_id, *, account_id, max_concurrency_override=None):
            return {"mission_id": mission_id, "state": "completed"}

        def recover_mission(self, *args, **kwargs):
            self.recovered = True

    monkeypatch.setenv("VOSI_MISSION_RUN_SIGNING_KEY", SECRET)
    monkeypatch.setenv("VOSI_DISTRIBUTED_DATABASE_URL", "postgresql://test-only")
    monkeypatch.setattr(mission_worker, "PostgresMissionStore", FakeStore)
    monkeypatch.setattr(provider_workers, "build_provider_workers", lambda registry: ([], lambda *args: None))
    monkeypatch.setattr(orchestrator_module, "MissionOrchestrator", FakeOrchestrator)

    lease = _lease("mission.run_requested", "tenant-a", _signed("tenant-a"))
    result = handle_mission_job(lease)

    assert result["status"] == "finished"
    assert result["mission_id"] == "msn_test"
    assert result["state"] == "completed"
