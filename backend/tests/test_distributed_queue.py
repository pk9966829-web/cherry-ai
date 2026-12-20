from __future__ import annotations

import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from orchestration.distributed_queue import InvalidJob, LeaseLost, PostgresJobQueue


@pytest.fixture()
def queue():
    dsn = os.getenv("VOSI_TEST_POSTGRES_URL", "").strip()
    if not dsn:
        pytest.skip("Set VOSI_TEST_POSTGRES_URL to run PostgreSQL queue integration tests.")
    instance = PostgresJobQueue(dsn)
    instance.initialize()
    return instance


@pytest.fixture()
def queue_name():
    return "test_" + uuid.uuid4().hex[:16]


def test_enqueue_claim_ack_and_tenant_scoped_stats(queue, queue_name):
    tenant = "test-" + uuid.uuid4().hex
    job = queue.enqueue(
        tenant_id=tenant, queue_name=queue_name, job_type="mission.execute",
        payload={"mission_id": "mission-123"}, idempotency_key="mission-123",
    )
    lease = queue.claim(queue_name=queue_name, worker_id="worker-a", lease_seconds=30)
    assert lease is not None
    assert lease.job_id == job["job_id"]
    assert lease.tenant_id == tenant
    assert lease.payload == {"mission_id": "mission-123"}
    assert lease.attempt == 1
    queue.heartbeat(job_id=lease.job_id, lease_token=lease.lease_token, lease_seconds=30)
    queue.acknowledge(job_id=lease.job_id, lease_token=lease.lease_token, result={"verified": True})
    assert queue.stats(tenant_id=tenant) == {
        "pending": 0, "leased": 0, "succeeded": 1, "dead": 0, "cancelled": 0,
    }


def test_idempotency_key_prevents_duplicate_jobs(queue, queue_name):
    tenant = "test-" + uuid.uuid4().hex
    first = queue.enqueue(
        tenant_id=tenant, queue_name=queue_name, job_type="mission.execute",
        payload={"mission_id": "m1"}, idempotency_key="same-key",
    )
    second = queue.enqueue(
        tenant_id=tenant, queue_name=queue_name, job_type="mission.execute",
        payload={"mission_id": "m1"}, idempotency_key="same-key",
    )
    assert first["job_id"] == second["job_id"]


def test_stale_lease_cannot_acknowledge_or_heartbeat(queue, queue_name):
    tenant = "test-" + uuid.uuid4().hex
    job = queue.enqueue(tenant_id=tenant, queue_name=queue_name, job_type="mission.execute", payload={})
    lease = queue.claim(queue_name=queue_name, worker_id="worker-a", lease_seconds=30)
    assert lease is not None and lease.job_id == job["job_id"]
    with pytest.raises(LeaseLost):
        queue.acknowledge(job_id=lease.job_id, lease_token=str(uuid.uuid4()), result={})
    with pytest.raises(LeaseLost):
        queue.heartbeat(job_id=lease.job_id, lease_token=str(uuid.uuid4()), lease_seconds=30)


def test_failure_requeues_with_bounded_attempts(queue, queue_name):
    tenant = "test-" + uuid.uuid4().hex
    job = queue.enqueue(
        tenant_id=tenant, queue_name=queue_name, job_type="mission.execute",
        payload={}, max_attempts=1,
    )
    lease = queue.claim(queue_name=queue_name, worker_id="worker-a", lease_seconds=30)
    assert lease is not None and lease.job_id == job["job_id"]
    assert queue.fail(job_id=lease.job_id, lease_token=lease.lease_token, error="provider unavailable") == "dead"
    assert queue.stats(tenant_id=tenant)["dead"] == 1


def test_concurrent_workers_never_receive_same_job(queue, queue_name):
    tenant = "test-" + uuid.uuid4().hex
    for index in range(24):
        queue.enqueue(
            tenant_id=tenant, queue_name=queue_name, job_type="mission.execute",
            payload={"index": index}, idempotency_key=f"mission-{index}",
        )

    lock = threading.Lock()
    claimed: list[str] = []

    def claim_many(worker_index: int) -> None:
        for _ in range(6):
            lease = queue.claim(queue_name=queue_name, worker_id=f"worker-{worker_index}", lease_seconds=60)
            if lease:
                with lock:
                    claimed.append(lease.job_id)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(claim_many, range(4)))

    assert len(claimed) == 24
    assert len(set(claimed)) == 24


@pytest.mark.parametrize("payload", [{"bad": float("nan")}, {"bad": object()}])
def test_invalid_json_payload_fails_closed(queue, queue_name, payload):
    with pytest.raises(InvalidJob):
        queue.enqueue(tenant_id="test-account", queue_name=queue_name, job_type="mission.execute", payload=payload)


def test_idempotency_key_reuse_with_different_payload_is_rejected(queue, queue_name):
    tenant = "test-" + uuid.uuid4().hex
    queue.enqueue(
        tenant_id=tenant, queue_name=queue_name, job_type="mission.execute",
        payload={"mission_id": "m1"}, idempotency_key="stable-key",
    )
    with pytest.raises(InvalidJob):
        queue.enqueue(
            tenant_id=tenant, queue_name=queue_name, job_type="mission.execute",
            payload={"mission_id": "m2"}, idempotency_key="stable-key",
        )


def test_cancellation_only_cancels_unclaimed_pending_jobs(queue, queue_name):
    tenant = "test-" + uuid.uuid4().hex
    pending = queue.enqueue(
        tenant_id=tenant, queue_name=queue_name, job_type="mission.execute", payload={},
    )
    assert queue.cancel(tenant_id=tenant, job_id=pending["job_id"]) is True

    leased = queue.enqueue(
        tenant_id=tenant, queue_name=queue_name, job_type="mission.execute", payload={},
    )
    lease = queue.claim(queue_name=queue_name, worker_id="worker-a", lease_seconds=30)
    assert lease is not None and lease.job_id == leased["job_id"]
    assert queue.cancel(tenant_id=tenant, job_id=leased["job_id"]) is False


def test_retry_is_scheduled_and_attempt_budget_is_enforced(queue, queue_name):
    tenant = "test-" + uuid.uuid4().hex
    job = queue.enqueue(
        tenant_id=tenant, queue_name=queue_name, job_type="mission.execute",
        payload={}, max_attempts=2,
    )
    first = queue.claim(queue_name=queue_name, worker_id="worker-a", lease_seconds=30)
    assert first is not None and first.job_id == job["job_id"]
    assert queue.fail(job_id=first.job_id, lease_token=first.lease_token, error="temporary failure") == "pending"
    # The retry is delayed by bounded exponential backoff and is not immediately claimable.
    assert queue.claim(queue_name=queue_name, worker_id="worker-b", lease_seconds=30) is None
    assert queue.stats(tenant_id=tenant)["pending"] == 1
