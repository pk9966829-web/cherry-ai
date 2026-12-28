"""Authenticated HTTP API surface for CHERRY AI Part 3 Orchestration Engine.

Mounts under ``/orchestration``. Reuses ``VOSI_AGENT_TOKEN`` authentication and
enforces strict account scoping on every mission query and mutation.
"""
from __future__ import annotations

import hmac
import os
import threading
from pathlib import Path
from uuid import uuid4
from typing import Any

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from orchestration import (
    CONTRACT_VERSION,
    SpecialistProfile,
    TaskPackage,
    create_default_registry,
)
from orchestration.allocator import IntelligentAllocator
from orchestration.provider_workers import build_provider_workers
from orchestration.contracts import OrchestrationError, PermissionDeniedError
from orchestration.orchestrator import MissionOrchestrator
from orchestration.store import MissionStore
from orchestration.quotas import MissionQuotaPolicy, MissionQuotaExceededError
from orchestration.workflows import build_workflow_packages, list_workflows

router = APIRouter(prefix="/orchestration", tags=["CHERRY AI Part 3 Orchestration"])

_db_path = Path(os.getenv("VOSI_AGENT_DB_PATH", str(Path(__file__).with_name("vosi_agent.db"))))
def _build_mission_store():
    backend = os.getenv("VOSI_ORCHESTRATION_STORE", "sqlite").strip().lower()
    if backend == "sqlite":
        return MissionStore(_db_path)
    if backend == "postgres":
        from orchestration.postgres_store import PostgresMissionStore
        dsn = (
            os.getenv("VOSI_ORCHESTRATION_POSTGRES_DSN", "").strip()
            or os.getenv("VOSI_DISTRIBUTED_DATABASE_URL", "").strip()
        )
        if not dsn:
            raise RuntimeError(
                "Set VOSI_ORCHESTRATION_POSTGRES_DSN or VOSI_DISTRIBUTED_DATABASE_URL "
                "before selecting the PostgreSQL mission store."
            )
        return PostgresMissionStore(dsn)
    raise RuntimeError("VOSI_ORCHESTRATION_STORE must be either 'sqlite' or 'postgres'.")


store = _build_mission_store()
registry = create_default_registry()
_provider_candidates, _provider_worker = build_provider_workers(registry)
orchestrator = MissionOrchestrator(
    store=store,
    registry=registry,
    allocator=IntelligentAllocator(providers=_provider_candidates),
    default_handler=_provider_worker,
)


def _bearer(authorization: str | None) -> str | None:
    scheme, sep, supplied = (authorization or "").partition(" ")
    return supplied.strip() if sep and scheme.lower() == "bearer" else None


def _authorize(authorization: str | None) -> None:
    expected = os.getenv("VOSI_AGENT_TOKEN", "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="Orchestration API is disabled until VOSI_AGENT_TOKEN is configured.")
    supplied = _bearer(authorization)
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Invalid agent bearer token.")


def _authorize_admin(authorization: str | None, admin_token: str | None) -> None:
    _authorize(authorization)
    expected = os.getenv("VOSI_ORCHESTRATION_ADMIN_TOKEN", "").strip()
    service_token = os.getenv("VOSI_AGENT_TOKEN", "").strip()
    if len(expected) < 32 or hmac.compare_digest(expected, service_token):
        raise HTTPException(status_code=503, detail="Specialist registry mutation is disabled until a distinct VOSI_ORCHESTRATION_ADMIN_TOKEN (32+ characters) is configured.")
    if not admin_token or not hmac.compare_digest(admin_token, expected):
        raise HTTPException(status_code=403, detail="Orchestration administrator authorization is required.")


def _quota_policy() -> MissionQuotaPolicy:
    try:
        return MissionQuotaPolicy.from_env()
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="Orchestration quota configuration is invalid. Check the VOSI_ORCHESTRATION_* quota settings.") from exc


