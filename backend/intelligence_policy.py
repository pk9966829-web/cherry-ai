"""Deterministic task profiling and metadata-driven provider routing.

The router never guesses a model's capabilities from its name. Optional provider
metadata is read from environment variables; when metadata is absent or tied,
configured provider order is preserved. This keeps existing deployments stable
while allowing operators to add evidence-backed routing gradually.
"""
from __future__ import annotations

import math
import json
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


def _env_text(environ: Mapping[str, object], key: str, default: str = "") -> str:
    value = environ.get(key, default)
    return value.strip() if isinstance(value, str) else default


def _csv_setting(environ: Mapping[str, object], key: str) -> set[str]:
    value = _env_text(environ, key)
    return {part.strip().lower() for part in value.split(",") if part.strip()}


def _tier(value: str) -> int:
    if not isinstance(value, str):
        return 1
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

    reasoning = _env_text(environ, prefix + "_REASONING_TIER").lower()
    if reasoning:
        score -= 12 * abs(_tier(reasoning) - _tier(profile.reasoning_tier))

    latency = _env_text(environ, prefix + "_LATENCY_TIER").lower()
    if latency and profile.latency_tier == "fast":
        score += 8 * (_tier(latency) - 1)

    cost = _env_text(environ, prefix + "_COST_TIER").lower()
    if cost in {"low", "medium", "high"} and profile.reasoning_tier != "high":
        score += {"low": 4, "medium": 0, "high": -4}[cost]

    try:
        raw_priority = _env_text(environ, prefix + "_PRIORITY", "0")
        priority = int(raw_priority) if re.fullmatch(r"[+-]?\d+", raw_priority) else 0
    except (TypeError, ValueError, OverflowError):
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
    from local_model import promote_for_category
    return promote_for_category([provider for _, provider in indexed], profile.category, env)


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
            reference = now if isinstance(now, datetime) else datetime.now(timezone.utc)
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
    requested_limit = limit if isinstance(limit, int) and not isinstance(limit, bool) else 0
    safe_limit = max(0, min(requested_limit, 20))
    if safe_limit == 0:
        return []
    if not isinstance(memories, Sequence) or isinstance(memories, (str, bytes)):
        return []
    bounded = [item for item in memories[:50] if isinstance(item, Mapping)]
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

# Bounded context assembly and operational intelligence

def sanitize_recent_interactions(
    interactions: Sequence[Mapping[str, object]] | None,
    *,
    max_items: int = 8,
    max_chars_per_item: int = 2000,
) -> list[dict[str, str]]:
    """Keep only bounded user/assistant text; never forward tool or system messages."""
    if not isinstance(interactions, Sequence) or isinstance(interactions, (str, bytes)):
        return []
    try:
        if (type(max_items) is not int or type(max_chars_per_item) is not int):
            return []
        item_limit = max(0, min(max_items, 20))
        char_limit = max(1, min(max_chars_per_item, 4000))
    except (TypeError, ValueError, OverflowError):
        return []
    safe: list[dict[str, str]] = []
    for item in interactions[-100:]:
        if not isinstance(item, Mapping):
            continue
        role = item.get("role")
        content = item.get("content")
        if not isinstance(role, str) or role not in {"user", "assistant"} or not isinstance(content, str):
            continue
        content = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", content).strip()
        if not content:
            continue
        safe.append({"role": role, "content": content[:char_limit]})
    return safe[-item_limit:] if item_limit else []


