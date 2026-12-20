"""Provider-backed, bounded retrieval and evidence calibration for CHERRY AI.

The runtime is deliberately opt-in: no embedding network call occurs unless a
separate embedding endpoint/model/key is explicitly configured. Retrieval is
account-scoped by its caller, bounded, and always falls back to lexical ranking.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence

from openai import OpenAI

MAX_MEMORY_ITEMS = 50
MAX_TEXT_CHARS = 1200
MAX_EMBEDDING_DIMENSIONS = 4096


def embedding_configuration(environ: Mapping[str, str] | None = None) -> dict[str, str] | None:
    """Read a dedicated embedding endpoint; chat credentials are never reused implicitly."""
    env = os.environ if environ is None else environ
    key, base, model = (env.get("VOSI_EMBEDDING_API_KEY", ""),
                        env.get("VOSI_EMBEDDING_BASE_URL", ""),
                        env.get("VOSI_EMBEDDING_MODEL", ""))
    if not all(isinstance(value, str) and value.strip() for value in (key, base, model)):
        return None
    if len(key) > 4096 or len(base) > 2048 or len(model) > 200:
        return None
    return {"api_key": key.strip(), "base_url": base.strip(), "model": model.strip()}


def configured_embedding_adapter(
    environ: Mapping[str, str] | None = None,
    *,
    client_factory: Callable[..., Any] = OpenAI,
) -> Callable[[list[str], float], Sequence[Sequence[float]]] | None:
    """Create an OpenAI-compatible adapter only from explicit embedding settings."""
    config = embedding_configuration(environ)
    if config is None:
        return None
    try:
        client = client_factory(api_key=config["api_key"], base_url=config["base_url"],
                                timeout=8.0, max_retries=0)
    except Exception:
        return None

    def embed(texts: list[str], timeout_seconds: float = 8.0) -> Sequence[Sequence[float]]:
        if (not isinstance(texts, list) or not 1 <= len(texts) <= 51
                or any(not isinstance(item, str) or len(item) > MAX_TEXT_CHARS for item in texts)
                or isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float))
                or not math.isfinite(float(timeout_seconds)) or not 0 < float(timeout_seconds) <= 30):
            raise ValueError("invalid_embedding_request")
        # Client-level timeout is fixed and bounded; do not mutate shared clients per request.
        response = client.embeddings.create(model=config["model"], input=texts)
        data = getattr(response, "data", None)
        if not isinstance(data, Sequence) or len(data) != len(texts):
            raise ValueError("embedding_count_mismatch")
        ordered = sorted(data, key=lambda item: getattr(item, "index", -1))
        return [getattr(item, "embedding", None) for item in ordered]
    return embed


def _tokens(text: str) -> set[str]:
    return {token for token in re.findall(r"[a-z0-9][a-z0-9_'-]{1,39}", text.casefold())[:300]
            if token not in {"about", "after", "again", "also", "and", "are", "because",
                             "been", "before", "being", "but", "can", "could", "did",
                             "does", "for", "from", "have", "how", "into", "its", "just",
                             "more", "most", "not", "our", "out", "same", "should",
                             "some", "than", "that", "the", "their", "them", "then",
                             "there", "these", "they", "this", "those", "through",
                             "under", "very", "was", "were", "what", "when", "where",
                             "which", "while", "will", "with", "would", "you", "your"}}


def _lexical_score(query_tokens: set[str], content: str) -> float:
    tokens = _tokens(content[:MAX_TEXT_CHARS])
    if not query_tokens or not tokens:
        return 0.0
    overlap = len(query_tokens & tokens)
    # Bounded overlap ratio rewards meaningful coverage without unbounded length bias.
    return overlap / math.sqrt(len(query_tokens) * len(tokens))


def _freshness_factor(updated_at: object, now: datetime) -> tuple[float, bool]:
    """Return a gentle recency factor; unknown timestamps are neutral, future values flagged."""
    if not isinstance(updated_at, str) or not updated_at.strip():
        return 0.85, False
    try:
        parsed = datetime.fromisoformat(updated_at.strip().replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        age_days = (now - parsed.astimezone(timezone.utc)).total_seconds() / 86400
        if age_days < -1:
            return 0.0, True
        age_days = max(0.0, age_days)
        return 0.65 + 0.35 * math.exp(-age_days / 180.0), False
    except (TypeError, ValueError, OverflowError):
        return 0.85, False


def _normalized_vectors(vectors: object, expected: int) -> list[list[float]]:
    if not isinstance(vectors, Sequence) or isinstance(vectors, (str, bytes)) or len(vectors) != expected:
        raise ValueError("embedding_count_mismatch")
    result: list[list[float]] = []
    dimension = None
    for vector in vectors:
        if not isinstance(vector, Sequence) or isinstance(vector, (str, bytes)) or not 1 <= len(vector) <= MAX_EMBEDDING_DIMENSIONS:
            raise ValueError("invalid_embedding_shape")
        if dimension is None:
            dimension = len(vector)
        if len(vector) != dimension:
            raise ValueError("embedding_dimension_mismatch")
        values = []
        for value in vector:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                raise ValueError("invalid_embedding_value")
            values.append(float(value))
        norm = math.sqrt(sum(value * value for value in values))
        if norm <= 1e-12:
            raise ValueError("zero_embedding")
        result.append([value / norm for value in values])
    return result


def rank_hybrid_memories(
    query: str,
    memories: Sequence[Mapping[str, Any]],
    *,
    embedder: Callable[..., Sequence[Sequence[float]]] | None = None,
    limit: int = 12,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Rank already-authorized account memories; invalid embeddings fall back to lexical."""
    if not isinstance(query, str) or not query.strip():
        return {"memories": [], "method": "none", "issues": ["empty_query"]}
    if (not isinstance(memories, Sequence) or isinstance(memories, (str, bytes))
            or type(limit) is not int or not 0 <= limit <= 12):
        return {"memories": [], "method": "none", "issues": ["invalid_input"]}
    reference = now or datetime.now(timezone.utc)
    if not isinstance(reference, datetime):
        return {"memories": [], "method": "none", "issues": ["invalid_reference_time"]}
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    safe: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in memories[:MAX_MEMORY_ITEMS]:
        if not isinstance(raw, Mapping) or not isinstance(raw.get("content"), str):
            continue
        content = raw["content"].strip()[:MAX_TEXT_CHARS]
        if not content:
            continue
        digest = hashlib.sha256(content.casefold().encode("utf-8")).hexdigest()
        if digest in seen:
            continue
        seen.add(digest)
        safe.append({**dict(raw), "content": content, "_digest": digest})
    if not safe or limit == 0:
        return {"memories": [], "method": "none", "issues": []}

    query_tokens = _tokens(query[:12000])
    lexical = [_lexical_score(query_tokens, item["content"]) for item in safe]
    semantic: list[float] | None = None
    issues: list[str] = []
    method = "lexical"
    if embedder is not None:
        try:
            vectors = _normalized_vectors(embedder([query[:MAX_TEXT_CHARS]] +
                [item["content"] for item in safe], timeout_seconds=8.0), len(safe) + 1)
            semantic = [sum(a * b for a, b in zip(vectors[0], vector)) for vector in vectors[1:]]
            method = "hybrid"
        except Exception as exc:
            issues.append("embedding_fallback_" + type(exc).__name__)
    ranked = []
    for index, item in enumerate(safe):
        freshness, future_dated = _freshness_factor(item.get("updated_at"), reference)
        if future_dated:
            issues.append("future_dated_memory")
        lex = lexical[index]
        sem = max(0.0, semantic[index]) if semantic is not None else lex
        # Semantic similarity helps recall; lexical overlap remains a grounding signal.
        relevance = (0.65 * sem + 0.35 * lex) if semantic is not None else lex
        score = relevance * freshness
        if score <= 0:
            continue
        ranked.append((score, index, item))
    ranked.sort(key=lambda entry: (-entry[0], entry[1]))
    selected = []
    for score, _, item in ranked[:limit]:
        record = {key: value for key, value in item.items() if key != "_digest"}
        record["retrieval_score"] = round(score, 6)
        selected.append(record)
    return {"memories": selected, "method": method, "issues": sorted(set(issues)),
            "candidate_count": len(safe), "execution_authorized": False}