def _require_account(account_id: str | None, account_token: str | None = None) -> str:
    cleaned = (account_id or "").strip()
    multi_tenant = os.getenv("VOSI_MULTI_TENANT", "").strip().lower() in {"1", "true", "yes"}
    if multi_tenant:
        if not account_token or len(account_token) > 512:
            raise HTTPException(status_code=401, detail="A valid X-VOSI-Account-Token session is required.")
        # Resolve identity from the server-side session store. Never authorize
        # a tenant from the caller-controlled X-Cherry-Account-Id value alone.
        from identity_api import store as identity_store
        from identity_store import IdentityError
        try:
            session = identity_store.authenticate(account_token)
        except IdentityError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        authenticated_account = str(session.get("user_id") or "")
        if not authenticated_account:
            raise HTTPException(status_code=401, detail="The account session has no authenticated user.")
        if cleaned and not hmac.compare_digest(cleaned, authenticated_account):
            raise HTTPException(status_code=403, detail="The requested account does not match the authenticated session.")
        return authenticated_account

    if not cleaned or len(cleaned) > 100:
        raise HTTPException(status_code=400, detail="X-Cherry-Account-Id header is required.")
    bound_account = os.getenv("VOSI_ORCHESTRATION_ACCOUNT_ID", "").strip()
    if bound_account and not hmac.compare_digest(cleaned, bound_account):
        raise HTTPException(status_code=403, detail="The requested orchestration account is not authorized.")
    return cleaned


def _handle_error(exc: Exception) -> HTTPException:
    if isinstance(exc, MissionQuotaExceededError):
        return HTTPException(status_code=429, detail=str(exc))
    if isinstance(exc, PermissionDeniedError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, OrchestrationError):
        msg = str(exc)
        status = 404 if "not found" in msg.lower() else 422
        return HTTPException(status_code=status, detail=msg)
    return HTTPException(status_code=500, detail="Internal orchestration error.")


class SpecialistRegisterRequest(BaseModel):
    role: str
    display_name: str
    description: str
    responsibilities: list[str] = Field(default_factory=list)
    allowed_tools: list[str] = Field(default_factory=list)
    default_task_category: str = "general"
    max_concurrent: int = Field(default=2, ge=1, le=16)
    default_timeout_seconds: float = Field(default=120.0, gt=0, le=3600)
    max_tokens_per_task: int = Field(default=16_000, ge=100, le=2_000_000)
    max_cost_usd_per_task: float = Field(default=0.50, ge=0.0, le=100.0)
    verification_policy: str = "consistency"


class MissionCreateRequest(BaseModel):
    goal: str = Field(min_length=1, max_length=4000)
    workflow_name: str | None = None
    workflow_params: dict[str, Any] = Field(default_factory=dict)
    packages: list[dict[str, Any]] | None = None
    priority: int = Field(default=5, ge=1, le=10)
    max_concurrency: int = Field(default=7, ge=1, le=16)
    token_budget: int = Field(default=200_000, ge=1000, le=10_000_000)
    cost_budget_usd: float = Field(default=5.0, ge=0.0, le=1000.0)
    deadline_at: str | None = None


class ApprovalDecisionRequest(BaseModel):
    decision: str
    confirmation_digest: str = Field(min_length=64, max_length=64)


class MissionRunRequest(BaseModel):
    max_concurrency_override: int | None = Field(default=None, ge=1, le=16)


_running_missions: set[tuple[str, str]] = set()
_running_missions_lock = threading.Lock()


@router.get("/health")
def orchestration_health():
    return {
        "status": "ok",
        "contract_version": CONTRACT_VERSION,
        "registered_specialists": len(registry.list_profiles()),
        "mission_store_backend": getattr(store, "backend_name", "sqlite"),
    }


@router.get("/usage")
def get_account_usage(
    authorization: str | None = Header(default=None),
    x_cherry_account_id: str | None = Header(default=None),
    x_vosi_account_token: str | None = Header(default=None),
):
    """Return bounded account-scoped mission usage and configured quota ceilings."""
    _authorize(authorization)
    account_id = _require_account(x_cherry_account_id, x_vosi_account_token)
    policy = _quota_policy()
    return {
        "success": True,
        "usage": store.get_account_usage(account_id=account_id, policy=policy),
        "quotas": policy.public_dict(),
    }


