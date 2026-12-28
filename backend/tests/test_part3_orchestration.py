"""Comprehensive regression & concurrency tests for CHERRY AI Part 3."""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import orchestration_api
import identity_api
from orchestration import (
    IntelligentAllocator,
    MissionState,
    Part1RoutingAdapter,
    ProviderCandidate,
    SpecialistProfile,
    TaskPackage,
    TaskResult,
    TaskState,
    VerificationStatus,
    create_default_registry,
    validate_dag,
)
from orchestration.contracts import OrchestrationError, PermissionDeniedError
from orchestration.orchestrator import MissionOrchestrator
from orchestration.scheduler import ProviderRateLimiter
from orchestration.store import MissionStore
from orchestration.verifier import QualityVerifier
from orchestration.provider_workers import build_provider_workers
from orchestration.workflows import build_workflow_packages, list_workflows


def _make_orchestrator(tmp_path: Path, handler=None, providers=(), rate_limiter=None) -> tuple[MissionOrchestrator, MissionStore]:
    store = MissionStore(tmp_path / "part3_test.db")
    registry = create_default_registry()
    allocator = IntelligentAllocator(providers=providers)
    orch = MissionOrchestrator(
        store=store,
        registry=registry,
        allocator=allocator,
        rate_limiter=rate_limiter,
        default_handler=handler,
    )
    return orch, store


def test_seven_core_specialists_and_dynamic_registration():
    registry = create_default_registry()
    roles = {p.role for p in registry.list_profiles()}
    assert {
        "researcher",
        "software_engineer",
        "coder_tester",
        "data_analyst",
        "writer",
        "productivity",
        "device_operator",
    }.issubset(roles)

    # Register a new custom specialist dynamically without changing orchestrator code.
    custom = SpecialistProfile(
        role="security_auditor",
        display_name="Security Auditor",
        description="Reviews diffs and configs for vulnerabilities.",
        responsibilities=("Audit security boundaries",),
        allowed_tools=("repo.read", "artifact.read", "artifact.write"),
        default_task_category="analysis",
        verification_policy="consistency",
    )
    registry.register(custom)
    assert registry.has_role("security_auditor")


def test_permission_enforcement_blocks_disallowed_tools(tmp_path: Path):
    orch, _store = _make_orchestrator(tmp_path)
    pkg = TaskPackage(
        package_id="bad_tool",
        title="Attempt unauthorized patch",
        description="Writer should not be able to run tests or patch repos.",
        specialist_role="writer",
        required_tools=("repo.patch", "tests.run"),
    )
    with pytest.raises(PermissionDeniedError):
        orch.create_mission(account_id="acct_1", goal="Test permissions", packages=[pkg])


def test_dag_cycle_and_unknown_dependency_rejected():
    a = TaskPackage(package_id="a", title="A", description="A", specialist_role="researcher", depends_on=("b",))
    b = TaskPackage(package_id="b", title="B", description="B", specialist_role="researcher", depends_on=("a",))
    with pytest.raises(OrchestrationError, match="cycle"):
        validate_dag([a, b])

    c = TaskPackage(package_id="c", title="C", description="C", specialist_role="researcher", depends_on=("missing",))
    with pytest.raises(OrchestrationError, match="unknown"):
        validate_dag([c])


def test_real_seven_worker_parallel_execution_and_speedup(tmp_path: Path):
    """Proves 7 independent specialists truly execute simultaneously."""
    barrier = threading.Barrier(7, timeout=5.0)
    active_lock = threading.Lock()
    active_count = 0
    observed_peak = 0

    def parallel_handler(pkg: dict[str, Any], ctx: dict[str, Any], alloc) -> TaskResult:
        nonlocal active_count, observed_peak
        with active_lock:
            active_count += 1
            observed_peak = max(observed_peak, active_count)
        try:
            # All 7 workers must arrive simultaneously to pass the barrier.
            barrier.wait()
            time.sleep(0.35)
        finally:
            with active_lock:
                active_count -= 1

        pid = pkg["package_id"]
        role = pkg["specialist_role"]
        return TaskResult(
            package_id=pid,
            worker_id=f"w-{pid}",
            specialist_role=role,
            status="completed",
            summary=f"Completed unique work for {pid}",
            deliverables={pkg["expected_deliverables"][0]: f"artifact-{pid}"},
            sources=[{"url": f"https://example.org/{pid}", "topic": pid, "stance": "supported"}] if role == "researcher" else [],
            test_evidence={"passed": 5, "failed": 0, "exit_code": 0} if role == "coder_tester" else None,
            proposed_actions=[{"capability": "device.app.launch", "app": "notepad"}] if role == "device_operator" else [],
            tokens_used=500,
            cost_usd=0.01,
        )

    providers = [
        ProviderCandidate(name="p_fast", model="m1", tasks=("all",), modalities=("text", "vision"), reasoning_tier="high", max_concurrent=8),
    ]
    orch, _store = _make_orchestrator(tmp_path, handler=parallel_handler, providers=providers)
    # Use 7 distinct specialist roles so each max_concurrent allows all 7 in parallel.
    packages = [
        TaskPackage(package_id="p1", title="Research", description="R", specialist_role="researcher", verification_policy="research"),
        TaskPackage(package_id="p2", title="Design", description="D", specialist_role="software_engineer"),
        TaskPackage(package_id="p3", title="Code", description="C", specialist_role="coder_tester", verification_policy="coding"),
        TaskPackage(package_id="p4", title="Analyze", description="A", specialist_role="data_analyst"),
        TaskPackage(package_id="p5", title="Write", description="W", specialist_role="writer"),
        TaskPackage(package_id="p6", title="Plan", description="P", specialist_role="productivity"),
        TaskPackage(package_id="p7", title="Device", description="DV", specialist_role="device_operator", verification_policy="device"),
    ]
    mission = orch.create_mission(account_id="acct_1", goal="7-worker parallel test", packages=packages, max_concurrency=7)
    snap = orch.run_mission(mission["mission_id"], account_id="acct_1")

    assert snap["state"] == MissionState.COMPLETED.value
    assert snap["verified_count"] == 7
    assert observed_peak == 7
    assert snap["metrics"]["peak_concurrency"] == 7
    assert snap["metrics"]["speedup_factor"] > 1.5


