"""CHERRY AI Part 3 — Multi-Agent Orchestration & Productivity Engine.

This package provides a durable, dependency-aware, parallel multi-agent
workforce architecture that coordinates with:
- Part 1 (intelligence, reasoning, model routing, memory) via explicit seams
- Part 2 (screen observation, device execution, signed receipts) via proposals
- Part 4 (identity, account isolation, quotas, deployment) via authenticated APIs

No module in this package grants execution authority over operating-system or
external actions. All consequential actions remain gated by approvals and
CHERRY AI's existing AgentRuntime.
"""
from .contracts import (
    CONTRACT_VERSION,
    MissionState,
    TaskState,
    VerificationStatus,
    ApprovalStatus,
    SpecialistProfile,
    TaskPackage,
    TaskResult,
    VerificationReport,
    CheckpointRecord,
    ApprovalRequestRecord,
    ArtifactRecord,
    MissionMetrics,
    MissionSnapshot,
    validate_dag,
)
from .registry import SpecialistRegistry, create_default_registry
from .allocator import (
    AllocatorMetrics,
    AllocationDecision,
    IntelligentAllocator,
    ProviderCandidate,
    Part1RoutingAdapter,
    WorkerPerformance,
)

__all__ = [
    "CONTRACT_VERSION",
    "MissionState",
    "TaskState",
    "VerificationStatus",
    "ApprovalStatus",
    "SpecialistProfile",
    "TaskPackage",
    "TaskResult",
    "VerificationReport",
    "CheckpointRecord",
    "ApprovalRequestRecord",
    "ArtifactRecord",
    "MissionMetrics",
    "MissionSnapshot",
    "validate_dag",
    "SpecialistRegistry",
    "create_default_registry",
    "AllocatorMetrics",
    "AllocationDecision",
    "IntelligentAllocator",
    "ProviderCandidate",
    "Part1RoutingAdapter",
    "WorkerPerformance",
]
