"""Extensible specialist workforce registry for CHERRY AI Part 3.

Ships with 7 core specialist roles and allows registering new roles at runtime
without modifying the orchestrator or scheduler.
"""
from __future__ import annotations

import threading
from typing import Any, Mapping, Sequence

from .contracts import (
    OrchestrationError,
    PermissionDeniedError,
    SpecialistProfile,
    TaskPackage,
)

CORE_SPECIALIST_PROFILES: tuple[SpecialistProfile, ...] = (
    SpecialistProfile(
        role="researcher",
        display_name="Research Specialist",
        description="Conducts bounded multi-source research, gathers verifiable citations, and flags contradictions.",
        responsibilities=(
            "Gather primary and secondary HTTPS sources",
            "Extract attributed evidence snippets",
            "Flag conflicting claims across sources",
        ),
        allowed_tools=("browser.research_public_web", "browser.search_products", "artifact.read", "artifact.write"),
        default_task_category="research",
        required_modalities=("text",),
        preferred_reasoning_tier="standard",
        max_concurrent=4,
        default_timeout_seconds=120.0,
        max_tokens_per_task=24_000,
        max_cost_usd_per_task=0.40,
        requires_approval_for_writes=True,
        input_contract=("goal", "queries", "context"),
        output_contract=("summary", "deliverables", "sources"),
        verification_policy="research",
    ),
    SpecialistProfile(
        role="software_engineer",
        display_name="Software Engineering Specialist",
        description="Analyzes repositories, designs architectures, identifies defects, and plans multi-module fixes.",
        responsibilities=(
            "Analyze codebase structure and dependencies",
            "Design clean, minimal architectural changes",
            "Coordinate parallel implementation packages",
        ),
        allowed_tools=("repo.read", "repo.diff", "artifact.read", "artifact.write"),
        default_task_category="coding",
        required_modalities=("text",),
        preferred_reasoning_tier="high",
        max_concurrent=3,
        default_timeout_seconds=180.0,
        max_tokens_per_task=32_000,
        max_cost_usd_per_task=0.80,
        requires_approval_for_writes=True,
        input_contract=("goal", "repo_context", "constraints"),
        output_contract=("summary", "deliverables", "proposed_actions"),
        verification_policy="consistency",
    ),
    SpecialistProfile(
        role="coder_tester",
        display_name="Coding and Testing Specialist",
        description="Implements scoped code changes in isolated contexts and produces verified test evidence.",
        responsibilities=(
            "Generate bounded patches with resource locks",
            "Run targeted unit and integration tests",
            "Report failures and regression evidence honestly",
        ),
        allowed_tools=("repo.read", "repo.patch", "repo.diff", "tests.run", "artifact.read", "artifact.write"),
        default_task_category="coding",
        required_modalities=("text",),
        preferred_reasoning_tier="high",
        max_concurrent=3,
        default_timeout_seconds=240.0,
        max_tokens_per_task=32_000,
        max_cost_usd_per_task=0.80,
        requires_approval_for_writes=True,
        input_contract=("goal", "target_files", "acceptance_criteria"),
        output_contract=("summary", "deliverables", "test_evidence"),
        verification_policy="coding",
    ),
    SpecialistProfile(
        role="data_analyst",
        display_name="Data Analysis Specialist",
        description="Structures data, compares metrics, verifies calculations, and produces evidence-backed tables.",
        responsibilities=(
            "Normalize structured datasets and comparisons",
            "Compute summary statistics and trade-offs",
            "Validate numerical consistency across artifacts",
        ),
        allowed_tools=("artifact.read", "artifact.write", "data.analyze"),
        default_task_category="analysis",
        required_modalities=("text",),
        preferred_reasoning_tier="standard",
        max_concurrent=3,
        default_timeout_seconds=120.0,
        max_tokens_per_task=20_000,
        max_cost_usd_per_task=0.40,
        requires_approval_for_writes=True,
        input_contract=("goal", "datasets", "metrics"),
        output_contract=("summary", "deliverables"),
        verification_policy="consistency",
    ),
    SpecialistProfile(
        role="writer",
        display_name="Writing and Documentation Specialist",
        description="Synthesizes verified research and technical outputs into clear reports and documentation.",
        responsibilities=(
            "Draft cohesive final deliverables from verified inputs",
            "Maintain consistent structure and citations",
            "Flag missing or unverified upstream evidence",
        ),
        allowed_tools=("artifact.read", "artifact.write", "docs.draft"),
        default_task_category="creative",
        required_modalities=("text",),
        preferred_reasoning_tier="standard",
        max_concurrent=3,
        default_timeout_seconds=120.0,
        max_tokens_per_task=24_000,
        max_cost_usd_per_task=0.45,
        requires_approval_for_writes=True,
        input_contract=("goal", "source_artifacts", "format"),
        output_contract=("summary", "deliverables"),
        verification_policy="consistency",
    ),
    SpecialistProfile(
        role="productivity",
        display_name="Productivity and Project Management Specialist",
        description="Manages multi-stage plans, milestones, schedules, connector drafts, and progress tracking.",
        responsibilities=(
            "Decompose projects into milestones and owners",
            "Draft email/calendar/drive actions for approval",
            "Track blockers, risks, and deadlines",
        ),
        allowed_tools=("connector.gmail.read", "connector.calendar.read", "connector.drive.read", "artifact.read", "artifact.write"),
        default_task_category="planning",
        required_modalities=("text",),
        preferred_reasoning_tier="standard",
        max_concurrent=2,
        default_timeout_seconds=90.0,
        max_tokens_per_task=16_000,
        max_cost_usd_per_task=0.30,
        requires_approval_for_writes=True,
        input_contract=("goal", "schedule_context", "constraints"),
        output_contract=("summary", "deliverables", "proposed_actions"),
        verification_policy="consistency",
    ),
    SpecialistProfile(
        role="device_operator",
        display_name="Computer/Device Operation Specialist",
        description="Prepares safe, approval-gated Windows/Android/browser action proposals for Part 2 execution.",
        responsibilities=(
            "Translate verified goals into bounded device action proposals",
            "Specify verification expectations and rollback guidance",
            "Never bypass AgentRuntime approvals or signed receipts",
        ),
        allowed_tools=("device.plan_proposal", "screen.request_context", "artifact.read", "artifact.write"),
        default_task_category="computer_use",
        required_modalities=("text", "vision"),
        preferred_reasoning_tier="high",
        max_concurrent=2,
        default_timeout_seconds=90.0,
        max_tokens_per_task=12_000,
        max_cost_usd_per_task=0.30,
        requires_approval_for_writes=True,
        input_contract=("goal", "target_platform", "context"),
        output_contract=("summary", "deliverables", "proposed_actions"),
        verification_policy="device",
    ),
)