def sanitize_research_context(context: object, *, max_sources: int = 4) -> dict[str, object] | None:
    """Project research output onto a small evidence-only schema with HTTPS URLs."""
    import ipaddress
    from urllib.parse import urlsplit

    if not isinstance(context, Mapping):
        return None
    query = context.get("query")
    summary = context.get("summary")
    status = context.get("synthesis_status")
    safe: dict[str, object] = {
        "query": query[:300] if isinstance(query, str) else "",
        "summary": summary[:4000] if isinstance(summary, str) else "",
        "synthesis_status": status[:40] if isinstance(status, str) else "unknown",
        "key_findings": [],
        "conflicts": [],
        "sources": [],
        "limitations": [],
    }
    findings = context.get("key_findings")
    if isinstance(findings, Sequence) and not isinstance(findings, (str, bytes)):
        for value in findings[:8]:
            if isinstance(value, str) and value.strip():
                safe["key_findings"].append(value.strip()[:800])
            elif isinstance(value, Mapping) and isinstance(value.get("claim"), str) and value["claim"].strip():
                refs = value.get("source_ids", [])
                safe_refs = [ref[:40] for ref in refs[:4]
                             if isinstance(ref, str) and ref.strip()] if isinstance(refs, list) else []
                claim = value["claim"].strip()[:650]
                if safe_refs:
                    claim += " [sources: " + ", ".join(safe_refs) + "]"
                safe["key_findings"].append(claim[:800])
    conflicts = context.get("conflicts")
    if isinstance(conflicts, Sequence) and not isinstance(conflicts, (str, bytes)):
        for value in conflicts[:6]:
            if isinstance(value, str) and value.strip():
                safe["conflicts"].append(value.strip()[:500])
            elif isinstance(value, Mapping) and isinstance(value.get("description"), str) and value["description"].strip():
                refs = value.get("source_ids", [])
                safe_refs = [ref[:40] for ref in refs[:4]
                             if isinstance(ref, str) and ref.strip()] if isinstance(refs, list) else []
                description = value["description"].strip()[:400]
                if safe_refs:
                    description += " [sources: " + ", ".join(safe_refs) + "]"
                safe["conflicts"].append(description[:500])
    sources = context.get("sources")
    if type(max_sources) is not int:
        source_limit = 0
    else:
        source_limit = max(0, min(max_sources, 8))
    if source_limit and isinstance(sources, Sequence) and not isinstance(sources, (str, bytes)):
        seen_urls: set[str] = set()
        for source in sources[:20]:
            if not isinstance(source, Mapping):
                continue
            raw_url = source.get("url")
            if (not isinstance(raw_url, str) or len(raw_url) > 2048
                    or raw_url != raw_url.strip()
                    or re.search(r"[\x00-\x20\x7f]", raw_url)):
                continue
            try:
                parsed = urlsplit(raw_url)
                hostname = parsed.hostname
                port = parsed.port
                if (parsed.scheme.lower() != "https" or not hostname
                        or parsed.username or parsed.password or port not in {None, 443}
                        or hostname.lower() in {"localhost", "localhost.localdomain"}
                        or hostname.lower().endswith(".local")):
                    continue
                try:
                    address = ipaddress.ip_address(hostname)
                except ValueError:
                    address = None
                if address is not None and not address.is_global:
                    continue
            except ValueError:
                continue
            normalized_url = raw_url
            if normalized_url in seen_urls:
                continue
            seen_urls.add(normalized_url)
            source_id = source.get("source_id", source.get("id"))
            title = source.get("title")
            snippet = source.get("snippet", source.get("evidence"))
            safe["sources"].append({
                "source_id": source_id[:40] if isinstance(source_id, str) else "",
                "title": title[:300] if isinstance(title, str) else "",
                "url": normalized_url,
                "snippet": snippet[:800] if isinstance(snippet, str) else "",
            })
            if len(safe["sources"]) >= source_limit:
                break
    limitations = context.get("limitations")
    if isinstance(limitations, Sequence) and not isinstance(limitations, (str, bytes)):
        safe["limitations"] = [
            value.strip()[:300] for value in limitations[:6]
            if isinstance(value, str) and value.strip()
        ]
    return safe


