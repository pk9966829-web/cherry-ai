"""Deterministic task profiling and metadata-driven provider routing.

The router never guesses a model's capabilities from its name. Optional provider
metadata is read from environment variables; when metadata is absent or tied,
configured provider order is preserved. This keeps existing deployments stable
while allowing operators to add evidence-backed routing gradually.
"""
from __future__ import annotations

import math
import os
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass
from typing import Mapping, Sequence


@dataclass(frozen=True)
class TaskProfile:
    category: str
    complexity_score: int
    reasoning_tier: str
    latency_tier: str
    modalities: tuple[str, ...]
    secondary_categories: tuple[str, ...] = ()


_CATEGORY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("coding", re.compile(r"\b(code|coding|program|debug|bug|refactor|implement|compile|test suite|pull request|repository)\b", re.I)),
    ("research", re.compile(r"\b(research|investigate|sources|citations|compare|latest|current|look up|find evidence)\b", re.I)),
    ("analysis", re.compile(r"\b(analy[sz]e|analysis|evaluate|audit|review|diagnos|root cause|trade[- ]?off)\b", re.I)),
    ("planning", re.compile(r"\b(plan|roadmap|strategy|milestone|schedule|organize|prioriti[sz]e)\b", re.I)),
    ("computer_use", re.compile(r"\b(click|type|open|launch|browser|desktop|screen|computer|windows app|phone|android|device)\b", re.I)),
    ("creative", re.compile(r"\b(write|draft|story|brainstorm|design|compose|rewrite|polish)\b", re.I)),
    ("math", re.compile(r"\b(calculate|equation|math|prove|statistics|probability|optimi[sz]e)\b", re.I)),
)

_COMPLEXITY_CUES = re.compile(
    r"\b(multiple|several|end[- ]to[- ]end|comprehensive|deep|thorough|"
    r"step[- ]by[- ]step|all at once|parallel|until|verify|compare|"
    r"constraints|dependencies|production[- ]ready|large[- ]scale)\b",
    re.I,
)


def classify_task(message: str) -> TaskProfile:
    """Classify a request without an LLM call or side effects.

    This is a routing hint, not a safety decision or an execution authorization.
    """
    text = message if isinstance(message, str) else ""
    # Bound regex work for unusually large prompts; routing is only a hint.
    normalized = text[:12000].strip()
    matched_categories = tuple(
        candidate for candidate, pattern in _CATEGORY_PATTERNS
        if pattern.search(normalized)
    )
    category = matched_categories[0] if matched_categories else "conversation"

    words = re.findall(r"\b[\w'-]+\b", normalized)
    score = 0
    if len(words) > 35:
        score += 1
    if len(words) > 100:
        score += 1
    if len(words) > 220:
        score += 1
    score += min(3, len(_COMPLEXITY_CUES.findall(normalized)))
    if re.search(r"\b(and|then|after|before|while|unless)\b", normalized, re.I):
        score += 1
    if re.search(r"\b(1\.|2\.|3\.|first|second|third|phase|part)\b", normalized, re.I):
        score += 1
    score = min(score, 7)

    reasoning_tier = "high" if score >= 4 else "standard" if score >= 2 else "low"
    latency_tier = "fast" if score <= 1 else "balanced"
    modalities = ["text"]
    if re.search(r"\b(image|photo|picture|screenshot|screen|visual|video)\b", normalized, re.I):
        modalities.append("vision")
    if re.search(r"\b(voice|audio|speak|listen|transcri(?:be|ption))\b", normalized, re.I):
        modalities.append("audio")
    return TaskProfile(
        category=category,
        complexity_score=score,
        reasoning_tier=reasoning_tier,
        latency_tier=latency_tier,
        modalities=tuple(modalities),
        secondary_categories=matched_categories[1:],
    )


def _provider_env_prefix(provider: Mapping[str, object]) -> str:
    name = str(provider.get("name", "")).strip().upper()
    safe_name = re.sub(r"[^A-Z0-9]", "_", name)
    return f"VOSI_{safe_name}" if safe_name else ""


def _csv_setting(environ: Mapping[str, str], key: str) -> set[str]:
    return {part.strip().lower() for part in environ.get(key, "").split(",") if part.strip()}


def _tier(value: str) -> int:
    return {"low": 0, "basic": 0, "standard": 1, "balanced": 1,
            "medium": 1, "high": 2, "advanced": 2, "fast": 2,
            "slow": 0}.get(value.strip().lower(), 1)


