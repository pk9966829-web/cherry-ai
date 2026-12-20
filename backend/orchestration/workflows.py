"""Substantial end-to-end productivity workflow templates for CHERRY AI Part 3.

Each workflow builder produces a dependency-aware DAG of substantial work
packages designed to maximize safe parallel execution across the 7 specialist
roles.
"""
from __future__ import annotations

from typing import Any, Callable, Mapping

from .contracts import OrchestrationError, TaskPackage


def _deep_research_report(goal: str, params: Mapping[str, Any]) -> list[TaskPackage]:
    topic = str(params.get("topic") or goal)[:400]
    return [
        TaskPackage(
            package_id="res_primary",
            title="Primary source research",
            description=f"Collect primary HTTPS documentation and official sources on: {topic}",
            specialist_role="researcher",
            priority=8,
            complexity=4,
            required_tools=("browser.research_public_web", "artifact.write"),
            expected_deliverables=("primary_sources",),
            verification_policy="research",
        ),
        TaskPackage(
            package_id="res_benchmarks",
            title="Benchmarks and comparison research",
            description=f"Gather quantitative benchmarks and comparative evidence for: {topic}",
            specialist_role="researcher",
            priority=8,
            complexity=4,
            required_tools=("browser.research_public_web", "artifact.write"),
            expected_deliverables=("benchmark_sources",),
            verification_policy="research",
        ),
        TaskPackage(
            package_id="res_counter_evidence",
            title="Limitations and counter-evidence research",
            description=f"Identify risks, criticisms, and contradictory findings for: {topic}",
            specialist_role="researcher",
            priority=7,
            complexity=4,
            required_tools=("browser.research_public_web", "artifact.write"),
            expected_deliverables=("risk_sources",),
            verification_policy="research",
        ),
        TaskPackage(
            package_id="analyze_evidence",
            title="Synthesize comparative metrics",
            description="Compare gathered sources and compute structured trade-off metrics.",
            specialist_role="data_analyst",
            depends_on=("res_primary", "res_benchmarks", "res_counter_evidence"),
            priority=7,
            complexity=4,
            required_tools=("artifact.read", "data.analyze", "artifact.write"),
            expected_deliverables=("comparison_matrix",),
            verification_policy="consistency",
        ),
        TaskPackage(
            package_id="write_report",
            title="Draft verified executive report",
            description="Consolidate verified findings, citations, and open uncertainties into one report.",
            specialist_role="writer",
            depends_on=("analyze_evidence",),
            priority=6,
            complexity=3,
            required_tools=("artifact.read", "docs.draft", "artifact.write"),
            expected_deliverables=("final_report",),
            verification_policy="consistency",
        ),
    ]


def _repo_multi_fix(goal: str, params: Mapping[str, Any]) -> list[TaskPackage]:
    modules = params.get("modules") or ["auth", "scheduler", "api"]
    if not isinstance(modules, list) or not modules:
        modules = ["module_a", "module_b"]
    packages: list[TaskPackage] = [
        TaskPackage(
            package_id="analyze_repo",
            title="Analyze repository and isolate independent fixes",
            description=f"Inspect codebase for: {goal}",
            specialist_role="software_engineer",
            priority=9,
            complexity=5,
            required_tools=("repo.read", "repo.diff", "artifact.write"),
            expected_deliverables=("fix_plan",),
            verification_policy="consistency",
        ),
    ]
    fix_ids: list[str] = []
    for idx, mod in enumerate(modules[:6], start=1):
        mod_name = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in str(mod))[:32] or f"mod_{idx}"
        pkg_id = f"fix_{mod_name}"
        fix_ids.append(pkg_id)
        packages.append(TaskPackage(
            package_id=pkg_id,
            title=f"Implement and test fix for {mod_name}",
            description=f"Apply bounded fix and run targeted tests for module '{mod_name}'.",
            specialist_role="coder_tester",
            depends_on=("analyze_repo",),
            priority=8,
            complexity=5,
            required_tools=("repo.read", "repo.patch", "tests.run", "artifact.write"),
            resource_locks=(f"repo:{mod_name}",),
            expected_deliverables=("patch_summary", "test_report"),
            verification_policy="coding",
        ))
    packages.append(TaskPackage(
        package_id="review_fixes",
        title="Cross-review consolidated fixes and test evidence",
        description="Review all module patches, confirm test passes, and prepare release summary.",
        specialist_role="writer",
        depends_on=tuple(fix_ids),
        priority=6,
        complexity=3,
        required_tools=("artifact.read", "docs.draft", "artifact.write"),
        expected_deliverables=("fix_summary_report",),
        verification_policy="consistency",
    ))
    return packages