def test_dependency_ordering_and_upstream_failure_blocking(tmp_path: Path):
    order: list[str] = []
    lock = threading.Lock()

    def handler(pkg: dict[str, Any], ctx: dict[str, Any], alloc) -> TaskResult:
        pid = pkg["package_id"]
        with lock:
            order.append(pid)
        if pid == "step_fail":
            return TaskResult(
                package_id=pid, worker_id="w1", specialist_role=pkg["specialist_role"],
                status="failed", summary="Intentional failure", error_code="fatal_error", retryable=False,
            )
        return TaskResult(
            package_id=pid, worker_id="w1", specialist_role=pkg["specialist_role"],
            status="completed", summary=f"Done {pid}", deliverables={"summary": f"out-{pid}"},
        )

    orch, _store = _make_orchestrator(tmp_path, handler=handler)
    packages = [
        TaskPackage(package_id="root", title="Root", description="First", specialist_role="software_engineer"),
        TaskPackage(package_id="step_ok", title="OK Branch", description="Second", specialist_role="writer", depends_on=("root",)),
        TaskPackage(package_id="step_fail", title="Fail Branch", description="Fail", specialist_role="data_analyst", depends_on=("root",)),
        TaskPackage(package_id="downstream", title="Blocked", description="Should block", specialist_role="productivity", depends_on=("step_fail",)),
    ]
    mission = orch.create_mission(account_id="acct_1", goal="DAG ordering", packages=packages)
    snap = orch.run_mission(mission["mission_id"], account_id="acct_1")

    assert order[0] == "root"
    assert "downstream" not in order
    states = {p["package_id"]: p["state"] for p in snap["packages"]}
    assert states["root"] == TaskState.COMPLETED.value
    assert states["step_ok"] == TaskState.COMPLETED.value
    assert states["step_fail"] == TaskState.FAILED.value
    assert states["downstream"] == TaskState.BLOCKED.value
    assert snap["state"] == MissionState.FAILED.value


def test_transient_retry_and_provider_reassignment(tmp_path: Path):
    attempts: list[str | None] = []

    def handler(pkg: dict[str, Any], ctx: dict[str, Any], alloc) -> TaskResult:
        attempts.append(alloc.selected_provider)
        if len(attempts) == 1:
            return TaskResult(
                package_id=pkg["package_id"], worker_id="w1", specialist_role=pkg["specialist_role"],
                status="failed", summary="Rate limited", error_code="rate_limited", retryable=True,
            )
        return TaskResult(
            package_id=pkg["package_id"], worker_id="w2", specialist_role=pkg["specialist_role"],
            status="completed", summary="Succeeded on fallback provider",
            deliverables={"summary": "ok"}, provider_used=alloc.selected_provider or "",
        )

    providers = [
        ProviderCandidate(name="primary", model="m1", tasks=("all",), priority=10),
        ProviderCandidate(name="backup", model="m2", tasks=("all",), priority=5),
    ]
    orch, _store = _make_orchestrator(tmp_path, handler=handler, providers=providers)
    pkg = TaskPackage(package_id="retry_task", title="Retry", description="Test failover", specialist_role="writer", max_attempts=2)
    mission = orch.create_mission(account_id="acct_1", goal="Provider failover", packages=[pkg])
    snap = orch.run_mission(mission["mission_id"], account_id="acct_1", retry_backoff_base=0.005)

    assert snap["state"] == MissionState.COMPLETED.value
    assert attempts == ["primary", "backup"]
    assert snap["metrics"]["total_retries"] == 1
    assert snap["metrics"]["reassignments"] == 1


def test_restart_recovery_idempotent_vs_non_idempotent(tmp_path: Path):
    orch, store = _make_orchestrator(tmp_path)
    packages = [
        TaskPackage(package_id="idem_pkg", title="Idempotent", description="Safe retry", specialist_role="researcher", idempotent=True, max_attempts=3),
        TaskPackage(package_id="non_idem_pkg", title="Non-idempotent", description="No replay", specialist_role="device_operator", idempotent=False, max_attempts=3),
    ]
    mission = orch.create_mission(account_id="acct_1", goal="Crash recovery", packages=packages)
    mid = mission["mission_id"]

    # Simulate both packages running when server crashes.
    assert store.claim_package(mid, "idem_pkg", account_id="acct_1", worker_id="dead-1") is not None
    assert store.claim_package(mid, "non_idem_pkg", account_id="acct_1", worker_id="dead-2") is not None

    recovery = orch.recover_mission(mid, account_id="acct_1", force_recover_all_running=True)
    assert recovery["recovery"] == {"requeued": 1, "failed_unknown": 1}

    pkgs = {p["package_id"]: p for p in store.list_packages(mid, account_id="acct_1")}
    assert pkgs["idem_pkg"]["state"] == TaskState.READY.value
    assert pkgs["non_idem_pkg"]["state"] == TaskState.FAILED.value
    assert pkgs["non_idem_pkg"]["error_code"] == "outcome_unknown"