def assemble_context_bundle(
    query: str,
    *,
    memories: Sequence[Mapping[str, object]] = (),
    interactions: Sequence[Mapping[str, object]] | None = None,
    research_context: object = None,
    max_chars: int = 12000,
    memory_limit: int = 8,
    interaction_limit: int = 8,
) -> dict[str, object]:
    """Build a deterministic context window with an exact serialized-entry budget."""
    if type(max_chars) is not int or type(memory_limit) is not int or type(interaction_limit) is not int:
        budget, memory_limit, interaction_limit = 2, 0, 0
    else:
        budget = max(2, min(max_chars, 24000))
        memory_limit = max(0, min(memory_limit, 20))
        interaction_limit = max(0, min(interaction_limit, 20))

    entries: list[dict[str, str]] = []
    for item in sanitize_recent_interactions(interactions, max_items=interaction_limit):
        entries.append({"kind": "conversation_" + item["role"], "content": item["content"]})

    safe_research = sanitize_research_context(research_context)
    if safe_research:
        if safe_research["summary"]:
            entries.append({"kind": "research_summary", "content": str(safe_research["summary"])})
        for finding in safe_research["key_findings"]:
            entries.append({"kind": "research_finding", "content": str(finding)})
        for conflict in safe_research["conflicts"]:
            entries.append({"kind": "research_conflict", "content": str(conflict)})
        for source in safe_research["sources"]:
            entries.append({
                "kind": "research_source",
                "content": f'{source["source_id"]} — {source["title"]} — {source["url"]} — {source["snippet"]}'.strip(" —"),
            })
        for limitation in safe_research["limitations"]:
            entries.append({"kind": "research_limitation", "content": str(limitation)})

    for item in select_relevant_memories(memories, query, limit=memory_limit):
        content = item.get("content")
        if isinstance(content, str) and content.strip():
            entries.append({"kind": "memory", "content": content.strip()[:2000]})

    packed: list[dict[str, str]] = []
    used = 2

    def serialized_size(items: list[dict[str, str]]) -> int:
        # Count JSON escaping, quotes, keys and separators exactly as serialized.
        return len(json.dumps(items, ensure_ascii=False, separators=(",", ":")))

    truncated = False
    for entry in entries:
        candidate = packed + [entry]
        candidate_size = serialized_size(candidate)
        if candidate_size <= budget:
            packed.append(entry)
            used = candidate_size
            continue
        remaining = budget - serialized_size(packed)
        if remaining > 0:
            low, high = 0, len(entry["content"])
            best: dict[str, str] | None = None
            while low <= high:
                middle = (low + high) // 2
                partial = {"kind": entry["kind"], "content": entry["content"][:middle]}
                if serialized_size(packed + [partial]) <= budget:
                    best = partial
                    low = middle + 1
                else:
                    high = middle - 1
            if best is not None and best["content"]:
                packed.append(best)
                used = serialized_size(packed)
        truncated = True
        break

    counts: dict[str, int] = {}
    for entry in packed:
        counts[entry["kind"]] = counts.get(entry["kind"], 0) + 1
    return {
        "entries": packed,
        "chars_used": used,
        "char_budget": budget,
        "truncated": truncated,
        "counts_by_kind": counts,
    }