def _parallel_feature_dev(goal: str, params: Mapping[str, Any]) -> list[TaskPackage]:
    feature = str(params.get("feature") or goal)[:300]
    return [
        TaskPackage(
            package_id="arch_spec",
            title="Design feature architecture and interfaces",
            description=f"Define contracts and component boundaries for: {feature}",
            specialist_role="software_engineer",
            priority=9,
            complexity=5,
            required_tools=("repo.read", "artifact.write"),
            expected_deliverables=("architecture_spec",),
            verification_policy="consistency",
        ),
        TaskPackage(
            package_id="impl_backend",
            title="Implement backend module and unit tests",
            description=f"Implement backend logic and tests for: {feature}",
            specialist_role="coder_tester",
            depends_on=("arch_spec",),
            priority=8,
            complexity=5,
            required_tools=("repo.read", "repo.patch", "tests.run", "artifact.write"),
            resource_locks=("repo:backend",),
            expected_deliverables=("backend_patch",),
            verification_policy="coding",
        ),
        TaskPackage(
            package_id="impl_frontend",
            title="Implement UI integration and tests",
            description=f"Implement frontend integration and tests for: {feature}",
            specialist_role="coder_tester",
            depends_on=("arch_spec",),
            priority=8,
            complexity=4,
            required_tools=("repo.read", "repo.patch", "tests.run", "artifact.write"),
            resource_locks=("repo:frontend",),
            expected_deliverables=("frontend_patch",),
            verification_policy="coding",
        ),
        TaskPackage(
            package_id="research_edge_cases",
            title="Research security and edge-case best practices",
            description=f"Verify security guidelines and edge cases for: {feature}",
            specialist_role="researcher",
            depends_on=("arch_spec",),
            priority=7,
            complexity=3,
            required_tools=("browser.research_public_web", "artifact.write"),
            expected_deliverables=("edge_case_sources",),
            verification_policy="research",
        ),
        TaskPackage(
            package_id="analyze_perf",
            title="Evaluate latency and cost impact",
            description=f"Estimate resource usage and latency trade-offs for: {feature}",
            specialist_role="data_analyst",
            depends_on=("arch_spec",),
            priority=6,
            complexity=3,
            required_tools=("artifact.read", "data.analyze", "artifact.write"),
            expected_deliverables=("perf_estimate",),
            verification_policy="consistency",
        ),
        TaskPackage(
            package_id="write_docs",
            title="Draft documentation and rollout guide",
            description=f"Write developer docs and release checklist for: {feature}",
            specialist_role="writer",
            depends_on=("impl_backend", "impl_frontend", "research_edge_cases", "analyze_perf"),
            priority=5,
            complexity=3,
            required_tools=("artifact.read", "docs.draft", "artifact.write"),
            expected_deliverables=("documentation",),
            verification_policy="consistency",
        ),
    ]