def test_duplicate_dedup_key_prevention(tmp_path: Path):
    _orch, store = _make_orchestrator(tmp_path)
    packages = [
        TaskPackage(package_id="p1", title="First", description="A", specialist_role="writer", dedup_key="same-job"),
        TaskPackage(package_id="p2", title="Duplicate", description="B", specialist_role="writer", dedup_key="same-job"),
    ]
    mission = store.create_mission(account_id="acct_1", goal="Dedup", packages=packages)
    stored = store.list_packages(mission["mission_id"], account_id="acct_1")
    assert len(stored) == 1
    assert stored[0]["package_id"] == "p1"


def test_resource_lock_prevents_concurrent_repo_conflict(tmp_path: Path):
    lock = threading.Lock()
    in_critical = 0
    max_in_critical = 0

    def handler(pkg: dict[str, Any], ctx: dict[str, Any], alloc) -> TaskResult:
        nonlocal in_critical, max_in_critical
        with lock:
            in_critical += 1
            max_in_critical = max(max_in_critical, in_critical)
        try:
            time.sleep(0.06)
        finally:
            with lock:
                in_critical -= 1
        return TaskResult(
            package_id=pkg["package_id"], worker_id="w", specialist_role=pkg["specialist_role"],
            status="completed", summary=f"Patched {pkg['package_id']}",
            test_evidence={"passed": 2, "failed": 0, "exit_code": 0},
        )

    orch, _store = _make_orchestrator(tmp_path, handler=handler)
    packages = [
        TaskPackage(package_id="edit_1", title="Edit 1", description="Same file", specialist_role="coder_tester", resource_locks=("repo:shared.py",)),
        TaskPackage(package_id="edit_2", title="Edit 2", description="Same file", specialist_role="coder_tester", resource_locks=("repo:shared.py",)),
    ]
    mission = orch.create_mission(account_id="acct_1", goal="Safe locks", packages=packages, max_concurrency=2)
    snap = orch.run_mission(mission["mission_id"], account_id="acct_1")

    assert snap["state"] == MissionState.COMPLETED.value
    assert max_in_critical == 1


def test_human_approval_checkpoint_digest_and_execution(tmp_path: Path):
    def handler(pkg: dict[str, Any], ctx: dict[str, Any], alloc) -> TaskResult:
        return TaskResult(
            package_id=pkg["package_id"], worker_id="w", specialist_role=pkg["specialist_role"],
            status="completed", summary="Prepared safe proposal",
            proposed_actions=[{"capability": "device.app.launch"}],
        )

    orch, store = _make_orchestrator(tmp_path, handler=handler)
    pkg = TaskPackage(
        package_id="dev_step",
        title="Device action",
        description="Needs approval",
        specialist_role="device_operator",
        requires_approval=True,
        approval_action_summary="Approve device launch proposal",
    )
    mission = orch.create_mission(account_id="acct_1", goal="Approval flow", packages=[pkg])
    mid = mission["mission_id"]

    # First run stops at awaiting_approval.
    snap1 = orch.run_mission(mid, account_id="acct_1")
    assert snap1["state"] == MissionState.AWAITING_APPROVAL.value
    assert len(snap1["pending_approvals"]) == 1
    apr = snap1["pending_approvals"][0]

    # Wrong digest fails closed.
    with pytest.raises(PermissionDeniedError):
        store.decide_approval(mid, apr["approval_id"], account_id="acct_1", decision="approved", confirmation_digest="0" * 64, decided_by="acct_1")

    # Exact digest approves and allows completion.
    store.decide_approval(
        mid, apr["approval_id"], account_id="acct_1", decision="approved",
        confirmation_digest=apr["confirmation_digest"], decided_by="acct_1",
    )
    snap2 = orch.run_mission(mid, account_id="acct_1")
    assert snap2["state"] == MissionState.COMPLETED.value
    assert snap2["verified_count"] == 1


def test_independent_verification_research_coding_and_conflicts():
    verifier = QualityVerifier()
    # Unsafe/localhost research URL rejected.
    bad_research = verifier.verify(
        mission_id="m1",
        package={"package_id": "r1", "verification_policy": "research", "expected_deliverables": ["notes"]},
        result={
            "summary": "Found local info",
            "deliverables": {"notes": "abc"},
            "sources": [{"url": "http://127.0.0.1/secret"}],
            "execution_authority": "none",
            "proposed_actions_untrusted": True,
        },
    )
    assert bad_research.status == VerificationStatus.UNVERIFIED.value
    assert bad_research.escalate is True

    # Coding without failing tests fails verification.
    bad_code = verifier.verify(
        mission_id="m1",
        package={"package_id": "c1", "verification_policy": "coding", "expected_deliverables": ["summary"]},
        result={
            "summary": "Patch applied",
            "test_evidence": {"passed": 3, "failed": 1, "exit_code": 1},
            "execution_authority": "none",
            "proposed_actions_untrusted": True,
        },
    )
    assert bad_code.status == VerificationStatus.FAILED.value

    # Cross-worker deliverable conflict detected.
    conflict = verifier.verify(
        mission_id="m1",
        package={"package_id": "w2", "verification_policy": "consistency", "expected_deliverables": ["recommendation"]},
        result={
            "summary": "Worker 2 recommends B",
            "deliverables": {"recommendation": "Option B"},
            "execution_authority": "none",
            "proposed_actions_untrusted": True,
        },
        existing_packages=[{
            "package_id": "w1",
            "result": {"summary": "Worker 1 recommends A", "deliverables": {"recommendation": "Option A"}},
        }],
    )
    assert conflict.status == VerificationStatus.CONFLICT.value
    assert conflict.escalate is True