def _fresh_performance_metrics(metrics: Mapping[str, object]) -> bool:
    """Reject telemetry older than 24h or implausibly future-dated."""
    measured_at = metrics.get("measured_at")
    if measured_at is None:
        return True  # legacy callers may supply an already-fresh snapshot
    if not isinstance(measured_at, str):
        return False
    try:
        parsed = datetime.fromisoformat(measured_at.strip().replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        age = datetime.now(timezone.utc) - parsed.astimezone(timezone.utc)
        return timedelta(minutes=-5) <= age <= timedelta(hours=24)
    except (TypeError, ValueError, OverflowError):
        return False


def _provider_performance_score(
    provider: Mapping[str, object],
    profile: TaskProfile,
    performance: Mapping[str, Mapping[str, object]] | None,
    max_cost_per_1k_tokens: float | None = None,
) -> int:
    """Apply bounded, fresh caller-supplied telemetry without persisting it."""
    if not isinstance(performance, Mapping):
        return 0
    name = str(provider.get("name", "")).strip().lower()
    metrics = performance.get(name)
    if not isinstance(metrics, Mapping) or not _fresh_performance_metrics(metrics):
        return 0
    score = 0
    success_rate = metrics.get("success_rate")
    sample_count = metrics.get("sample_count", 1)
    if (isinstance(success_rate, (int, float)) and not isinstance(success_rate, bool)
            and math.isfinite(float(success_rate)) and 0.0 <= float(success_rate) <= 1.0
            and isinstance(sample_count, int) and not isinstance(sample_count, bool)
            and 1 <= sample_count <= 100000):
        # Beta(2,2) shrinkage avoids overreacting to tiny samples.
        posterior_rate = (float(success_rate) * sample_count + 1.0) / (sample_count + 2.0)
        score += round((posterior_rate - 0.5) * 40)

    latency_ms = metrics.get("latency_ms")
    if (isinstance(latency_ms, (int, float)) and not isinstance(latency_ms, bool)
            and math.isfinite(float(latency_ms)) and 0 < float(latency_ms) <= 600000):
        latency = float(latency_ms)
        if latency <= 500:
            latency_score = 8
        elif latency <= 1500:
            latency_score = 4
        elif latency <= 5000:
            latency_score = 0
        elif latency <= 15000:
            latency_score = -4
        else:
            latency_score = -8
        score += latency_score if profile.latency_tier == "fast" else round(latency_score / 2)

    cost = metrics.get("cost_usd_per_1k_tokens")
    if (isinstance(cost, (int, float)) and not isinstance(cost, bool)
            and math.isfinite(float(cost)) and 0 <= float(cost) <= 100):
        cost_value = float(cost)
        if max_cost_per_1k_tokens is not None and cost_value > max_cost_per_1k_tokens:
            score -= 24  # prefer compliant alternatives; retain this provider for fallback
        elif cost_value <= 0.001:
            score += 8
        elif cost_value <= 0.01:
            score += 4
        elif cost_value > 0.20:
            score -= 8
        elif cost_value > 0.05:
            score -= 4
    return max(-40, min(score, 40))


def _provider_score(provider: Mapping[str, object], profile: TaskProfile,
                    environ: Mapping[str, str],
                    performance: Mapping[str, Mapping[str, object]] | None = None,
                    max_cost_per_1k_tokens: float | None = None) -> int:
    prefix = _provider_env_prefix(provider)
    if not prefix:
        return 0
    score = 0
    supported_tasks = _csv_setting(environ, prefix + "_TASKS")
    if supported_tasks:
        requested_categories = {profile.category, *profile.secondary_categories}
        if "all" in supported_tasks or requested_categories.intersection(supported_tasks):
            # Mixed-intent requests can match a specialist for any detected intent.
            score += 100 if profile.category in supported_tasks or "all" in supported_tasks else 70
        elif "general" in supported_tasks and profile.category == "conversation":
            score += 50
        else:
            score -= 100

    supported_modalities = _csv_setting(environ, prefix + "_MODALITIES")
    if supported_modalities:
        required = set(profile.modalities)
        score += 15 * len(required.intersection(supported_modalities))
        score -= 30 * len(required.difference(supported_modalities))

    reasoning = environ.get(prefix + "_REASONING_TIER", "").strip().lower()
    if reasoning:
        score -= 12 * abs(_tier(reasoning) - _tier(profile.reasoning_tier))

    latency = environ.get(prefix + "_LATENCY_TIER", "").strip().lower()
    if latency and profile.latency_tier == "fast":
        score += 8 * (_tier(latency) - 1)

    cost = environ.get(prefix + "_COST_TIER", "").strip().lower()
    if cost in {"low", "medium", "high"} and profile.reasoning_tier != "high":
        score += {"low": 4, "medium": 0, "high": -4}[cost]

    try:
        priority = int(environ.get(prefix + "_PRIORITY", "0"))
    except (TypeError, ValueError):
        priority = 0
    score += max(-20, min(priority, 20))
    score += _provider_performance_score(provider, profile, performance, max_cost_per_1k_tokens)
    return score


def order_provider_candidates(
    providers: Sequence[Mapping[str, object]],
    message: str,
    environ: Mapping[str, str] | None = None,
    performance: Mapping[str, Mapping[str, object]] | None = None,
    *,
    max_cost_per_1k_tokens: float | None = None,
) -> list[dict[str, object]]:
    """Stable-sort providers using capabilities, measured outcomes and a cost ceiling.

    The cost ceiling affects preference only; it never removes a configured fallback.
    """
    env = os.environ if environ is None else environ
    if (isinstance(max_cost_per_1k_tokens, bool)
            or not isinstance(max_cost_per_1k_tokens, (int, float))
            or not math.isfinite(float(max_cost_per_1k_tokens))
            or float(max_cost_per_1k_tokens) < 0):
        max_cost_per_1k_tokens = None
    profile = classify_task(message)
    # Malformed entries become inert fallback placeholders instead of crashing.
    indexed = list(enumerate(dict(provider) if isinstance(provider, Mapping) else {}
                             for provider in providers))
    indexed.sort(key=lambda item: (
        -_provider_score(item[1], profile, env, performance, max_cost_per_1k_tokens),
        item[0],
    ))
    return [provider for _, provider in indexed]


def explain_provider_ranking(
    providers: Sequence[Mapping[str, object]],
    message: str,
    environ: Mapping[str, str] | None = None,
    performance: Mapping[str, Mapping[str, object]] | None = None,
    *,
    max_cost_per_1k_tokens: float | None = None,
) -> dict[str, object]:
    """Return a safe, deterministic routing trace without credentials or prompts."""
    env = os.environ if environ is None else environ
    if (isinstance(max_cost_per_1k_tokens, bool)
            or not isinstance(max_cost_per_1k_tokens, (int, float))
            or not math.isfinite(float(max_cost_per_1k_tokens))
            or float(max_cost_per_1k_tokens) < 0):
        max_cost_per_1k_tokens = None
    profile = classify_task(message)
    indexed = list(enumerate(dict(provider) for provider in providers))
    scored = [
        (_provider_score(provider, profile, env, performance, max_cost_per_1k_tokens),
         index, provider)
        for index, provider in indexed
    ]
    scored.sort(key=lambda item: (-item[0], item[1]))
    return {
        "profile": {
            "category": profile.category,
            "secondary_categories": list(profile.secondary_categories),
            "complexity_score": profile.complexity_score,
            "reasoning_tier": profile.reasoning_tier,
            "latency_tier": profile.latency_tier,
            "modalities": list(profile.modalities),
        },
        "providers": [
            {"name": str(provider.get("name", "")),
             "model": str(provider.get("model", "")),
             "score": score,
             "original_position": index}
            for score, index, provider in scored
        ],
        "fallbacks_preserved": len(scored) == len(providers),
        "execution_authorized": False,
    }


_MEMORY_STOP_WORDS = {
    "about", "after", "again", "also", "and", "are", "because", "been",
    "before", "being", "but", "can", "could", "did", "does", "doing",
    "for", "from", "have", "here", "how", "into", "its", "just", "like",
    "more", "most", "not", "our", "out", "over", "same", "should", "some",
    "such", "than", "that", "the", "their", "them", "then", "there", "these",
    "they", "this", "those", "through", "under", "very", "was", "were",
    "what", "when", "where", "which", "while", "will", "with", "would",
    "you", "your",
}


def _normalize_memory_token(token: str) -> str:
    """Apply conservative English morphology for lexical memory matching."""
    if len(token) > 5 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 5 and token.endswith("ing"):
        stem = token[:-3]
        if len(stem) > 2 and stem[-1:] == stem[-2:-1]:
            stem = stem[:-1]
        return stem
    if len(token) > 4 and token.endswith("ed"):
        return token[:-2]
    if len(token) > 5 and token.endswith("sses"):
        return token[:-2]
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _memory_tokens(value: object) -> list[str]:
    if not isinstance(value, str):
        return []
    tokens: list[str] = []
    for token in re.findall(r"[a-z0-9]{3,}", value.casefold()):
        if token in _MEMORY_STOP_WORDS:
            continue
        normalized = _normalize_memory_token(token)
        if normalized and normalized not in _MEMORY_STOP_WORDS:
            tokens.append(normalized)
    return tokens


def _memory_terms(value: object) -> set[str]:
    return set(_memory_tokens(value))


def _memory_quality_adjustment(
    item: Mapping[str, object],
    now: datetime | None = None,
) -> float:
    """Small bounded confidence/recency adjustment; lexical relevance stays primary."""
    adjustment = 0.0
    confidence = item.get("confidence")
    if (isinstance(confidence, (int, float)) and not isinstance(confidence, bool)
            and math.isfinite(float(confidence)) and 0.0 <= float(confidence) <= 1.0):
        adjustment += (float(confidence) - 0.7) * 0.15

    updated_at = item.get("updated_at")
    if isinstance(updated_at, str):
        try:
            parsed = datetime.fromisoformat(updated_at.strip().replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            reference = now or datetime.now(timezone.utc)
            if reference.tzinfo is None:
                reference = reference.replace(tzinfo=timezone.utc)
            age_days = (reference.astimezone(timezone.utc) - parsed.astimezone(timezone.utc)).total_seconds() / 86400
            if -1 <= age_days <= 30:
                adjustment += 0.12 * (1.0 - max(0.0, age_days) / 30.0)
            elif age_days > 365:
                adjustment -= 0.08
        except (TypeError, ValueError, OverflowError):
            pass
    return max(-0.12, min(adjustment, 0.15))


def select_relevant_memories(
    memories: Sequence[Mapping[str, object]],
    query: str,
    limit: int = 12,
    *,
    now: datetime | None = None,
) -> list[dict[str, object]]:
    """Select a small, deterministic lexical context window for a user request.

    This deliberately uses no external embedding service or cross-account index.
    It only ranks the already-authorized memory records supplied by the caller.
    A memory with no query-term overlap is not injected into a specific request.
    """
    try:
        requested_limit = int(limit)
    except (TypeError, ValueError, OverflowError):
        requested_limit = 12
    safe_limit = max(0, min(requested_limit, 20))
    if safe_limit == 0:
        return []
    bounded = [item for item in list(memories)[:50] if isinstance(item, Mapping)]
    if not bounded:
        return []
    # Keep lexical retrieval bounded even for oversized prompts.
    query_tokens = _memory_tokens(query[:4096] if isinstance(query, str) else query)
    query_terms = set(query_tokens)
    # If the query has no searchable terms, do not fall back to recency-only
    # injection: that can place unrelated personal context in the model prompt.
    if not query_terms:
        return []

    documents: list[dict[str, object]] = []
    contents: list[str] = []
    for item in bounded:
        content = item.get("content", "")
        category = item.get("category", "")
        content_text = content[:20000] if isinstance(content, str) else ""
        category_text = category[:256] if isinstance(category, str) else ""
        contents.append(content_text.casefold())
        content_counts = Counter(_memory_tokens(content_text))
        category_counts = Counter(_memory_tokens(category_text))
        weighted_counts = {
            term: float(content_counts.get(term, 0)) + 0.25 * category_counts.get(term, 0)
            for term in set(content_counts) | set(category_counts)
        }
        documents.append({
            "counts": weighted_counts,
            "terms": set(weighted_counts),
            "length": sum(content_counts.values()) + 0.25 * sum(category_counts.values()),
        })

    document_frequency = {
        term: sum(1 for document in documents if term in document["terms"])
        for term in query_terms
    }
    average_length = sum(float(document["length"]) for document in documents) / max(1, len(documents))
    ranked: list[tuple[float, int, Mapping[str, object]]] = []
    query_phrase = " ".join(query_tokens)
    for index, (item, document) in enumerate(zip(bounded, documents)):
        terms = document["terms"]
        overlap = query_terms.intersection(terms)
        if not overlap:
            continue
        # BM25 term-frequency saturation and length normalization. Category
        # matches contribute only one quarter of an equivalent content match.
        score = 0.0
        doc_length = max(1.0, float(document["length"]))
        counts = document["counts"]
        for term in overlap:
            idf = math.log(1.0 + (len(bounded) - document_frequency[term] + 0.5)
                           / (document_frequency[term] + 0.5))
            frequency = float(counts[term])
            denominator = frequency + 1.2 * (
                1.0 - 0.75 + 0.75 * doc_length / max(1.0, average_length)
            )
            score += idf * frequency * 2.2 / denominator
        # Phrase bonus preserves the user's original token order; it is not
        # synthesized from a set, which would produce false phrase matches.
        if len(query_tokens) > 1 and query_phrase in " ".join(_memory_tokens(contents[index])):
            score += 0.35
        score = max(0.0, score + _memory_quality_adjustment(item, now))
        ranked.append((score, index, item))

    ranked.sort(key=lambda entry: (-entry[0], entry[1]))
    return [dict(item) for _, _, item in ranked[:safe_limit]]