def _cross_surface_mission(goal: str, params: Mapping[str, Any]) -> list[TaskPackage]:
    """Full 7-specialist workflow including approval-gated device handoff."""
    return [
        TaskPackage(
            package_id="ws_research",
            title="Research background context",
            description=f"Gather public verified evidence for: {goal}",
            specialist_role="researcher",
            priority=8,
            complexity=3,
            required_tools=("browser.research_public_web", "artifact.write"),
            expected_deliverables=("research_notes",),
            verification_policy="research",
        ),
        TaskPackage(
            package_id="ws_architecture",
            title="Analyze technical requirements",
            description=f"Define technical scope and integration steps for: {goal}",
            specialist_role="software_engineer",
            priority=8,
            complexity=4,
            required_tools=("repo.read", "artifact.write"),
            expected_deliverables=("technical_plan",),
            verification_policy="consistency",
        ),
        TaskPackage(
            package_id="ws_coding",
            title="Prepare verified code changes",
            description=f"Produce tested patch recommendations for: {goal}",
            specialist_role="coder_tester",
            priority=8,
            complexity=4,
            required_tools=("repo.read", "tests.run", "artifact.write"),
            resource_locks=("repo:mission_patch",),
            expected_deliverables=("code_patch",),
            verification_policy="coding",
        ),
        TaskPackage(
            package_id="ws_data",
            title="Analyze KPIs and cost trade-offs",
            description=f"Evaluate quantitative metrics and budgets for: {goal}",
            specialist_role="data_analyst",
            priority=7,
            complexity=3,
            required_tools=("data.analyze", "artifact.write"),
            expected_deliverables=("metrics_summary",),
            verification_policy="consistency",
        ),
        TaskPackage(
            package_id="ws_project",
            title="Build milestone and schedule plan",
            description=f"Create execution milestones and risk register for: {goal}",
            specialist_role="productivity",
            priority=7,
            complexity=3,
            required_tools=("artifact.write",),
            expected_deliverables=("milestone_plan",),
            verification_policy="consistency",
        ),
        TaskPackage(
            package_id="ws_draft_brief",
            title="Draft executive briefing",
            description=f"Prepare structured stakeholder summary for: {goal}",
            specialist_role="writer",
            priority=7,
            complexity=3,
            required_tools=("docs.draft", "artifact.write"),
            expected_deliverables=("briefing_draft",),
            verification_policy="consistency",
        ),
        TaskPackage(
            package_id="ws_device_handoff",
            title="Prepare approval-gated device execution proposal",
            description="Prepare bounded device actions for Part 2 AgentRuntime execution.",
            specialist_role="device_operator",
            priority=6,
            complexity=3,
            required_tools=("device.plan_proposal", "artifact.write"),
            requires_approval=True,
            approval_action_summary="Approve handoff of device action proposals to AgentRuntime",
            expected_deliverables=("device_proposal",),
            verification_policy="device",
        ),
    ]


WORKFLOW_BUILDERS: dict[str, Callable[[str, Mapping[str, Any]], list[TaskPackage]]] = {
    "deep_research_report": _deep_research_report,
    "repo_multi_fix": _repo_multi_fix,
    "parallel_feature_dev": _parallel_feature_dev,
    "cross_surface_mission": _cross_surface_mission,
}


def list_workflows() -> list[dict[str, str]]:
    return [
        {"name": "deep_research_report", "description": "Parallel multi-source research, data synthesis, and verified executive report."},
        {"name": "repo_multi_fix", "description": "Analyze a repository and run independent locked module fixes with test verification."},
        {"name": "parallel_feature_dev", "description": "Architecture spec followed by parallel backend, frontend, research, perf, and docs."},
        {"name": "cross_surface_mission", "description": "7-specialist parallel mission with approval-gated Part 2 device handoff."},
    ]


def build_workflow_packages(workflow_name: str, goal: str, params: Mapping[str, Any] | None = None) -> list[TaskPackage]:
    builder = WORKFLOW_BUILDERS.get(workflow_name)
    if builder is None:
        raise OrchestrationError(f"Unknown workflow template: '{workflow_name}'.")
    return builder(goal, params or {})