def normalize_provider_telemetry(
    events: Sequence[Mapping[str, object]] | None,
    *,
    now: datetime | None = None,
    max_events: int = 100,
) -> dict[str, dict[str, object]]:
    """Aggregate recent outcome-only events; discard stale, malformed and private fields."""
    if not isinstance(events, Sequence) or isinstance(events, (str, bytes)):
        return {}
    if now is not None and not isinstance(now, datetime):
        return {}
    reference = now if now is not None else datetime.now(timezone.utc)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    if type(max_events) is not int:
        return {}
    limit = max(0, min(max_events, 500))
    try:
        recent_events = events[-500:]
    except (TypeError, ValueError, OverflowError):
        return {}
    grouped: dict[str, list[tuple[datetime, bool, float | None, float | None]]] = {}
    for event in recent_events:
        if not isinstance(event, Mapping):
            continue
        name = event.get("provider")
        success = event.get("success")
        stamp = event.get("measured_at")
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", name):
            continue
        if not isinstance(success, bool) or not isinstance(stamp, str):
            continue
        try:
            measured = datetime.fromisoformat(stamp.strip().replace("Z", "+00:00"))
            if measured.tzinfo is None:
                measured = measured.replace(tzinfo=timezone.utc)
            measured = measured.astimezone(timezone.utc)
        except (TypeError, ValueError, OverflowError):
            continue
        age = reference.astimezone(timezone.utc) - measured
        if age < timedelta(minutes=-5) or age > timedelta(hours=24):
            continue
        latency = event.get("latency_ms")
        if (isinstance(latency, bool) or not isinstance(latency, (int, float))
                or not math.isfinite(float(latency)) or not 0 < float(latency) <= 600000):
            latency_value = None
        else:
            latency_value = float(latency)
        cost = event.get("cost_usd_per_1k_tokens")
        if (isinstance(cost, bool) or not isinstance(cost, (int, float))
                or not math.isfinite(float(cost)) or not 0 <= float(cost) <= 100):
            cost_value = None
        else:
            cost_value = float(cost)
        grouped.setdefault(name.lower(), []).append((measured, success, latency_value, cost_value))
    output: dict[str, dict[str, object]] = {}
    for name, values in grouped.items():
        values = sorted(values, key=lambda item: item[0])[-limit:] if limit else []
        if not values:
            continue
        latencies = sorted(item[2] for item in values if item[2] is not None)
        costs = [item[3] for item in values if item[3] is not None]
        middle = len(latencies) // 2
        median_latency = (
            latencies[middle] if len(latencies) % 2
            else (latencies[middle - 1] + latencies[middle]) / 2
        ) if latencies else None
        output[name] = {
            "success_rate": sum(1 for item in values if item[1]) / len(values),
            "sample_count": len(values),
            "latency_ms": median_latency,
            "cost_usd_per_1k_tokens": sum(costs) / len(costs) if costs else None,
            "measured_at": max(item[0] for item in values).isoformat(),
        }
    return output


def task_resource_budget(profile: TaskProfile) -> dict[str, int]:
    """Return advisory bounded context/plan budgets without changing permissions."""
    if not isinstance(profile, TaskProfile):
        profile = classify_task("")
    if profile.reasoning_tier == "high":
        return {"context_chars": 12000, "max_plan_steps": 10,
                "max_memory_items": 12, "provider_timeout_seconds": 45}
    if profile.reasoning_tier == "standard":
        return {"context_chars": 8000, "max_plan_steps": 6,
                "max_memory_items": 8, "provider_timeout_seconds": 35}
    return {"context_chars": 4000, "max_plan_steps": 3,
            "max_memory_items": 4, "provider_timeout_seconds": 35}


_TASK_STATE_FIELDS = {
    "task_id", "state", "status", "next_step", "completed_steps",
    "failed_steps", "pending_steps", "progress", "updated_at", "summary",
}


def sanitize_task_state(value: object, *, max_chars: int = 2000) -> dict[str, object]:
    """Project workflow state onto typed, bounded, non-secret status fields."""
    if not isinstance(value, Mapping) or type(max_chars) is not int:
        return {}
    budget = max(0, min(max_chars, 4000))
    string_fields = {
        "task_id", "state", "status", "next_step", "updated_at", "summary",
    }
    collection_fields = {"completed_steps", "failed_steps", "pending_steps"}
    safe: dict[str, object] = {}
    for key in sorted(_TASK_STATE_FIELDS):
        item = value.get(key)
        if item is None:
            continue
        if key in string_fields:
            if not isinstance(item, str):
                continue
            projected: object = re.sub(r"[\x00-\x1f\x7f]", "", item).strip()[:500]
            if not projected:
                continue
        elif key == "progress":
            if (isinstance(item, bool) or not isinstance(item, (int, float))
                    or not math.isfinite(float(item)) or not 0 <= float(item) <= 100):
                continue
            projected = float(item)
        elif key in collection_fields:
            if not isinstance(item, (list, tuple)):
                continue
            projected = [
                re.sub(r"[\x00-\x1f\x7f]", "", part).strip()[:120]
                for part in item[:10]
                if isinstance(part, str) and part.strip()
            ]
        else:
            continue
        candidate = dict(safe)
        candidate[key] = projected
        encoded_size = len(json.dumps(candidate, ensure_ascii=False, separators=(",", ":")))
        if encoded_size <= budget:
            safe[key] = projected
    return safe
