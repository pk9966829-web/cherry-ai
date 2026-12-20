"""Versioned Part 3 contracts, state enums, and strict validation helpers.

Every external or model-supplied payload is validated with explicit bounds.
Proposed actions from specialist workers always carry ``execution_authority="none"``
and ``proposed_actions_untrusted=True``.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Mapping, Sequence

CONTRACT_VERSION = "1.0.0"

MAX_MISSION_PACKAGES = 100
MAX_DEPENDENCIES_PER_PACKAGE = 16
MAX_WORK_CONCURRENCY = 16
DEFAULT_MAX_CONCURRENCY = 7
MAX_JSON_PAYLOAD_BYTES = 128 * 1024
MAX_TEXT_LENGTH = 20_000
MAX_ID_LENGTH = 100

_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,99}$")
_ROLE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,47}$")


class OrchestrationError(ValueError):
    """Base validation or lifecycle error for Part 3 orchestration."""


class PermissionDeniedError(OrchestrationError):
    """Raised when a specialist or caller attempts an unauthorized action."""


class MissionState(str, Enum):
    PLANNED = "planned"
    RUNNING = "running"
    PAUSED = "paused"
    AWAITING_APPROVAL = "awaiting_approval"
    AWAITING_VERIFICATION = "awaiting_verification"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL_MISSION_STATES = frozenset({
    MissionState.COMPLETED.value,
    MissionState.FAILED.value,
    MissionState.CANCELLED.value,
})


class TaskState(str, Enum):
    PENDING = "pending"
    READY = "ready"
    CLAIMED = "claimed"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    AWAITING_VERIFICATION = "awaiting_verification"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"
    UNVERIFIED = "unverified"
    CANCELLED = "cancelled"


TERMINAL_TASK_STATES = frozenset({
    TaskState.COMPLETED.value,
    TaskState.FAILED.value,
    TaskState.UNVERIFIED.value,
    TaskState.CANCELLED.value,
})


class VerificationStatus(str, Enum):
    VERIFIED = "verified"
    UNVERIFIED = "unverified"
    FAILED = "failed"
    ESCALATED = "escalated"
    CONFLICT = "conflict"


class ApprovalStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_utc_iso(value: str, field_name: str = "timestamp") -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise OrchestrationError(f"{field_name} must be a non-empty ISO datetime string.")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise OrchestrationError(f"{field_name} is not a valid ISO datetime.") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def require_strict_int(value: Any, field_name: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise OrchestrationError(f"{field_name} must be an integer.")
    if value < minimum or value > maximum:
        raise OrchestrationError(f"{field_name} must be between {minimum} and {maximum}.")
    return value


def require_finite_float(value: Any, field_name: str, *, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise OrchestrationError(f"{field_name} must be a finite number.")
    number = float(value)
    if not math.isfinite(number) or number < minimum or number > maximum:
        raise OrchestrationError(f"{field_name} must be finite and between {minimum} and {maximum}.")
    return number


def require_bounded_text(value: Any, field_name: str, *, minimum: int = 1, maximum: int = 2000) -> str:
    if not isinstance(value, str):
        raise OrchestrationError(f"{field_name} must be a string.")
    cleaned = value.strip()
    if len(cleaned) < minimum or len(cleaned) > maximum:
        raise OrchestrationError(f"{field_name} length must be between {minimum} and {maximum}.")
    return cleaned


def require_id(value: Any, field_name: str) -> str:
    text = require_bounded_text(value, field_name, minimum=1, maximum=MAX_ID_LENGTH)
    if not _ID_PATTERN.fullmatch(text):
        raise OrchestrationError(f"{field_name} contains unsupported characters.")
    return text


def require_role(value: Any, field_name: str = "role") -> str:
    text = require_bounded_text(value, field_name, minimum=2, maximum=48)
    if not _ROLE_PATTERN.fullmatch(text):
        raise OrchestrationError(f"{field_name} must match { _ROLE_PATTERN.pattern }.")
    return text


def safe_json_dumps(payload: Any, *, max_bytes: int = MAX_JSON_PAYLOAD_BYTES) -> str:
    try:
        serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise OrchestrationError("Payload must be valid JSON without NaN or Infinity.") from exc
    if len(serialized.encode("utf-8")) > max_bytes:
        raise OrchestrationError(f"Serialized payload exceeds {max_bytes} bytes.")
    return serialized


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def approval_digest(mission_id: str, package_id: str, action_summary: str, arguments: Mapping[str, Any]) -> str:
    canonical = safe_json_dumps({
        "contract_version": CONTRACT_VERSION,
        "mission_id": mission_id,
        "package_id": package_id,
        "action_summary": action_summary,
        "arguments": dict(arguments),
    })
    return sha256_text(canonical)


@dataclass(frozen=True)
class SpecialistProfile:
    role: str
    display_name: str
    description: str
    responsibilities: tuple[str, ...]
    allowed_tools: tuple[str, ...]
    default_task_category: str
    required_modalities: tuple[str, ...] = ("text",)
    preferred_reasoning_tier: str = "standard"
    max_concurrent: int = 2
    default_timeout_seconds: float = 120.0
    max_tokens_per_task: int = 16_000
    max_cost_usd_per_task: float = 0.50
    requires_approval_for_writes: bool = True
    input_contract: tuple[str, ...] = ("goal", "context")
    output_contract: tuple[str, ...] = ("summary", "deliverables")
    verification_policy: str = "consistency"

    def __post_init__(self) -> None:
        require_role(self.role, "role")
        require_bounded_text(self.display_name, "display_name", maximum=100)
        require_bounded_text(self.description, "description", maximum=500)
        require_strict_int(self.max_concurrent, "max_concurrent", minimum=1, maximum=MAX_WORK_CONCURRENCY)
        require_finite_float(self.default_timeout_seconds, "default_timeout_seconds", minimum=0.1, maximum=3600.0)
        require_strict_int(self.max_tokens_per_task, "max_tokens_per_task", minimum=100, maximum=2_000_000)
        require_finite_float(self.max_cost_usd_per_task, "max_cost_usd_per_task", minimum=0.0, maximum=100.0)
        if self.preferred_reasoning_tier not in {"low", "standard", "high"}:
            raise OrchestrationError("preferred_reasoning_tier must be low, standard, or high.")
        if self.verification_policy not in {"research", "coding", "consistency", "device", "none"}:
            raise OrchestrationError("Unsupported verification_policy.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "display_name": self.display_name,
            "description": self.description,
            "responsibilities": list(self.responsibilities),
            "allowed_tools": list(self.allowed_tools),
            "default_task_category": self.default_task_category,
            "required_modalities": list(self.required_modalities),
            "preferred_reasoning_tier": self.preferred_reasoning_tier,
            "max_concurrent": self.max_concurrent,
            "default_timeout_seconds": self.default_timeout_seconds,
            "max_tokens_per_task": self.max_tokens_per_task,
            "max_cost_usd_per_task": self.max_cost_usd_per_task,
            "requires_approval_for_writes": self.requires_approval_for_writes,
            "input_contract": list(self.input_contract),
            "output_contract": list(self.output_contract),
            "verification_policy": self.verification_policy,
        }


@dataclass(frozen=True)
class TaskPackage:
    package_id: str
    title: str
    description: str
    specialist_role: str
    depends_on: tuple[str, ...] = ()
    priority: int = 5
    complexity: int = 3
    required_tools: tuple[str, ...] = ()
    resource_locks: tuple[str, ...] = ()
    expected_deliverables: tuple[str, ...] = ("summary",)
    input_context: dict[str, Any] = field(default_factory=dict)
    idempotent: bool = True
    requires_approval: bool = False
    approval_action_summary: str = ""
    verification_policy: str | None = None
    max_attempts: int = 2
    timeout_seconds: float = 60.0
    estimated_tokens: int = 2_000
    estimated_cost_usd: float = 0.02
    dedup_key: str | None = None

    def __post_init__(self) -> None:
        require_id(self.package_id, "package_id")
        require_bounded_text(self.title, "title", maximum=240)
        require_bounded_text(self.description, "description", maximum=4000)
        require_role(self.specialist_role, "specialist_role")
        require_strict_int(self.priority, "priority", minimum=1, maximum=10)
        require_strict_int(self.complexity, "complexity", minimum=1, maximum=7)
        require_strict_int(self.max_attempts, "max_attempts", minimum=1, maximum=5)
        require_finite_float(self.timeout_seconds, "timeout_seconds", minimum=0.1, maximum=3600.0)
        require_strict_int(self.estimated_tokens, "estimated_tokens", minimum=1, maximum=2_000_000)
        require_finite_float(self.estimated_cost_usd, "estimated_cost_usd", minimum=0.0, maximum=100.0)
        if len(self.depends_on) > MAX_DEPENDENCIES_PER_PACKAGE:
            raise OrchestrationError(f"depends_on cannot exceed {MAX_DEPENDENCIES_PER_PACKAGE} entries.")
        if len(set(self.depends_on)) != len(self.depends_on):
            raise OrchestrationError(f"Package '{self.package_id}' has duplicate dependencies.")
        if self.package_id in self.depends_on:
            raise OrchestrationError(f"Package '{self.package_id}' cannot depend on itself.")
        for dep in self.depends_on:
            require_id(dep, "depends_on entry")
        if self.dedup_key is not None:
            require_bounded_text(self.dedup_key, "dedup_key", maximum=160)
        if not isinstance(self.input_context, dict):
            raise OrchestrationError("input_context must be a dict.")
        safe_json_dumps(self.input_context)

    def to_dict(self) -> dict[str, Any]:
        return {
            "package_id": self.package_id,
            "title": self.title,
            "description": self.description,
            "specialist_role": self.specialist_role,
            "depends_on": list(self.depends_on),
            "priority": self.priority,
            "complexity": self.complexity,
            "required_tools": list(self.required_tools),
            "resource_locks": list(self.resource_locks),
            "expected_deliverables": list(self.expected_deliverables),
            "input_context": dict(self.input_context),
            "idempotent": self.idempotent,
            "requires_approval": self.requires_approval,
            "approval_action_summary": self.approval_action_summary,
            "verification_policy": self.verification_policy,
            "max_attempts": self.max_attempts,
            "timeout_seconds": self.timeout_seconds,
            "estimated_tokens": self.estimated_tokens,
            "estimated_cost_usd": self.estimated_cost_usd,
            "dedup_key": self.dedup_key,
        }


def validate_dag(packages: Sequence[TaskPackage]) -> list[str]:
    """Validate uniqueness, references, and acyclicity. Returns topological order."""
    if not packages:
        raise OrchestrationError("Mission must contain at least one task package.")
    if len(packages) > MAX_MISSION_PACKAGES:
        raise OrchestrationError(f"Mission exceeds maximum of {MAX_MISSION_PACKAGES} packages.")

    by_id: dict[str, TaskPackage] = {}
    for pkg in packages:
        if pkg.package_id in by_id:
            raise OrchestrationError(f"Duplicate package_id: {pkg.package_id}")
        by_id[pkg.package_id] = pkg

    in_degree: dict[str, int] = {pkg.package_id: 0 for pkg in packages}
    dependents: dict[str, list[str]] = {pkg.package_id: [] for pkg in packages}
    for pkg in packages:
        for dep in pkg.depends_on:
            if dep not in by_id:
                raise OrchestrationError(f"Package '{pkg.package_id}' depends on unknown package '{dep}'.")
            dependents[dep].append(pkg.package_id)
            in_degree[pkg.package_id] += 1

    queue: deque[str] = deque(sorted(pid for pid, deg in in_degree.items() if deg == 0))
    order: list[str] = []
    while queue:
        current = queue.popleft()
        order.append(current)
        for nxt in sorted(dependents[current]):
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                queue.append(nxt)

    if len(order) != len(packages):
        raise OrchestrationError("Mission dependency graph contains a cycle.")
    return order


@dataclass(frozen=True)
class TaskResult:
    package_id: str
    worker_id: str
    specialist_role: str
    status: str
    summary: str
    deliverables: dict[str, Any] = field(default_factory=dict)
    sources: list[dict[str, Any]] = field(default_factory=list)
    test_evidence: dict[str, Any] | None = None
    proposed_actions: list[dict[str, Any]] = field(default_factory=list)
    tokens_used: int = 0
    cost_usd: float = 0.0
    duration_ms: float = 0.0
    provider_used: str = ""
    error_code: str | None = None
    error_message: str | None = None
    retryable: bool = False
    execution_authority: str = "none"
    proposed_actions_untrusted: bool = True

    def to_dict(self) -> dict[str, Any]:
        # Always enforce the non-authorizing safety boundary on serialization.
        return {
            "contract_version": CONTRACT_VERSION,
            "package_id": self.package_id,
            "worker_id": self.worker_id,
            "specialist_role": self.specialist_role,
            "status": self.status,
            "summary": self.summary[:MAX_TEXT_LENGTH],
            "deliverables": dict(self.deliverables),
            "sources": list(self.sources),
            "test_evidence": dict(self.test_evidence) if isinstance(self.test_evidence, dict) else None,
            "proposed_actions": list(self.proposed_actions),
            "tokens_used": max(0, int(self.tokens_used)),
            "cost_usd": max(0.0, float(self.cost_usd)),
            "duration_ms": max(0.0, float(self.duration_ms)),
            "provider_used": self.provider_used,
            "error_code": self.error_code,
            "error_message": self.error_message[:1000] if isinstance(self.error_message, str) else None,
            "retryable": bool(self.retryable),
            "execution_authority": "none",
            "proposed_actions_untrusted": True,
        }


@dataclass(frozen=True)
class VerificationReport:
    verification_id: str
    mission_id: str
    package_id: str
    status: str
    quality_score: float
    checks: dict[str, Any]
    issues: list[str]
    conflicts: list[dict[str, Any]]
    duplicates: list[str]
    escalate: bool
    verified_at: str
    reviewer: str = "independent_verifier"

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_version": CONTRACT_VERSION,
            "verification_id": self.verification_id,
            "mission_id": self.mission_id,
            "package_id": self.package_id,
            "status": self.status,
            "quality_score": round(self.quality_score, 4),
            "checks": dict(self.checks),
            "issues": list(self.issues),
            "conflicts": list(self.conflicts),
            "duplicates": list(self.duplicates),
            "escalate": self.escalate,
            "verified_at": self.verified_at,
            "reviewer": self.reviewer,
            "score_is_heuristic": True,
        }


@dataclass(frozen=True)
class CheckpointRecord:
    checkpoint_id: str
    mission_id: str
    package_id: str | None
    label: str
    state_snapshot: dict[str, Any]
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_version": CONTRACT_VERSION,
            "checkpoint_id": self.checkpoint_id,
            "mission_id": self.mission_id,
            "package_id": self.package_id,
            "label": self.label,
            "state_snapshot": dict(self.state_snapshot),
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class ApprovalRequestRecord:
    approval_id: str
    mission_id: str
    package_id: str
    action_summary: str
    confirmation_digest: str
    status: str
    requested_at: str
    expires_at: str
    decided_at: str | None = None
    decided_by: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_version": CONTRACT_VERSION,
            "approval_id": self.approval_id,
            "mission_id": self.mission_id,
            "package_id": self.package_id,
            "action_summary": self.action_summary,
            "confirmation_digest": self.confirmation_digest,
            "status": self.status,
            "requested_at": self.requested_at,
            "expires_at": self.expires_at,
            "decided_at": self.decided_at,
            "decided_by": self.decided_by,
        }


@dataclass(frozen=True)
class ArtifactRecord:
    artifact_id: str
    mission_id: str
    package_id: str
    name: str
    content_type: str
    content_sha256: str
    content: dict[str, Any]
    allowed_roles: tuple[str, ...]
    version: int
    created_at: str

    def to_dict(self, *, include_content: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {
            "contract_version": CONTRACT_VERSION,
            "artifact_id": self.artifact_id,
            "mission_id": self.mission_id,
            "package_id": self.package_id,
            "name": self.name,
            "content_type": self.content_type,
            "content_sha256": self.content_sha256,
            "allowed_roles": list(self.allowed_roles),
            "version": self.version,
            "created_at": self.created_at,
        }
        if include_content:
            data["content"] = dict(self.content)
        return data


@dataclass(frozen=True)
class MissionMetrics:
    wall_clock_ms: float = 0.0
    total_worker_ms: float = 0.0
    speedup_factor: float = 1.0
    peak_concurrency: int = 0
    total_retries: int = 0
    rate_limit_waits: int = 0
    reassignments: int = 0
    tokens_used: int = 0
    cost_usd: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "wall_clock_ms": round(self.wall_clock_ms, 2),
            "total_worker_ms": round(self.total_worker_ms, 2),
            "speedup_factor": round(self.speedup_factor, 3),
            "peak_concurrency": self.peak_concurrency,
            "total_retries": self.total_retries,
            "rate_limit_waits": self.rate_limit_waits,
            "reassignments": self.reassignments,
            "tokens_used": self.tokens_used,
            "cost_usd": round(self.cost_usd, 6),
        }


@dataclass(frozen=True)
class MissionSnapshot:
    mission_id: str
    account_id: str
    goal: str
    state: str
    progress_percent: float
    package_counts: dict[str, int]
    verified_count: int
    total_packages: int
    metrics: dict[str, Any]
    consolidated_deliverable: dict[str, Any] | None
    pending_approvals: list[dict[str, Any]]
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_version": CONTRACT_VERSION,
            "mission_id": self.mission_id,
            "account_id": self.account_id,
            "goal": self.goal,
            "state": self.state,
            "progress_percent": round(self.progress_percent, 1),
            "package_counts": dict(self.package_counts),
            "verified_count": self.verified_count,
            "total_packages": self.total_packages,
            "metrics": dict(self.metrics),
            "consolidated_deliverable": (
                dict(self.consolidated_deliverable)
                if isinstance(self.consolidated_deliverable, dict)
                else None
            ),
            "pending_approvals": list(self.pending_approvals),
            "updated_at": self.updated_at,
            "execution_authority": "none",
        }