def assess_answer_grounding(
    claims: Sequence[Mapping[str, Any]],
    verified_source_ids: Sequence[str],
    *,
    stale_source_ids: Sequence[str] = (),
) -> dict[str, Any]:
    """Produce conservative, explainable grounding bands, never calibrated probabilities."""
    if (not isinstance(claims, Sequence) or isinstance(claims, (str, bytes))
            or not isinstance(verified_source_ids, Sequence) or isinstance(verified_source_ids, (str, bytes))
            or not isinstance(stale_source_ids, Sequence) or isinstance(stale_source_ids, (str, bytes))):
        return {"band": "low", "review_required": True, "issues": ["invalid_evidence_input"],
                "calibrated_probability": False}
    verified = {item for item in verified_source_ids if isinstance(item, str)}
    stale = {item for item in stale_source_ids if isinstance(item, str)}
    if not claims or len(claims) > 100:
        return {"band": "low", "review_required": True, "issues": ["missing_or_excessive_claims"],
                "calibrated_probability": False}
    supported = 0
    issues = []
    for claim in claims:
        if not isinstance(claim, Mapping):
            issues.append("malformed_claim")
            continue
        refs = claim.get("source_ids")
        if (not isinstance(refs, Sequence) or isinstance(refs, (str, bytes)) or not refs
                or any(not isinstance(ref, str) or not ref for ref in refs)):
            issues.append("claim_without_sources")
            continue
        if any(ref not in verified for ref in refs):
            issues.append("unverified_source")
            continue
        if any(ref in stale for ref in refs):
            issues.append("stale_source")
            continue
        supported += 1
    ratio = supported / len(claims)
    band = "high" if ratio == 1 and not issues else "moderate" if ratio >= 0.5 else "low"
    return {"band": band, "supported_claims": supported, "claim_count": len(claims),
            "support_ratio": round(ratio, 4), "review_required": bool(issues),
            "issues": sorted(set(issues)), "calibrated_probability": False,
            "execution_authorized": False}
