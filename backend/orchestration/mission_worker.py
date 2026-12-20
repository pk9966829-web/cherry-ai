"""Trusted PostgreSQL worker handler for explicit CHERRY AI mission-run requests.

Plan-created outbox events are acknowledged as notifications only. Actual
execution requires a signed mission.run_requested envelope minted by the
authenticated orchestration API and remains subject to the existing approval,
capability and verification gates in MissionOrchestrator.
"""
from __future__ import annotations

import os
from typing import Any

from .contracts import MissionState, OrchestrationError, TERMINAL_MISSION_STATES
from .distributed_queue import JobLease
from .mission_run_authority import verify_mission_run_request
from .postgres_store import PostgresMissionStore


def handle_mission_job(lease: JobLease) -> dict[str, Any]:
    """Handle one durable mission queue lease; never infer authority from type alone."""
    payload = lease.payload if isinstance(lease.payload, dict) else {}

    if lease.job_type == "mission.created":
        if payload.get("execution_requested") is False:
            return {"status": "notification_only", "execution_started": False}
        raise OrchestrationError("mission.created is not an execution-authority event.")

    if lease.job_type != "mission.run_requested":
        raise OrchestrationError("Unsupported mission queue job type.")

    request = verify_mission_run_request(payload)
    account_id = request["account_id"]
    mission_id = request["mission_id"]
    if lease.tenant_id != account_id:
        raise OrchestrationError("Queue tenant does not match the signed mission account.")

    dsn = os.getenv("VOSI_ORCHESTRATION_POSTGRES_DSN", "").strip() or os.getenv(
        "VOSI_DISTRIBUTED_DATABASE_URL", ""
    ).strip()
    if not dsn:
        raise RuntimeError("PostgreSQL mission worker requires VOSI_ORCHESTRATION_POSTGRES_DSN or VOSI_DISTRIBUTED_DATABASE_URL.")

    store = PostgresMissionStore(dsn)
    mission = store.get_mission(mission_id, account_id=account_id)
    if mission["state"] in TERMINAL_MISSION_STATES:
        return {"status": "already_terminal", "mission_id": mission_id, "state": mission["state"]}
    if int(mission["version"]) < int(request["mission_version"]):
        raise OrchestrationError("Signed mission version is newer than the persisted mission.")

    # Construct trusted provider workers only inside the worker process. They
    # generate bounded specialist outputs; they do not gain computer-use authority.
    from .allocator import IntelligentAllocator
    from .orchestrator import MissionOrchestrator
    from .provider_workers import build_provider_workers
    from .registry import create_default_registry

    registry = create_default_registry()
    providers, provider_worker = build_provider_workers(registry)
    if provider_worker is None:
        raise RuntimeError("No provider worker is configured on this mission worker.")

    orchestrator = MissionOrchestrator(
        store=store,
        registry=registry,
        allocator=IntelligentAllocator(providers=providers),
        default_handler=provider_worker,
    )

    with store.execution_guard(mission_id, account_id) as acquired:
        if not acquired:
            # Another worker owns the mission execution lock. A duplicate run
            # request is safely acknowledged; the lock owner remains responsible.
            return {"status": "already_running", "mission_id": mission_id}
        current = store.get_mission(mission_id, account_id=account_id)
        if current["state"] in TERMINAL_MISSION_STATES:
            return {"status": "already_terminal", "mission_id": mission_id, "state": current["state"]}
        if current["state"] == MissionState.RUNNING.value:
            # The prior lease owner disappeared; recover durable package leases
            # before resuming, so stale results cannot be accepted.
            orchestrator.recover_mission(
                mission_id,
                account_id=account_id,
                force_recover_all_running=True,
            )
        result = orchestrator.run_mission(
            mission_id,
            account_id=account_id,
            max_concurrency_override=request["max_concurrency_override"],
        )
        return {
            "status": "finished",
            "mission_id": mission_id,
            "state": result.get("state"),
            "request_id": request["request_id"],
        }
