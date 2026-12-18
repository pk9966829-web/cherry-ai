"""Deterministic, bounded retrieval for account-scoped CHERRY AI memories.

Memory content is treated as untrusted user data. This module ranks existing
records only; it never writes, deletes, or changes consent.
"""
from __future__ import annotations

import math
import re
from typing import Any

_STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "can", "could",
    "do", "for", "from", "how", "i", "in", "is", "it", "me", "my", "of",
    "on", "or", "our", "please", "that", "the", "this", "to", "us", "we",
    "what", "when", "where", "which", "who", "why", "with", "would", "you",
    "your", "tell", "show", "about", "remember",
}
_CATEGORY_HINTS = {
    "preference": {"prefer", "preference", "like", "style", "format"},
    "goal": {"goal", "aim", "target", "achieve"},
    "project": {"project", "build", "app", "repository", "repo"},
    "workflow": {"workflow", "routine", "process", "steps"},
}


def _terms(value: str) -> set[str]:
    return {
        term for term in re.findall(r"[a-z0-9]{2,}", value.casefold())
        if term not in _STOP_WORDS
    }


def select_relevant_memories(
    memories: Any,
    query: str,
    *,
    limit: int = 12,
) -> list[dict[str, Any]]:
    """Return a stable, bounded relevance-ranked view without mutating source rows.

    If a request has no meaningful lexical overlap, use a small recent-memory
    fallback rather than injecting the entire store into the model context.
    """
    if not isinstance(memories, list) or not memories:
        return []
    safe_limit = max(1, min(int(limit), 12))
    query_text = query if isinstance(query, str) else ""
    query_terms = _terms(query_text)
    if not query_terms:
        return [dict(item) for item in memories[:min(safe_limit, 5)] if isinstance(item, dict)]

    ranked: list[tuple[float, int, dict[str, Any]]] = []
    for index, item in enumerate(memories):
        if not isinstance(item, dict):
            continue
        content = item.get("content") if isinstance(item.get("content"), str) else ""
        category = item.get("category") if isinstance(item.get("category"), str) else "other"
        content_terms = _terms(content)
        overlap = query_terms & content_terms
        # Category labels are only a tie-breaker after actual content overlap.
        # Otherwise a generic query such as "project" could surface a note
        # whose body is completely unrelated merely because it is categorized
        # as a project.
        if not overlap:
            continue

        coverage = len(overlap) / max(1, len(query_terms))
        precision = len(overlap) / max(1, len(content_terms))
        score = float(len(overlap)) + (2.0 * coverage) + (0.5 * precision)

        # Exact multiword matches are stronger evidence than scattered token
        # overlap, while keeping the scorer deterministic and dependency-free.
        normalized_query = re.sub(r"\s+", " ", query_text.casefold()).strip()
        normalized_content = re.sub(r"\s+", " ", content.casefold()).strip()
        if len(normalized_query) >= 4 and normalized_query in normalized_content:
            score += 3.0

        if query_terms & _CATEGORY_HINTS.get(category, set()):
            score += 0.5

        # Confidence is a small multiplier, never enough to make a weak match
        # outrank a substantially better lexical match. Old/missing metadata
        # remains compatible with legacy rows.
        confidence = item.get("confidence", 0.7)
        if (
            isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not math.isfinite(float(confidence))
        ):
            confidence = 0.7
        confidence = max(0.0, min(float(confidence), 1.0))
        score *= 0.9 + (0.2 * confidence)

        if score > 0:
            ranked.append((score, index, dict(item)))

    if not ranked:
        return [
            dict(item) for item in memories[:min(safe_limit, 5)]
            if isinstance(item, dict)
        ]
    ranked.sort(key=lambda entry: (-entry[0], entry[1]))
    return [entry[2] for entry in ranked[:safe_limit]]