def test_rate_limiter_backpressure_and_cancellation(tmp_path: Path):
    limiter = ProviderRateLimiter(requests_per_window=2, window_seconds=0.2)
    assert limiter.try_acquire("p1")[0] is True
    assert limiter.try_acquire("p1")[0] is True
    allowed, retry_after = limiter.try_acquire("p1")
    assert allowed is False
    assert retry_after > 0

    orch, _store = _make_orchestrator(tmp_path)
    mission = orch.create_mission(
        account_id="acct_1",
        goal="Cancel test",
        packages=[TaskPackage(package_id="c1", title="C1", description="Wait", specialist_role="writer")],
    )
    cancelled = orch.cancel_mission(mission["mission_id"], account_id="acct_1")
    assert cancelled["state"] == MissionState.CANCELLED.value


def test_audit_chain_integrity_and_account_isolation(tmp_path: Path):
    orch, store = _make_orchestrator(tmp_path)
    mission = orch.create_mission(
        account_id="acct_owner",
        goal="Isolated mission",
        packages=[TaskPackage(package_id="iso1", title="Iso", description="Iso", specialist_role="writer")],
    )
    mid = mission["mission_id"]

    # Another account cannot read or cancel.
    with pytest.raises(OrchestrationError, match="not found"):
        store.get_mission(mid, account_id="acct_other")
    with pytest.raises(OrchestrationError, match="not found"):
        orch.cancel_mission(mid, account_id="acct_other")

    integrity = store.verify_audit_chain(mid, account_id="acct_owner")
    assert integrity["valid"] is True
    assert integrity["event_count"] >= 1


def test_workflow_templates_and_part1_seam(tmp_path: Path):
    workflows = list_workflows()
    assert len(workflows) == 4
    for wf in workflows:
        pkgs = build_workflow_packages(wf["name"], f"Run {wf['name']}", {"modules": ["a", "b", "c"]})
        order = validate_dag(pkgs)
        assert len(order) == len(pkgs)

    # Custom Part 1 routing adapter seam.
    called = []
    def fake_classify(text: str) -> dict[str, Any]:
        called.append(text)
        return {"category": "coding", "complexity_score": 6, "reasoning_tier": "high", "latency_tier": "fast", "modalities": ["text"]}

    adapter = Part1RoutingAdapter(classify_fn=fake_classify)
    allocator = IntelligentAllocator(
        providers=[
            ProviderCandidate(name="cheap", model="fast-small", tasks=("general",), reasoning_tier="low", latency_tier="fast", priority=1),
            ProviderCandidate(name="strong_coder", model="pro-code", tasks=("coding",), reasoning_tier="high", latency_tier="fast", priority=5),
        ],
        part1_adapter=adapter,
    )
    reg = create_default_registry()
    pkg = TaskPackage(package_id="code1", title="Fix scheduler", description="Optimize DAG", specialist_role="coder_tester", complexity=6)
    decision = allocator.allocate(pkg, reg.get("coder_tester"))
    assert decision.selected_provider == "strong_coder"
    assert decision.part1_profile["category"] == "coding"
    assert len(called) == 1


def test_configured_provider_worker_generates_non_authorizing_result(monkeypatch):
    monkeypatch.setenv("VOSI_PROVIDER_CHAIN", "groq")
    monkeypatch.setenv("VOSI_GROQ_API_KEY", "test-key")
    monkeypatch.setenv("VOSI_GROQ_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setenv("VOSI_GROQ_MODEL", "test-model")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    import orchestration.provider_workers as provider_workers

    class FakeCompletions:
        def create(self, **kwargs):
            assert kwargs["response_format"] == {"type": "json_object"}
            assert "never execute tools" in kwargs["messages"][0]["content"].lower()
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                    "status": "completed",
                    "summary": "Prepared a verified-structure report.",
                    "deliverables": {"summary": "Report draft"},
                    "sources": [],
                    "proposed_actions": [{"capability": "device.app.launch", "app": "notepad"}],
                })))],
                usage=SimpleNamespace(total_tokens=321),
            )

    class FakeClient:
        def __init__(self, **kwargs):
            assert kwargs["api_key"] == "test-key"
            self.chat = SimpleNamespace(completions=FakeCompletions())

    monkeypatch.setattr(provider_workers, "OpenAI", FakeClient)
    candidates, handler = build_provider_workers(create_default_registry())
    assert len(candidates) == 1
    assert candidates[0].name == "groq"
    assert handler is not None

    package = {
        "package_id": "provider_test",
        "title": "Draft report",
        "description": "Create a concise report.",
        "specialist_role": "writer",
        "expected_deliverables": ["summary"],
        "input_context": {},
        "timeout_seconds": 10,
        "estimated_tokens": 2000,
    }
    result = handler(package, {"upstream_outputs": {}, "shared_artifacts": []},
                     SimpleNamespace(selected_provider="groq"))
    assert result.status == "completed"
    assert result.deliverables["summary"] == "Report draft"
    assert result.tokens_used == 321
    assert result.provider_used == "groq"
    assert result.execution_authority == "none"
    assert result.proposed_actions_untrusted is True