@router.get("/workflows")
def get_workflows(authorization: str | None = Header(default=None)):
    _authorize(authorization)
    return {"success": True, "contract_version": CONTRACT_VERSION, "workflows": list_workflows()}


@router.get("/specialists")
def list_specialists(authorization: str | None = Header(default=None)):
    _authorize(authorization)
    return {
        "success": True,
        "contract_version": CONTRACT_VERSION,
        "specialists": [p.to_dict() for p in registry.list_profiles()],
    }


@router.post("/specialists")
def register_specialist(
    request: SpecialistRegisterRequest,
    authorization: str | None = Header(default=None),
    x_vosi_admin_token: str | None = Header(default=None),
):
    _authorize_admin(authorization, x_vosi_admin_token)
    try:
        profile = SpecialistProfile(
            role=request.role,
            display_name=request.display_name,
            description=request.description,
            responsibilities=tuple(request.responsibilities),
            allowed_tools=tuple(request.allowed_tools),
            default_task_category=request.default_task_category,
            max_concurrent=request.max_concurrent,
            default_timeout_seconds=request.default_timeout_seconds,
            max_tokens_per_task=request.max_tokens_per_task,
            max_cost_usd_per_task=request.max_cost_usd_per_task,
            verification_policy=request.verification_policy,
        )
        registry.register(profile)
        return {"success": True, "specialist": profile.to_dict()}
    except Exception as exc:
        raise _handle_error(exc) from exc


@router.post("/missions")
def create_mission(
    request: MissionCreateRequest,
    authorization: str | None = Header(default=None),
    x_cherry_account_id: str | None = Header(default=None),
    x_vosi_account_token: str | None = Header(default=None),
):
    _authorize(authorization)
    account_id = _require_account(x_cherry_account_id, x_vosi_account_token)
    try:
        if request.workflow_name:
            packages = build_workflow_packages(request.workflow_name, request.goal, request.workflow_params)
        elif request.packages:
            packages = [
                TaskPackage(
                    package_id=p["package_id"],
                    title=p["title"],
                    description=p["description"],
                    specialist_role=p["specialist_role"],
                    depends_on=tuple(p.get("depends_on") or ()),
                    priority=p.get("priority", 5),
                    complexity=p.get("complexity", 3),
                    required_tools=tuple(p.get("required_tools") or ()),
                    resource_locks=tuple(p.get("resource_locks") or ()),
                    expected_deliverables=tuple(p.get("expected_deliverables") or ("summary",)),
                    input_context=p.get("input_context") or {},
                    idempotent=p.get("idempotent", True),
                    requires_approval=p.get("requires_approval", False),
                    approval_action_summary=p.get("approval_action_summary", ""),
                    verification_policy=p.get("verification_policy"),
                    max_attempts=p.get("max_attempts", 2),
                    timeout_seconds=p.get("timeout_seconds", 60.0),
                    estimated_tokens=p.get("estimated_tokens", 2000),
                    estimated_cost_usd=p.get("estimated_cost_usd", 0.02),
                    dedup_key=p.get("dedup_key"),
                )
                for p in request.packages
            ]
        else:
            raise OrchestrationError("Provide either workflow_name or a non-empty packages list.")
        mission = orchestrator.create_mission(
            account_id=account_id,
            goal=request.goal,
            packages=packages,
            workflow_name=request.workflow_name,
            priority=request.priority,
            max_concurrency=request.max_concurrency,
            token_budget=request.token_budget,
            cost_budget_usd=request.cost_budget_usd,
            deadline_at=request.deadline_at,
            quota_policy=_quota_policy(),
        )
        return {"success": True, "mission": mission}
    except Exception as exc:
        raise _handle_error(exc) from exc


@router.get("/missions")
def list_missions(
    limit: int = 50,
    authorization: str | None = Header(default=None),
    x_cherry_account_id: str | None = Header(default=None),
    x_vosi_account_token: str | None = Header(default=None),
):
    _authorize(authorization)
    account_id = _require_account(x_cherry_account_id, x_vosi_account_token)
    return {"success": True, "missions": store.list_missions(account_id=account_id, limit=limit)}