class SpecialistRegistry:
    """Thread-safe registry for specialist profiles and permission checks."""

    def __init__(self, profiles: Sequence[SpecialistProfile] = ()) -> None:
        self._lock = threading.RLock()
        self._profiles: dict[str, SpecialistProfile] = {}
        for profile in profiles:
            self.register(profile)

    def register(self, profile: SpecialistProfile, *, replace: bool = False) -> SpecialistProfile:
        if not isinstance(profile, SpecialistProfile):
            raise OrchestrationError("Specialist profile must be a SpecialistProfile instance.")
        with self._lock:
            if profile.role in self._profiles and not replace:
                raise OrchestrationError(f"Specialist role '{profile.role}' is already registered.")
            self._profiles[profile.role] = profile
            return profile

    def get(self, role: str) -> SpecialistProfile:
        with self._lock:
            profile = self._profiles.get(role)
            if profile is None:
                raise OrchestrationError(f"Unknown specialist role: '{role}'.")
            return profile

    def has_role(self, role: str) -> bool:
        with self._lock:
            return role in self._profiles

    def list_profiles(self) -> list[SpecialistProfile]:
        with self._lock:
            return [self._profiles[key] for key in sorted(self._profiles)]

    def validate_package_permissions(self, package: TaskPackage) -> SpecialistProfile:
        """Fail closed if the role is unknown or requests disallowed tools."""
        profile = self.get(package.specialist_role)
        allowed = set(profile.allowed_tools)
        disallowed = [tool for tool in package.required_tools if tool not in allowed]
        if disallowed:
            raise PermissionDeniedError(
                f"Specialist '{profile.role}' is not permitted to use tools: {', '.join(disallowed)}."
            )
        if package.estimated_tokens > profile.max_tokens_per_task:
            raise OrchestrationError(
                f"Package '{package.package_id}' token estimate exceeds limit for '{profile.role}'."
            )
        if package.estimated_cost_usd > profile.max_cost_usd_per_task:
            raise OrchestrationError(
                f"Package '{package.package_id}' cost estimate exceeds limit for '{profile.role}'."
            )
        return profile

    def check_output_contract(self, role: str, result_payload: Mapping[str, Any]) -> list[str]:
        profile = self.get(role)
        missing: list[str] = []
        for field_name in profile.output_contract:
            value = result_payload.get(field_name)
            if value is None or (isinstance(value, (str, list, dict)) and len(value) == 0):
                missing.append(field_name)
        return missing


def create_default_registry() -> SpecialistRegistry:
    """Create a registry pre-populated with CHERRY AI's 7 core specialist roles."""
    return SpecialistRegistry(CORE_SPECIALIST_PROFILES)
