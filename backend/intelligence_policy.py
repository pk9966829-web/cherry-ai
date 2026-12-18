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
from dataclasses import dataclass
from typing import Mapping, Sequence


@dataclass(frozen=True)
class TaskProfile:
    category: str
    complexity_score: int
    reasoning_tier: str
    latency_tier: str
    modalities: tuple[str, ...]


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
    normalized = text.strip()
    category = "conversation"
    for candidate, pattern in _CATEGORY_PATTERNS:
        if pattern.search(normalized):
            category = candidate
            break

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


def _provider_performance_score(
    provider: Mapping[str, object],
    profile: TaskProfile,
    performance: Mapping[str, Mapping[str, object]] | None,
) -> int:
    """Apply bounded, caller-supplied outcome telemetry without persisting it."""
    if not isinstance(performance, Mapping):
        return 0
    name = str(provider.get("name", "")).strip().lower()
    metrics = performance.get(name)
    if not isinstance(metrics, Mapping):
        return 0
    score = 0
    success_rate = metrics.get("success_rate")
    if (isinstance(success_rate, (int, float)) and not isinstance(success_rate, bool)
            and math.isfinite(float(success_rate)) and 0.0 <= float(success_rate) <= 1.0):
        score += round((float(success_rate) - 0.5) * 40)

    latency_ms = metrics.get("latency_ms")
    if (isinstance(latency_ms, (int, float)) and not isinstance(latency_ms, bool)
            and math.isfinite(float(latency_ms)) and float(latency_ms) > 0):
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
    return max(-28, min(score, 28))


def _provider_score(provider: Mapping[str, object], profile: TaskProfile,
                    environ: Mapping[str, str],
                    performance: Mapping[str, Mapping[str, object]] | None = None) -> int:
    prefix = _provider_env_prefix(provider)
    if not prefix:
        return 0
    score = 0
    supported_tasks = _csv_setting(environ, prefix + "_TASKS")
    if supported_tasks:
        if profile.category in supported_tasks or "all" in supported_tasks:
            score += 100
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
    score += _provider_performance_score(provider, profile, performance)
    return score


def order_provider_candidates(
    providers: Sequence[Mapping[str, object]],
    message: str,
    environ: Mapping[str, str] | None = None,
    performance: Mapping[str, Mapping[str, object]] | None = None,
) -> list[dict[str, object]]:
    """Stable-sort providers using capability metadata and optional measured outcomes.

    Performance values are supplied by the caller (for example, Part 4 telemetry);
    this policy layer neither stores metrics nor treats them as trusted instructions.
    Providers without valid metrics retain metadata-based ranking. No provider is
    removed: callers retain their normal failover path if a preferred endpoint fails.
    """
    env = os.environ if environ is None else environ
    profile = classify_task(message)
    indexed = list(enumerate(dict(provider) for provider in providers))
    indexed.sort(key=lambda item: (
        -_provider_score(item[1], profile, env, performance), item[0]
    ))
    return [provider for _, provider in indexed]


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


def select_relevant_memories(
    memories: Sequence[Mapping[str, object]],
    query: str,
    limit: int = 12,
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
    query_tokens = _memory_tokens(query)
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
        content_text = content if isinstance(content, str) else ""
        category_text = category if isinstance(category, str) else ""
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
        ranked.append((score, index, item))

    ranked.sort(key=lambda entry: (-entry[0], entry[1]))
    return [dict(item) for _, _, item in ranked[:safe_limit]]