@router.get("/missions/{mission_id}")
def get_mission(
    mission_id: str,
    authorization: str | None = Header(default=None),
    x_cherry_account_id: str | None = Header(default=None),
    x_vosi_account_token: str | None = Header(default=None),
):
    _authorize(authorization)
    account_id = _require_account(x_cherry_account_id, x_vosi_account_token)
    try:
        return {"success": True, "mission": orchestrator.get_mission_snapshot(mission_id, account_id=account_id)}
    except Exception as exc:
        raise _handle_error(exc) from exc


@router.post("/missions/{mission_id}/run")
def run_mission(
    mission_id: str,
    request: MissionRunRequest | None = None,
    authorization: str | None = Header(default=None),
    x_cherry_account_id: str | None = Header(default=None),
    x_vosi_account_token: str | None = Header(default=None),
):
    """Execute a planned mission with configured specialist provider workers."""
    _authorize(authorization)
    account_id = _require_account(x_cherry_account_id, x_vosi_account_token)
    async_execution = os.getenv("VOSI_ORCHESTRATION_ASYNC_EXECUTION", "").strip().lower() in {"1", "true", "yes"}
    if async_execution:
        if getattr(store, "backend_name", "sqlite") != "postgres":
            raise HTTPException(
                status_code=503,
                detail="Background mission execution requires the PostgreSQL mission store.",
            )
        try:
            from orchestration.distributed_queue import PostgresJobQueue
            from orchestration.mission_run_authority import sign_mission_run_request

            mission = store.get_mission(mission_id, account_id=account_id)
            if mission["state"] in {"completed", "failed", "cancelled"}:
                raise HTTPException(status_code=409, detail="A terminal mission cannot be run again.")
            request_id = "run_" + uuid4().hex
            signed_request = sign_mission_run_request(
                account_id=account_id,
                mission_id=mission_id,
                mission_version=int(mission["version"]),
                request_id=request_id,
                max_concurrency_override=request.max_concurrency_override if request else None,
            )
            queue = PostgresJobQueue(store.dsn)
            job = queue.enqueue(
                tenant_id=account_id,
                queue_name="missions",
                job_type="mission.run_requested",
                payload=signed_request,
                idempotency_key=request_id,
                priority=8,
                max_attempts=5,
            )
            return {
                "success": True,
                "queued": True,
                "mission": orchestrator.get_mission_snapshot(mission_id, account_id=account_id),
                "job": job,
            }
        except HTTPException:
            raise
        except OrchestrationError as exc:
            if "not found" in str(exc).lower():
                raise _handle_error(exc) from exc
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail="The PostgreSQL mission queue is unavailable; the run request was not accepted.",
            ) from exc

    if orchestrator._default_handler is None and not orchestrator._role_handlers:
        raise HTTPException(
            status_code=503,
            detail="No specialist provider workers are configured. Set VOSI_PROVIDER_CHAIN or OPENAI_API_KEY and restart CHERRY AI.",
        )
    key = (account_id, mission_id)
    with _running_missions_lock:
        if key in _running_missions:
            raise HTTPException(status_code=409, detail="This mission is already running.")
        _running_missions.add(key)
    try:
        execution_guard = getattr(store, "execution_guard", None)
        if execution_guard is None:
            snapshot = orchestrator.run_mission(
                mission_id,
                account_id=account_id,
                max_concurrency_override=request.max_concurrency_override if request else None,
            )
        else:
            # PostgreSQL session advisory lock prevents two API replicas from
            # executing the same mission concurrently. The lock is released if
            # this process exits or the database connection is lost.
            with execution_guard(mission_id, account_id) as acquired:
                if not acquired:
                    raise HTTPException(status_code=409, detail="This mission is already running on another worker.")
                snapshot = orchestrator.run_mission(
                    mission_id,
                    account_id=account_id,
                    max_concurrency_override=request.max_concurrency_override if request else None,
                )
        return {"success": True, "mission": snapshot}
    except HTTPException:
        raise
    except Exception as exc:
        raise _handle_error(exc) from exc
    finally:
        with _running_missions_lock:
            _running_missions.discard(key)


