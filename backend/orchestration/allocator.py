"""Intelligent task allocation with a clean Part 1 routing integration seam.

Coordinates specialist + provider selection using:
- Task type, complexity, and required modalities
- Provider capability metadata, latency, cost ceilings, and availability
- Live worker performance history (success rate, latency, failure streaks)
- Current active load / compute budget

Does NOT implement a competing AI brain or model router. When Part 1's
``intelligence_policy`` module is available, its profiling and ranking
functions are invoked directly through ``Part1RoutingAdapter``.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from .contracts import OrchestrationError, SpecialistProfile, TaskPackage

_REASONING_RANK = {"low": 1, "standard": 2, "high": 3}
_LATENCY_RANK = {"fast": 3, "balanced": 2, "slow": 1}


@dataclass(frozen=True)
class ProviderCandidate:
    name: str
    model: str
    tasks: tuple[str, ...] = ("all",)
    modalities: tuple[str, ...] = ("text",)
    reasoning_tier: str = "standard"
    latency_tier: str = "balanced"
    cost_usd_per_1k_tokens: float = 0.002
    priority: int = 0
    available: bool = True
    max_concurrent: int = 4


@dataclass
class WorkerPerformance:
    completed: int = 0
    failed: int = 0
    rate_limited: int = 0
    avg_latency_ms: float = 0.0
    consecutive_failures: int = 0
    last_failure_at: float = 0.0
    cooldown_until: float = 0.0
    active_tasks: int = 0
    total_tokens: int = 0
    total_cost_usd: float = 0.0

    @property
    def success_rate(self) -> float:
        # Bayesian shrinkage toward neutral prior (0.7) for small samples.
        total = self.completed + self.failed
        return (self.completed + 1.4) / (total + 2.0)

    def is_healthy(self, now_monotonic: float | None = None) -> bool:
        now = time.monotonic() if now_monotonic is None else now_monotonic
        return now >= self.cooldown_until


@dataclass(frozen=True)
class AllocatorMetrics:
    provider_name: str
    model: str
    score: float
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class AllocationDecision:
    package_id: str
    specialist_role: str
    selected_provider: str | None
    selected_model: str | None
    fallback_providers: tuple[str, ...]
    part1_profile: dict[str, Any]
    ranking: tuple[AllocatorMetrics, ...]
    execution_authority: str = "none"

    def to_dict(self) -> dict[str, Any]:
        return {
            "package_id": self.package_id,
            "specialist_role": self.specialist_role,
            "selected_provider": self.selected_provider,
            "selected_model": self.selected_model,
            "fallback_providers": list(self.fallback_providers),
            "part1_profile": dict(self.part1_profile),
            "ranking": [
                {
                    "provider_name": r.provider_name,
                    "model": r.model,
                    "score": round(r.score, 4),
                    "reasons": list(r.reasons),
                }
                for r in self.ranking
            ],
            "execution_authority": "none",
        }


class Part1RoutingAdapter:
    """Optional bridge to Part 1's ``intelligence_policy`` module.

    If ``classify_fn`` / ``rank_fn`` are supplied (or importable from Part 1),
    they are used directly. Otherwise returns minimal deterministic metadata.
    """

    def __init__(
        self,
        *,
        classify_fn: Callable[[str], Mapping[str, Any]] | None = None,
        rank_fn: Callable[..., Sequence[Any]] | None = None,
    ) -> None:
        self._classify_fn = classify_fn
        self._rank_fn = rank_fn
        if self._classify_fn is None or self._rank_fn is None:
            try:
                import intelligence_policy  # type: ignore[import-not-found]
                if self._classify_fn is None and hasattr(intelligence_policy, "classify_task"):
                    self._classify_fn = intelligence_policy.classify_task
                if self._rank_fn is None and hasattr(intelligence_policy, "order_provider_candidates"):
                    self._rank_fn = intelligence_policy.order_provider_candidates
            except ImportError:
                pass

    @property
    def part1_connected(self) -> bool:
        return self._classify_fn is not None

    def profile_task(self, package: TaskPackage, profile: SpecialistProfile) -> dict[str, Any]:
        if self._classify_fn is not None:
            try:
                result = dict(self._classify_fn(f"{package.title}\n{package.description}"))
                result.setdefault("source", "part1_intelligence_policy")
                return result
            except Exception:
                pass
        reasoning_tier = "high" if package.complexity >= 5 else profile.preferred_reasoning_tier
        return {
            "category": profile.default_task_category,
            "complexity_score": package.complexity,
            "reasoning_tier": reasoning_tier,
            "latency_tier": "fast" if package.priority >= 8 else "balanced",
            "modalities": list(profile.required_modalities),
            "source": "part3_metadata_fallback",
        }


class IntelligentAllocator:
    """Scores and assigns `(specialist, provider)` pairs with live health tracking."""

    def __init__(
        self,
        providers: Sequence[ProviderCandidate] = (),
        *,
        part1_adapter: Part1RoutingAdapter | None = None,
        default_cost_ceiling_per_1k: float = 0.05,
        cooldown_base_seconds: float = 5.0,
        cooldown_max_seconds: float = 120.0,
    ) -> None:
        self._lock = threading.RLock()
        self._providers: list[ProviderCandidate] = list(providers)
        self._part1 = part1_adapter or Part1RoutingAdapter()
        self._default_cost_ceiling = default_cost_ceiling_per_1k
        self._cooldown_base = cooldown_base_seconds
        self._cooldown_max = cooldown_max_seconds
        self._provider_perf: dict[str, WorkerPerformance] = {}
        self._role_perf: dict[str, WorkerPerformance] = {}

    def register_provider(self, candidate: ProviderCandidate) -> None:
        with self._lock:
            self._providers = [p for p in self._providers if p.name != candidate.name]
            self._providers.append(candidate)

    def list_providers(self) -> list[ProviderCandidate]:
        with self._lock:
            return list(self._providers)

    def record_start(self, provider_name: str | None, role: str) -> None:
        with self._lock:
            if provider_name:
                self._provider_perf.setdefault(provider_name, WorkerPerformance()).active_tasks += 1
            self._role_perf.setdefault(role, WorkerPerformance()).active_tasks += 1

    def record_outcome(
        self,
        *,
        provider_name: str | None,
        role: str,
        success: bool,
        latency_ms: float = 0.0,
        tokens_used: int = 0,
        cost_usd: float = 0.0,
        rate_limited: bool = False,
        cooldown_seconds: float | None = None,
    ) -> None:
        now = time.monotonic()
        with self._lock:
            targets: list[WorkerPerformance] = [self._role_perf.setdefault(role, WorkerPerformance())]
            if provider_name:
                targets.append(self._provider_perf.setdefault(provider_name, WorkerPerformance()))
            for perf in targets:
                perf.active_tasks = max(0, perf.active_tasks - 1)
                perf.total_tokens += max(0, int(tokens_used))
                perf.total_cost_usd += max(0.0, float(cost_usd))
                if latency_ms > 0:
                    prev = perf.completed + perf.failed
                    perf.avg_latency_ms = (
                        latency_ms if prev == 0 else ((perf.avg_latency_ms * prev) + latency_ms) / (prev + 1)
                    )
                if success:
                    perf.completed += 1
                    perf.consecutive_failures = 0
                    perf.cooldown_until = 0.0
                else:
                    perf.failed += 1
                    perf.consecutive_failures += 1
                    perf.last_failure_at = now
                    if rate_limited:
                        perf.rate_limited += 1
                    if cooldown_seconds is not None:
                        perf.cooldown_until = now + max(0.0, cooldown_seconds)
                    elif perf.consecutive_failures >= 2 or rate_limited:
                        delay = min(
                            self._cooldown_max,
                            self._cooldown_base * (2 ** min(perf.consecutive_failures - 1, 6)),
                        )
                        perf.cooldown_until = now + delay

    def get_performance_snapshot(self) -> dict[str, dict[str, Any]]:
        now = time.monotonic()
        with self._lock:
            def _dump(mapping: dict[str, WorkerPerformance]) -> dict[str, Any]:
                return {
                    key: {
                        "completed": p.completed,
                        "failed": p.failed,
                        "rate_limited": p.rate_limited,
                        "success_rate": round(p.success_rate, 3),
                        "avg_latency_ms": round(p.avg_latency_ms, 2),
                        "consecutive_failures": p.consecutive_failures,
                        "active_tasks": p.active_tasks,
                        "healthy": p.is_healthy(now),
                        "total_tokens": p.total_tokens,
                        "total_cost_usd": round(p.total_cost_usd, 6),
                    }
                    for key, p in sorted(mapping.items())
                }
            return {"providers": _dump(self._provider_perf), "roles": _dump(self._role_perf)}

    def allocate(
        self,
        package: TaskPackage,
        profile: SpecialistProfile,
        *,
        max_cost_per_1k: float | None = None,
        exclude_providers: Sequence[str] = (),
    ) -> AllocationDecision:
        task_profile = self._part1.profile_task(package, profile)
        category = str(task_profile.get("category", profile.default_task_category))
        needed_reasoning = _REASONING_RANK.get(str(task_profile.get("reasoning_tier", "standard")), 2)
        needed_modalities = set(task_profile.get("modalities") or profile.required_modalities)
        latency_sensitive = task_profile.get("latency_tier") == "fast"
        cost_ceiling = self._default_cost_ceiling if max_cost_per_1k is None else max_cost_per_1k
        excluded = set(exclude_providers)
        now = time.monotonic()

        with self._lock:
            candidates = list(self._providers)
            perf_copy = {k: WorkerPerformance(**v.__dict__) for k, v in self._provider_perf.items()}

        scored: list[AllocatorMetrics] = []
        for idx, cand in enumerate(candidates):
            reasons: list[str] = []
            score = float(cand.priority)
            if not cand.available:
                score -= 100.0
                reasons.append("unavailable")
            if cand.name in excluded:
                score -= 80.0
                reasons.append("excluded_for_retry")

            # Capability match
            if "all" in cand.tasks or category in cand.tasks:
                score += 12.0
                reasons.append(f"task_match:{category}")
            else:
                score -= 4.0

            # Modality support
            if needed_modalities.issubset(set(cand.modalities)):
                score += 6.0
            else:
                score -= 20.0
                reasons.append("missing_modality")

            # Reasoning tier match
            cand_reasoning = _REASONING_RANK.get(cand.reasoning_tier, 2)
            if cand_reasoning >= needed_reasoning:
                score += 6.0
            else:
                score -= (needed_reasoning - cand_reasoning) * 5.0
                reasons.append("below_reasoning_tier")

            # Cost preference
            if cand.cost_usd_per_1k_tokens <= cost_ceiling:
                score += max(0.0, 4.0 - cand.cost_usd_per_1k_tokens * 20.0)
            else:
                score -= 10.0
                reasons.append("above_cost_ceiling")

            # Latency preference
            lat_rank = _LATENCY_RANK.get(cand.latency_tier, 2)
            score += lat_rank * (2.5 if latency_sensitive else 0.75)

            # Live health & load balancing
            perf = perf_copy.get(cand.name)
            if perf is not None:
                if not perf.is_healthy(now):
                    score -= 40.0
                    reasons.append("cooldown")
                score += (perf.success_rate - 0.5) * 14.0
                if perf.active_tasks >= cand.max_concurrent:
                    score -= 12.0
                    reasons.append("at_capacity")
                else:
                    score -= perf.active_tasks * 1.5

            # Deterministic tie-breaker favoring configured order
            score -= idx * 0.001
            scored.append(AllocatorMetrics(
                provider_name=cand.name,
                model=cand.model,
                score=score,
                reasons=tuple(reasons),
            ))

        scored.sort(key=lambda item: item.score, reverse=True)

        # Selection is a hard policy gate, not merely a ranking preference.
        # Never fall back to a provider that is unavailable, excluded after a
        # failure, over budget, incompatible, cooling down, or at capacity.
        eligible_names = {
            cand.name
            for cand in candidates
            if cand.available
            and cand.name not in excluded
            and ("all" in cand.tasks or category in cand.tasks)
            and needed_modalities.issubset(set(cand.modalities))
            and _REASONING_RANK.get(cand.reasoning_tier, 2) >= needed_reasoning
            and cand.cost_usd_per_1k_tokens <= cost_ceiling
            and perf_copy.get(cand.name, WorkerPerformance()).is_healthy(now)
            and perf_copy.get(cand.name, WorkerPerformance()).active_tasks < cand.max_concurrent
        }
        selected = next((item for item in scored if item.provider_name in eligible_names), None)
        fallbacks = tuple(
            item.provider_name for item in scored
            if item.provider_name in eligible_names
            and selected is not None
            and item.provider_name != selected.provider_name
        )

        return AllocationDecision(
            package_id=package.package_id,
            specialist_role=profile.role,
            selected_provider=selected.provider_name if selected else None,
            selected_model=selected.model if selected else None,
            fallback_providers=fallbacks,
            part1_profile=task_profile,
            ranking=tuple(scored),
            execution_authority="none",
        )