def test_provider_worker_is_disabled_without_credentials(monkeypatch):
    monkeypatch.delenv("VOSI_PROVIDER_CHAIN", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    for name in ("VOSI_GROQ_API_KEY", "VOSI_GROQ_BASE_URL", "VOSI_GROQ_MODEL"):
        monkeypatch.delenv(name, raising=False)
    candidates, handler = build_provider_workers(create_default_registry())
    assert candidates == []
    assert handler is None


def test_orchestration_api_surface(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "test-secret-token")
    monkeypatch.setenv("VOSI_MULTI_TENANT", "false")
    monkeypatch.delenv("VOSI_ORCHESTRATION_ACCOUNT_ID", raising=False)
    test_store = MissionStore(tmp_path / "api_test.db")
    test_orch = MissionOrchestrator(store=test_store, registry=orchestration_api.registry)
    monkeypatch.setattr(orchestration_api, "store", test_store)
    monkeypatch.setattr(orchestration_api, "orchestrator", test_orch)

    app = FastAPI()
    app.include_router(orchestration_api.router)
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-secret-token", "X-Cherry-Account-Id": "user_42"}

    assert client.get("/orchestration/health").status_code == 200
    assert client.get("/orchestration/specialists").status_code == 401
    resp = client.get("/orchestration/specialists", headers=headers)
    assert resp.status_code == 200
    assert len(resp.json()["specialists"]) >= 7

    created = client.post(
        "/orchestration/missions",
        headers=headers,
        json={"goal": "Build parallel report", "workflow_name": "deep_research_report"},
    )
    assert created.status_code == 200
    mid = created.json()["mission"]["mission_id"]

    fetched = client.get(f"/orchestration/missions/{mid}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["mission"]["total_packages"] == 5

    # Execution is reachable through the API but fails closed until a provider worker is wired.
    blocked_run = client.post(f"/orchestration/missions/{mid}/run", headers=headers, json={})
    assert blocked_run.status_code == 503
    assert "provider workers are configured" in blocked_run.json()["detail"].lower()
    assert "vosi_provider_chain" in blocked_run.json()["detail"].lower()

    # A configured handler can execute a mission through the same authenticated route.
    def api_worker(pkg, ctx, allocation):
        return TaskResult(
            package_id=pkg["package_id"],
            worker_id="api-test-worker",
            specialist_role=pkg["specialist_role"],
            status="completed",
            summary="API worker completed the task.",
            deliverables={"summary": "verified API execution"},
        )

    test_orch._default_handler = api_worker
    single = test_orch.create_mission(
        account_id="user_42",
        goal="Exercise mission run API",
        packages=[TaskPackage(
            package_id="api_run",
            title="API run",
            description="Run one writer package",
            specialist_role="writer",
        )],
    )
    run_resp = client.post(
        f"/orchestration/missions/{single['mission_id']}/run",
        headers=headers,
        json={"max_concurrency_override": 2},
    )
    assert run_resp.status_code == 200
    assert run_resp.json()["mission"]["state"] == MissionState.COMPLETED.value

    # Multi-tenant requests must bind to a real account session, not a caller-
    # supplied account ID. The shared service bearer token remains separate.
    monkeypatch.setenv("VOSI_MULTI_TENANT", "true")
    monkeypatch.setattr(
        identity_api.store,
        "authenticate",
        lambda token: {"user_id": "user_42"} if token == "valid-session" else {},
    )
    assert client.get("/orchestration/missions", headers=headers).status_code == 401
    session_headers = {**headers, "X-VOSI-Account-Token": "valid-session"}
    assert client.get("/orchestration/missions", headers=session_headers).status_code == 200
    mismatched_headers = {**session_headers, "X-Cherry-Account-Id": "intruder"}
    assert client.get("/orchestration/missions", headers=mismatched_headers).status_code == 403
    monkeypatch.setenv("VOSI_MULTI_TENANT", "false")

    # Cross-account isolation via API.
    other_headers = {"Authorization": "Bearer test-secret-token", "X-Cherry-Account-Id": "intruder"}
    assert client.get(f"/orchestration/missions/{mid}", headers=other_headers).status_code == 404

    audit = client.get(f"/orchestration/missions/{mid}/audit", headers=headers)
    assert audit.status_code == 200
    assert audit.json()["integrity"]["valid"] is True


def test_allocator_fails_closed_when_no_provider_meets_hard_constraints():
    registry = create_default_registry()
    profile = registry.get("writer")
    package = TaskPackage(
        package_id="writer_job",
        title="Write report",
        description="Prepare a concise report.",
        specialist_role="writer",
    )
    allocator = IntelligentAllocator(providers=[
        ProviderCandidate(name="too_expensive", model="m1", cost_usd_per_1k_tokens=0.5, priority=100),
        ProviderCandidate(name="wrong_task", model="m2", tasks=("coding",), priority=90),
        ProviderCandidate(name="unavailable", model="m3", available=False, priority=80),
        ProviderCandidate(name="wrong_modality", model="m4", modalities=("vision",), priority=70),
        ProviderCandidate(name="too_weak", model="m5", reasoning_tier="low", priority=60),
    ])
    decision = allocator.allocate(package, profile)
    assert decision.selected_provider is None
    assert decision.selected_model is None
    assert decision.fallback_providers == ()


def test_allocator_never_reselects_excluded_or_at_capacity_provider():
    registry = create_default_registry()
    profile = registry.get("writer")
    package = TaskPackage(
        package_id="writer_job",
        title="Write report",
        description="Prepare a concise report.",
        specialist_role="writer",
    )
    allocator = IntelligentAllocator(providers=[
        ProviderCandidate(name="primary", model="m1", max_concurrent=1, priority=10),
        ProviderCandidate(name="backup", model="m2", max_concurrent=2, priority=5),
    ])
    allocator.record_start("primary", "writer")
    decision = allocator.allocate(package, profile, exclude_providers=("backup",))
    assert decision.selected_provider is None
    decision = allocator.allocate(package, profile, exclude_providers=("primary",))
    assert decision.selected_provider == "backup"
    assert decision.fallback_providers == ()

def test_unauthorized_cancel_does_not_signal_another_accounts_mission(tmp_path: Path):
    orch, _store = _make_orchestrator(tmp_path)
    mission = orch.create_mission(
        account_id="owner",
        goal="Protected mission",
        packages=[TaskPackage(
            package_id="protected",
            title="Protected",
            description="Must not be cancelled by another account.",
            specialist_role="writer",
        )],
    )
    mission_id = mission["mission_id"]
    event = orch._get_cancel_event(mission_id)
    with pytest.raises(OrchestrationError, match="not found"):
        orch.cancel_mission(mission_id, account_id="attacker")
    assert event.is_set() is False
    assert orch.get_mission_snapshot(mission_id, account_id="owner")["state"] == MissionState.PLANNED.value


def test_mission_quotas_are_account_scoped_and_atomic(tmp_path: Path):
    from orchestration.quotas import MissionQuotaPolicy, MissionQuotaExceededError

    store = MissionStore(tmp_path / "quota_test.db")
    policy = MissionQuotaPolicy(max_active_missions=1, max_daily_missions=5,
                                 max_daily_token_budget=10000, max_daily_cost_budget_usd=2.0)
    package = TaskPackage(package_id="quota_job", title="Quota job",
                          description="A bounded quota test task.", specialist_role="writer")
    store.create_mission(account_id="tenant_a", goal="First mission", packages=[package],
                         token_budget=1000, cost_budget_usd=0.5, quota_policy=policy)
    with pytest.raises(MissionQuotaExceededError, match="Active mission quota"):
        store.create_mission(account_id="tenant_a", goal="Second mission", packages=[package],
                             token_budget=1000, cost_budget_usd=0.5, quota_policy=policy)
    other = store.create_mission(account_id="tenant_b", goal="Independent tenant", packages=[package],
                                 token_budget=1000, cost_budget_usd=0.5, quota_policy=policy)
    assert other["account_id"] == "tenant_b"
    usage = store.get_account_usage(account_id="tenant_a", policy=policy)
    assert usage["active_missions"] == 1
    assert usage["missions_in_window"] == 1
    assert usage["reserved_token_budget"] == 1000
    assert usage["reserved_cost_budget_usd"] == 0.5


def test_rolling_token_and_cost_quotas_fail_closed(tmp_path: Path):
    from orchestration.quotas import MissionQuotaPolicy, MissionQuotaExceededError

    store = MissionStore(tmp_path / "quota_budget_test.db")
    policy = MissionQuotaPolicy(max_active_missions=5, max_daily_missions=5,
                                 max_daily_token_budget=1500, max_daily_cost_budget_usd=1.0)
    package = TaskPackage(package_id="budget_job", title="Budget job",
                          description="A bounded quota budget test.", specialist_role="writer")
    store.create_mission(account_id="tenant", goal="Reserve budget", packages=[package],
                         token_budget=1000, cost_budget_usd=0.75, quota_policy=policy)
    with pytest.raises(MissionQuotaExceededError, match="token reservation"):
        store.create_mission(account_id="tenant", goal="Exceed token budget", packages=[package],
                             token_budget=600, cost_budget_usd=0.1, quota_policy=policy)
    with pytest.raises(MissionQuotaExceededError, match="cost reservation"):
        store.create_mission(account_id="tenant", goal="Exceed cost budget", packages=[package],
                             token_budget=100, cost_budget_usd=0.3, quota_policy=policy)


def test_quota_configuration_rejects_invalid_values(monkeypatch):
    from orchestration.quotas import MissionQuotaPolicy

    monkeypatch.setenv("VOSI_ORCHESTRATION_MAX_ACTIVE_MISSIONS", "0")
    with pytest.raises(ValueError, match="positive integer"):
        MissionQuotaPolicy.from_env()
    monkeypatch.setenv("VOSI_ORCHESTRATION_MAX_ACTIVE_MISSIONS", "3")
    monkeypatch.setenv("VOSI_ORCHESTRATION_DAILY_COST_USD", "nan")
    with pytest.raises(ValueError, match="finite positive"):
        MissionQuotaPolicy.from_env()


def test_specialist_registry_mutation_requires_dedicated_admin_secret(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "test-service-token")
    monkeypatch.setenv("VOSI_MULTI_TENANT", "false")
    monkeypatch.delenv("VOSI_ORCHESTRATION_ADMIN_TOKEN", raising=False)
    test_store = MissionStore(tmp_path / "admin_gate.db")
    monkeypatch.setattr(orchestration_api, "store", test_store)
    monkeypatch.setattr(orchestration_api, "orchestrator",
                        MissionOrchestrator(store=test_store, registry=orchestration_api.registry))
    app = FastAPI()
    app.include_router(orchestration_api.router)
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-service-token", "X-Cherry-Account-Id": "tenant"}
    payload = {"role": "custom_admin_test", "display_name": "Custom",
               "description": "Test specialist", "responsibilities": ["test"]}
    assert client.post("/orchestration/specialists", headers=headers, json=payload).status_code == 503
    monkeypatch.setenv("VOSI_ORCHESTRATION_ADMIN_TOKEN", "test-service-token")
    assert client.post("/orchestration/specialists", headers=headers, json=payload).status_code == 503
    monkeypatch.setenv("VOSI_ORCHESTRATION_ADMIN_TOKEN", "a" * 40)
    assert client.post("/orchestration/specialists", headers=headers, json=payload).status_code == 403
    admin_headers = {**headers, "X-VOSI-Admin-Token": "a" * 40}
    assert client.post("/orchestration/specialists", headers=admin_headers, json=payload).status_code == 200


def test_usage_endpoint_is_account_scoped_and_reports_only_aggregates(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "test-service-token")
    monkeypatch.setenv("VOSI_MULTI_TENANT", "false")
    monkeypatch.delenv("VOSI_ORCHESTRATION_ACCOUNT_ID", raising=False)
    test_store = MissionStore(tmp_path / "usage_api.db")
    monkeypatch.setattr(orchestration_api, "store", test_store)
    monkeypatch.setattr(orchestration_api, "orchestrator",
                        MissionOrchestrator(store=test_store, registry=orchestration_api.registry))
    app = FastAPI()
    app.include_router(orchestration_api.router)
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-service-token", "X-Cherry-Account-Id": "tenant"}
    response = client.get("/orchestration/usage", headers=headers)
    assert response.status_code == 200
    payload = response.json()
    assert payload["usage"]["active_missions"] == 0
    assert payload["quotas"]["max_active_missions"] >= 1
    assert "goal" not in payload["usage"]
    assert client.get("/orchestration/usage",
                      headers={"Authorization": "Bearer test-service-token"}).status_code == 400


def test_api_quota_exhaustion_returns_429_and_usage_is_consistent(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "test-service-token")
    monkeypatch.setenv("VOSI_MULTI_TENANT", "false")
    monkeypatch.setenv("VOSI_ORCHESTRATION_MAX_ACTIVE_MISSIONS", "1")
    monkeypatch.setenv("VOSI_ORCHESTRATION_MAX_DAILY_MISSIONS", "5")
    monkeypatch.setenv("VOSI_ORCHESTRATION_DAILY_TOKEN_BUDGET", "10000")
    monkeypatch.setenv("VOSI_ORCHESTRATION_DAILY_COST_USD", "2.0")
    test_store = MissionStore(tmp_path / "quota_api.db")
    test_orch = MissionOrchestrator(store=test_store, registry=orchestration_api.registry)
    monkeypatch.setattr(orchestration_api, "store", test_store)
    monkeypatch.setattr(orchestration_api, "orchestrator", test_orch)
    app = FastAPI()
    app.include_router(orchestration_api.router)
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-service-token", "X-Cherry-Account-Id": "tenant"}
    payload = {
        "goal": "Create a bounded mission",
        "token_budget": 1000,
        "cost_budget_usd": 0.1,
        "packages": [{
            "package_id": "quota_api_job", "title": "Quota API job",
            "description": "Verify admission control", "specialist_role": "writer",
        }],
    }
    first = client.post("/orchestration/missions", headers=headers, json=payload)
    assert first.status_code == 200
    blocked = client.post("/orchestration/missions", headers=headers, json=payload)
    assert blocked.status_code == 429
    usage = client.get("/orchestration/usage", headers=headers)
    assert usage.status_code == 200
    assert usage.json()["usage"]["active_missions"] == 1


def test_invalid_quota_configuration_disables_usage_without_leaking_values(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "test-service-token")
    monkeypatch.setenv("VOSI_MULTI_TENANT", "false")
    monkeypatch.setenv("VOSI_ORCHESTRATION_MAX_ACTIVE_MISSIONS", "not-a-number")
    test_store = MissionStore(tmp_path / "bad_quota_config.db")
    monkeypatch.setattr(orchestration_api, "store", test_store)
    monkeypatch.setattr(orchestration_api, "orchestrator",
                        MissionOrchestrator(store=test_store, registry=orchestration_api.registry))
    app = FastAPI()
    app.include_router(orchestration_api.router)
    response = TestClient(app).get(
        "/orchestration/usage",
        headers={"Authorization": "Bearer test-service-token", "X-Cherry-Account-Id": "tenant"},
    )
    assert response.status_code == 503
    assert "not-a-number" not in response.text


def test_rolling_mission_count_quota_is_enforced(tmp_path: Path):
    from orchestration.quotas import MissionQuotaPolicy, MissionQuotaExceededError

    store = MissionStore(tmp_path / "mission_count_quota.db")
    policy = MissionQuotaPolicy(max_active_missions=5, max_daily_missions=1,
                                 max_daily_token_budget=10000, max_daily_cost_budget_usd=5.0)
    package = TaskPackage(package_id="count_job", title="Count job",
                          description="A rolling count quota test.", specialist_role="writer")
    store.create_mission(account_id="tenant", goal="First", packages=[package],
                         token_budget=1000, cost_budget_usd=0.1, quota_policy=policy)
    with pytest.raises(MissionQuotaExceededError, match="mission creation quota"):
        store.create_mission(account_id="tenant", goal="Second", packages=[package],
                             token_budget=1000, cost_budget_usd=0.1, quota_policy=policy)


def test_quota_admission_is_atomic_across_independent_store_instances(tmp_path: Path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from orchestration.quotas import MissionQuotaPolicy, MissionQuotaExceededError

    db_path = tmp_path / "concurrent_quota.db"
    stores = [MissionStore(db_path), MissionStore(db_path)]
    policy = MissionQuotaPolicy(max_active_missions=1, max_daily_missions=10,
                                 max_daily_token_budget=10000, max_daily_cost_budget_usd=5.0)
    package = TaskPackage(package_id="concurrent_job", title="Concurrent job",
                          description="Concurrent quota admission.", specialist_role="writer")
    barrier = Barrier(2)

    def attempt(index: int):
        barrier.wait(timeout=5)
        try:
            return stores[index].create_mission(
                account_id="same_tenant", goal=f"Concurrent mission {index}",
                packages=[package], token_budget=1000, cost_budget_usd=0.1,
                quota_policy=policy,
            )
        except MissionQuotaExceededError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(attempt, range(2)))
    assert sum(outcome is not None for outcome in outcomes) == 1
    assert sum(outcome is None for outcome in outcomes) == 1
    usage = stores[0].get_account_usage(account_id="same_tenant", policy=policy)
    assert usage["active_missions"] == 1
    assert usage["missions_in_window"] == 1


def test_invalid_reservations_cannot_reduce_or_bypass_quota_usage(tmp_path: Path):
    from orchestration.contracts import OrchestrationError
    from orchestration.quotas import MissionQuotaPolicy

    store = MissionStore(tmp_path / "invalid_reservation.db")
    policy = MissionQuotaPolicy(max_active_missions=5, max_daily_missions=5,
                                 max_daily_token_budget=10000, max_daily_cost_budget_usd=2.0)
    package = TaskPackage(package_id="invalid_reservation", title="Reservation",
                          description="Reject malformed reservation values.", specialist_role="writer")
    for token_budget, cost_budget in [(-1, 0.1), (1000, -0.1), (1000, float("nan")), (True, 0.1)]:
        with pytest.raises(OrchestrationError, match="budget"):
            store.create_mission(account_id="tenant", goal="Invalid reservation",
                                 packages=[package], token_budget=token_budget,
                                 cost_budget_usd=cost_budget, quota_policy=policy)
    usage = store.get_account_usage(account_id="tenant", policy=policy)
    assert usage["missions_in_window"] == 0
    assert usage["reserved_token_budget"] == 0
    assert usage["reserved_cost_budget_usd"] == 0.0


def test_quota_policy_rejects_boolean_and_non_numeric_cost_ceilings():
    from orchestration.quotas import MissionQuotaPolicy

    for value in (True, "50", float("nan"), float("inf"), 0, -1):
        with pytest.raises(ValueError, match="finite positive"):
            MissionQuotaPolicy(max_daily_cost_budget_usd=value)


def test_terminal_mission_releases_active_slot_but_keeps_rolling_reservation(tmp_path: Path):
    """Completion frees concurrency, while rolling budget reservations remain charged."""
    from orchestration.quotas import MissionQuotaPolicy, MissionQuotaExceededError

    store = MissionStore(tmp_path / "terminal_quota_lifecycle.db")
    policy = MissionQuotaPolicy(
        max_active_missions=2,
        max_daily_missions=10,
        max_daily_token_budget=1500,
        max_daily_cost_budget_usd=2.0,
    )
    package = TaskPackage(
        package_id="lifecycle_job",
        title="Lifecycle job",
        description="Verify quota lifecycle semantics.",
        specialist_role="writer",
    )
    first = store.create_mission(
        account_id="tenant", goal="First mission", packages=[package],
        token_budget=1000, cost_budget_usd=0.5, quota_policy=policy,
    )

    store.update_mission_state(
        first["mission_id"], account_id="tenant", new_state=MissionState.COMPLETED.value,
    )

    # The completed mission no longer consumes an active slot.
    second = store.create_mission(
        account_id="tenant", goal="Second mission", packages=[package],
        token_budget=400, cost_budget_usd=0.25, quota_policy=policy,
    )
    assert second["account_id"] == "tenant"

    # Its original reservation still counts against the rolling window, so
    # terminal-state churn cannot bypass the account's resource ceiling.
    with pytest.raises(MissionQuotaExceededError, match="token reservation"):
        store.create_mission(
            account_id="tenant", goal="Third mission", packages=[package],
            token_budget=200, cost_budget_usd=0.1, quota_policy=policy,
        )

    usage = store.get_account_usage(account_id="tenant", policy=policy)
    assert usage["active_missions"] == 1
    assert usage["missions_in_window"] == 2
    assert usage["reserved_token_budget"] == 1400
    assert usage["reserved_cost_budget_usd"] == 0.75