@router.post("/missions/{mission_id}/cancel")
def cancel_mission(
    mission_id: str,
    authorization: str | None = Header(default=None),
    x_cherry_account_id: str | None = Header(default=None),
    x_vosi_account_token: str | None = Header(default=None),
):
    _authorize(authorization)
    account_id = _require_account(x_cherry_account_id, x_vosi_account_token)
    try:
        return {"success": True, "mission": orchestrator.cancel_mission(mission_id, account_id=account_id)}
    except Exception as exc:
        raise _handle_error(exc) from exc


@router.post("/missions/{mission_id}/recover")
def recover_mission(
    mission_id: str,
    authorization: str | None = Header(default=None),
    x_cherry_account_id: str | None = Header(default=None),
    x_vosi_account_token: str | None = Header(default=None),
):
    _authorize(authorization)
    account_id = _require_account(x_cherry_account_id, x_vosi_account_token)
    try:
        return {"success": True, **orchestrator.recover_mission(mission_id, account_id=account_id)}
    except Exception as exc:
        raise _handle_error(exc) from exc


@router.get("/missions/{mission_id}/checkpoints")
def list_checkpoints(
    mission_id: str,
    authorization: str | None = Header(default=None),
    x_cherry_account_id: str | None = Header(default=None),
    x_vosi_account_token: str | None = Header(default=None),
):
    _authorize(authorization)
    account_id = _require_account(x_cherry_account_id, x_vosi_account_token)
    try:
        return {"success": True, "checkpoints": store.list_checkpoints(mission_id, account_id=account_id)}
    except Exception as exc:
        raise _handle_error(exc) from exc


@router.get("/missions/{mission_id}/artifacts")
def list_artifacts(
    mission_id: str,
    role: str | None = None,
    authorization: str | None = Header(default=None),
    x_cherry_account_id: str | None = Header(default=None),
    x_vosi_account_token: str | None = Header(default=None),
):
    _authorize(authorization)
    account_id = _require_account(x_cherry_account_id, x_vosi_account_token)
    try:
        return {"success": True, "artifacts": store.list_artifacts(mission_id, account_id=account_id, role=role)}
    except Exception as exc:
        raise _handle_error(exc) from exc


@router.get("/missions/{mission_id}/verifications")
def list_verifications(
    mission_id: str,
    authorization: str | None = Header(default=None),
    x_cherry_account_id: str | None = Header(default=None),
    x_vosi_account_token: str | None = Header(default=None),
):
    _authorize(authorization)
    account_id = _require_account(x_cherry_account_id, x_vosi_account_token)
    try:
        return {"success": True, "verifications": store.list_verifications(mission_id, account_id=account_id)}
    except Exception as exc:
        raise _handle_error(exc) from exc


@router.get("/missions/{mission_id}/audit")
def list_audit(
    mission_id: str,
    authorization: str | None = Header(default=None),
    x_cherry_account_id: str | None = Header(default=None),
    x_vosi_account_token: str | None = Header(default=None),
):
    _authorize(authorization)
    account_id = _require_account(x_cherry_account_id, x_vosi_account_token)
    try:
        events = store.list_audit_events(mission_id, account_id=account_id)
        integrity = store.verify_audit_chain(mission_id, account_id=account_id)
        return {"success": True, "integrity": integrity, "events": events}
    except Exception as exc:
        raise _handle_error(exc) from exc


@router.post("/missions/{mission_id}/approvals/{approval_id}")
def decide_approval(
    mission_id: str,
    approval_id: str,
    request: ApprovalDecisionRequest,
    authorization: str | None = Header(default=None),
    x_cherry_account_id: str | None = Header(default=None),
    x_vosi_account_token: str | None = Header(default=None),
):
    _authorize(authorization)
    account_id = _require_account(x_cherry_account_id, x_vosi_account_token)
    try:
        updated = store.decide_approval(
            mission_id,
            approval_id,
            account_id=account_id,
            decision=request.decision,
            confirmation_digest=request.confirmation_digest,
            decided_by=account_id,
        )
        return {"success": True, "approval": updated}
    except Exception as exc:
        raise _handle_error(exc) from exc
