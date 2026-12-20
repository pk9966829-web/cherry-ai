"""Advanced, bounded reasoning adapters for the CHERRY AI intelligence core.

This module owns reasoning contracts only. It does not dispatch actions, grant
permissions, persist secrets, or claim that evidence is true. Provider, storage,
and execution adapters remain explicit caller dependencies.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from typing import Any, Protocol
from urllib.parse import urlsplit

from reasoning_quality import evaluate_goal_coverage, evaluate_plan_coherence
from reasoning_evolution import evaluate_goal_satisfaction


class EmbeddingAdapter(Protocol):
    """An approved adapter must enforce its own network timeout and auth policy."""
    def __call__(self, texts: list[str], *, timeout_seconds: float) -> Sequence[Sequence[float]]: ...


def _lexical_fallback(requirements: Sequence[str], steps: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    result = evaluate_goal_coverage(". ".join(str(x) for x in requirements), steps)
    return {"method": "lexical_fallback", "provider_invoked": False,
            "matches": result.get("covered", []), "unmatched": result.get("uncovered", []),
            "coverage_ratio": result.get("coverage_ratio", 0.0),
            "review_required": bool(result.get("issues") or result.get("uncovered"))}


def match_requirements_with_embeddings(
    requirements: Sequence[str],
    plan_steps: Sequence[Mapping[str, Any]],
    *,
    embedder: EmbeddingAdapter | None = None,
    threshold: float = 0.78,
    timeout_seconds: float = 8.0,
    estimated_cost_usd: float = 0.0,
    max_cost_usd: float = 0.02,
) -> dict[str, Any]:
    """Use caller-supplied embeddings when valid; otherwise fail back to lexical matching.

    The adapter is called once for a bounded batch. Cost is checked before the
    call; vectors are finite, same-dimension and bounded. A sync adapter must
    honor timeout_seconds itself. No model names or credentials are inferred.
    """
    safe_requirements = ([x.strip()[:1000] for x in requirements[:50]
                          if isinstance(x, str) and x.strip()]
                         if isinstance(requirements, Sequence) and not isinstance(requirements, (str, bytes)) else [])
    safe_steps = ([dict(x) for x in plan_steps[:50] if isinstance(x, Mapping)]
                  if isinstance(plan_steps, Sequence) and not isinstance(plan_steps, (str, bytes)) else [])
    fallback = _lexical_fallback(safe_requirements, safe_steps)
    if embedder is None:
        return fallback
    if (isinstance(threshold, bool) or not isinstance(threshold, (int, float))
            or not math.isfinite(float(threshold)) or not 0 < float(threshold) <= 1
            or isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(float(timeout_seconds)) or not 0 < float(timeout_seconds) <= 30
            or isinstance(estimated_cost_usd, bool) or not isinstance(estimated_cost_usd, (int, float))
            or not math.isfinite(float(estimated_cost_usd)) or estimated_cost_usd < 0
            or isinstance(max_cost_usd, bool) or not isinstance(max_cost_usd, (int, float))
            or not math.isfinite(float(max_cost_usd)) or max_cost_usd < 0
            or float(estimated_cost_usd) > float(max_cost_usd)):
        return {**fallback, "fallback_reason": "invalid_budget_or_cost_ceiling"}
    texts = safe_requirements + [str(s.get("title", ""))[:1000] for s in safe_steps]
    if not safe_requirements or not safe_steps or len(texts) > 100:
        return {**fallback, "fallback_reason": "empty_or_oversized_batch"}
    try:
        vectors = embedder(texts, timeout_seconds=float(timeout_seconds))
        if not isinstance(vectors, Sequence) or isinstance(vectors, (str, bytes)) or len(vectors) != len(texts):
            raise ValueError("embedding_count_mismatch")
        normalized: list[list[float]] = []
        dimension = None
        for vector in vectors:
            if not isinstance(vector, Sequence) or isinstance(vector, (str, bytes)) or not 1 <= len(vector) <= 4096:
                raise ValueError("invalid_embedding_shape")
            if dimension is None:
                dimension = len(vector)
            if len(vector) != dimension:
                raise ValueError("embedding_dimension_mismatch")
            row = []
            for value in vector:
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                    raise ValueError("invalid_embedding_value")
                row.append(float(value))
            norm = math.sqrt(sum(v * v for v in row))
            if norm <= 1e-12:
                raise ValueError("zero_embedding")
            normalized.append([v / norm for v in row])
        matches, unmatched = [], []
        step_vectors = normalized[len(safe_requirements):]
        for index, requirement in enumerate(safe_requirements):
            scores = [sum(a * b for a, b in zip(normalized[index], candidate)) for candidate in step_vectors]
            best_index = max(range(len(scores)), key=scores.__getitem__)
            score = scores[best_index]
            record = {"requirement": requirement,
                      "step_id": safe_steps[best_index].get("step_id"),
                      "step_title": str(safe_steps[best_index].get("title", ""))[:300],
                      "similarity": round(score, 6)}
            (matches if score >= float(threshold) else unmatched).append(record)
        ratio = len(matches) / len(safe_requirements)
        return {"method": "embedding_cosine", "provider_invoked": True,
                "matches": matches, "unmatched": unmatched,
                "coverage_ratio": round(ratio, 4), "review_required": bool(unmatched),
                "estimated_cost_usd": float(estimated_cost_usd),
                "execution_authorized": False}
    except Exception as exc:
        return {**fallback, "fallback_reason": type(exc).__name__,
                "provider_invoked": True}


class ClarificationRepository(Protocol):
    """Storage adapter contract; implementations must enforce account partitioning."""
    def load(self, account_id: str, session_id: str) -> Mapping[str, Any] | None: ...
    def save(self, account_id: str, session_id: str, state: Mapping[str, Any]) -> None: ...


def normalize_clarification_session(value: object, *, now: datetime | None = None) -> dict[str, Any]:
    """Validate and bound multi-turn clarification state before repository writes."""
    if not isinstance(value, Mapping):
        return {"turns": [], "unresolved_fields": [], "updated_at": None}
    turns = value.get("turns", [])
    safe_turns = []
    if isinstance(turns, Sequence) and not isinstance(turns, (str, bytes)):
        for turn in turns[-10:]:
            if not isinstance(turn, Mapping):
                continue
            question, answer = turn.get("question"), turn.get("answer")
            if isinstance(question, str) and isinstance(answer, str):
                safe_turns.append({"question": question.strip()[:500], "answer": answer.strip()[:500]})
    unresolved = value.get("unresolved_fields", [])
    safe_unresolved = []
    if isinstance(unresolved, Sequence) and not isinstance(unresolved, (str, bytes)):
        safe_unresolved = list(dict.fromkeys(
            item.strip()[:100] for item in unresolved[:30]
            if isinstance(item, str) and item.strip()
        ))
    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    return {"turns": safe_turns, "unresolved_fields": safe_unresolved,
            "updated_at": reference.astimezone(timezone.utc).isoformat()}


def load_clarification_session(repository: ClarificationRepository, account_id: str, session_id: str) -> dict[str, Any]:
    if not isinstance(account_id, str) or not account_id.strip() or not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("account_id and session_id are required")
    raw = repository.load(account_id, session_id)
    return normalize_clarification_session(raw)


def save_clarification_session(repository: ClarificationRepository, account_id: str,
                               session_id: str, state: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(account_id, str) or not account_id.strip() or not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("account_id and session_id are required")
    normalized = normalize_clarification_session(state)
    repository.save(account_id, session_id, normalized)
    return normalized


def refine_plan_with_history(
    current_steps: Sequence[Mapping[str, Any]],
    proposed_steps: Sequence[Mapping[str, Any]],
    *,
    completed_step_ids: Sequence[str] = (),
    history: Sequence[Mapping[str, Any]] = (),
    max_history: int = 20,
) -> dict[str, Any]:
    """Validate a proposed plan revision while freezing completed step definitions."""
    if (not isinstance(current_steps, Sequence) or isinstance(current_steps, (str, bytes))
            or not isinstance(proposed_steps, Sequence) or isinstance(proposed_steps, (str, bytes))
            or len(current_steps) > 1000 or len(proposed_steps) > 1000
            or type(max_history) is not int or not 1 <= max_history <= 100):
        return {"accepted": False, "reason": "invalid_revision_input", "execution_authorized": False}
    current = [dict(x) for x in current_steps if isinstance(x, Mapping)]
    proposed = [dict(x) for x in proposed_steps if isinstance(x, Mapping)]
    if len(current) != len(current_steps) or len(proposed) != len(proposed_steps):
        return {"accepted": False, "reason": "malformed_step", "execution_authorized": False}
    def index(items):
        output = {}
        for item in items:
            sid = item.get("step_id")
            if not isinstance(sid, str) or not sid.strip() or sid in output:
                return None
            output[sid] = item
        return output
    old, new = index(current), index(proposed)
    if old is None or new is None:
        return {"accepted": False, "reason": "invalid_step_identity", "execution_authorized": False}
    if (not isinstance(completed_step_ids, Sequence) or isinstance(completed_step_ids, (str, bytes))
            or any(not isinstance(item, str) or not item.strip() for item in completed_step_ids)):
        return {"accepted": False, "reason": "invalid_completed_step_ids", "execution_authorized": False}
    completed = set(completed_step_ids)
    if not completed.issubset(old):
        return {"accepted": False, "reason": "unknown_completed_step_id", "execution_authorized": False}
    for sid in completed:
        if sid not in old or new.get(sid) != old[sid]:
            return {"accepted": False, "reason": "completed_step_mutation", "execution_authorized": False}
    coherence = evaluate_plan_coherence(proposed)
    if not coherence.get("coherent"):
        return {"accepted": False, "reason": "invalid_dependency_graph",
                "issues": coherence.get("issues", []), "execution_authorized": False}
    revision = {"revision": len(history) + 1, "created_at": datetime.now(timezone.utc).isoformat(),
                "step_ids": list(new), "completed_step_ids": sorted(completed)}
    prior = [dict(x) for x in history[-max_history:] if isinstance(x, Mapping)] if isinstance(history, Sequence) else []
    return {"accepted": True, "steps": proposed, "history": (prior + [revision])[-max_history:],
            "added_step_ids": sorted(set(new) - set(old)),
            "removed_step_ids": sorted(set(old) - set(new)),
            "execution_authorized": False}


def build_evidence_ledger(sources: Sequence[Mapping[str, Any]],
                          claims: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Create stable source fingerprints and require every claim reference to resolve."""
    source_map: dict[str, dict[str, Any]] = {}
    conflicted_source_ids: set[str] = set()
    issues: list[str] = []
    if not isinstance(sources, Sequence) or isinstance(sources, (str, bytes)):
        sources = []
        issues.append("invalid_source_collection")
    if len(sources) > 100:
        issues.append("source_limit_applied")
    for source in sources[:100]:
        if not isinstance(source, Mapping):
            issues.append("invalid_source_record")
            continue
        source_id, url, snippet = source.get("source_id"), source.get("url"), source.get("snippet")
        if not all(isinstance(x, str) and x.strip() for x in (source_id, url, snippet)):
            issues.append("invalid_source_metadata")
            continue
        source_id = source_id.strip()[:80]
        try:
            parsed = urlsplit(url)
            hostname, port = parsed.hostname, parsed.port
            if (parsed.scheme.lower() != "https" or not hostname or parsed.username or parsed.password
                    or port not in {None, 443} or hostname.lower() == "localhost"
                    or hostname.lower().endswith(".local")):
                issues.append("unsafe_source_authority")
                continue
            try:
                address = ipaddress.ip_address(hostname)
            except ValueError:
                address = None
            if address is not None and not address.is_global:
                issues.append("unsafe_source_authority")
                continue
        except ValueError:
            issues.append("invalid_source_url")
            continue
        digest = hashlib.sha256((url.strip() + "\n" + snippet.strip()).encode("utf-8")).hexdigest()
        record = {"source_id": source_id, "url": url[:2048], "domain": hostname.lower(),
                  "snippet": snippet[:2000], "sha256": digest, "verified": source.get("verified") is True}
        if source_id in conflicted_source_ids:
            continue
        previous = source_map.get(source_id)
        if previous and previous["sha256"] != digest:
            issues.append("conflicting_source_id")
            source_map.pop(source_id, None)
            conflicted_source_ids.add(source_id)
            continue
        if source_id not in source_map:
            source_map[source_id] = record
    reviewed, unsupported = [], []
    if not isinstance(claims, Sequence) or isinstance(claims, (str, bytes)):
        claims = []
        issues.append("invalid_claim_collection")
    if len(claims) > 100:
        issues.append("claim_limit_applied")
    for claim in claims[:100]:
        if not isinstance(claim, Mapping):
            unsupported.append("")
            issues.append("invalid_claim_record")
            continue
        claim_text, refs = claim.get("text"), claim.get("source_ids")
        if (not isinstance(claim_text, str) or not claim_text.strip()
                or not isinstance(refs, Sequence) or isinstance(refs, (str, bytes))
                or not refs or len(refs) > 10
                or any(not isinstance(ref, str) or not ref.strip() for ref in refs)
                or len(set(refs)) != len(refs)):
            unsupported.append(str(claim_text)[:300] if isinstance(claim_text, str) else "")
            continue
        linked = [source_map.get(ref) for ref in refs]
        supported = all(item is not None and item["verified"] is True for item in linked)
        if not supported:
            unsupported.append(claim_text.strip()[:1000])
        reviewed.append({"text": claim_text.strip()[:1000],
                         "source_ids": list(refs) if supported else [ref for ref in refs],
                         "supported": supported,
                         "source_hashes": [item["sha256"] for item in linked] if supported else []})
    return {"sources": list(source_map.values()), "claims": reviewed,
            "unsupported_claims": unsupported, "all_claims_supported": not unsupported and not issues,
            "issues": sorted(set(issues)), "truth_guaranteed": False}

def detect_cross_source_contradictions(assertions: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Detect opposing positions only when distinct source IDs support each side."""
    grouped: dict[str, list[dict[str, str]]] = {}
    if not isinstance(assertions, Sequence) or isinstance(assertions, (str, bytes)):
        return {"contradictions": [], "self_conflicts": [], "review_required": True,
                "issues": ["invalid_assertion_collection"]}
    issues = []
    if len(assertions) > 200:
        issues.append("assertion_limit_applied")
    for item in assertions[:200]:
        if not isinstance(item, Mapping):
            issues.append("invalid_assertion")
            continue
        topic, stance, source, domain = (item.get(k) for k in ("topic", "stance", "source_id", "domain"))
        if not all(isinstance(x, str) and x.strip() for x in (topic, stance, source, domain)):
            issues.append("invalid_assertion_fields")
            continue
        stance = stance.strip().lower()
        if stance not in {"supports", "opposes"}:
            issues.append("invalid_assertion_stance")
            continue
        grouped.setdefault(topic.strip().casefold()[:160], []).append(
            {"stance": stance, "source_id": source.strip()[:80], "domain": domain.casefold()[:255]})
    contradictions, self_conflicts = [], []
    for topic, records in grouped.items():
        by_source: dict[str, set[str]] = {}
        domains: dict[str, str] = {}
        for record in records:
            by_source.setdefault(record["source_id"], set()).add(record["stance"])
            domains[record["source_id"]] = record["domain"]
        self_conflicting = sorted(source for source, stances in by_source.items() if len(stances) > 1)
        supports = sorted(source for source, stances in by_source.items()
                          if "supports" in stances and "opposes" not in stances)
        opposes = sorted(source for source, stances in by_source.items()
                         if "opposes" in stances and "supports" not in stances)
        if self_conflicting:
            self_conflicts.append({"topic": topic, "sources": self_conflicting, "review_required": True})
        if supports and opposes:
            contradictions.append({"topic": topic, "supporting_sources": supports,
                                   "opposing_sources": opposes,
                                   "distinct_domains": len({domains[source] for source in supports + opposes}),
                                   "review_required": True})
    return {"contradictions": contradictions, "self_conflicts": self_conflicts,
            "review_required": bool(contradictions or self_conflicts), "issues": sorted(set(issues)),
            "independence_proven": False, "truth_guaranteed": False}

def evaluate_unified_mission_reasoning(goal: str, plan_steps: Sequence[Mapping[str, Any]], *,
                                       expected_step_ids: Sequence[str],
                                       receipts: Sequence[Mapping[str, Any]],
                                       claims: Sequence[Mapping[str, Any]] = (),
                                       evidence_sources: Sequence[Mapping[str, Any]] = (),
                                       memory_conflicts: Sequence[Mapping[str, Any]] = (),
                                       assertions: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """Combine requirement coverage, exact plan/receipt identity and evidence review."""
    safe_steps = plan_steps if isinstance(plan_steps, Sequence) and not isinstance(plan_steps, (str, bytes)) else []
    coverage = evaluate_goal_coverage(goal, safe_steps)
    coherence = evaluate_plan_coherence(safe_steps)
    ledger = build_evidence_ledger(evidence_sources, claims)
    satisfaction = evaluate_goal_satisfaction(expected_step_ids, receipts)
    contradictions = detect_cross_source_contradictions(assertions)
    blockers = []
    plan_ids = [step.get("step_id") for step in safe_steps if isinstance(step, Mapping)]
    plan_ids_valid = (all(isinstance(item, str) and item.strip() for item in plan_ids)
                      and len(set(plan_ids)) == len(plan_ids))
    expected_valid = (isinstance(expected_step_ids, Sequence) and not isinstance(expected_step_ids, (str, bytes))
                      and all(isinstance(item, str) and item.strip() for item in expected_step_ids)
                      and len(set(expected_step_ids)) == len(expected_step_ids))
    if not coverage.get("coverage_complete"):
        blockers.append("goal_coverage_incomplete")
    if not coherence.get("coherent"):
        blockers.append("plan_incoherent")
    if not expected_valid or not plan_ids_valid or set(expected_step_ids) != set(plan_ids):
        blockers.append("expected_step_set_mismatch")
    if not ledger.get("all_claims_supported"):
        blockers.append("unsupported_claims")
    if not isinstance(memory_conflicts, Sequence) or isinstance(memory_conflicts, (str, bytes)):
        blockers.append("invalid_memory_conflicts")
        conflict_count = 0
    else:
        conflict_count = min(len(memory_conflicts), 100)
        if conflict_count:
            blockers.append("memory_conflicts_need_review")
    if contradictions.get("review_required"):
        blockers.append("source_contradictions_need_review")
    if not satisfaction.get("satisfied"):
        blockers.append("execution_receipts_incomplete")
    return {"status": "verified" if not blockers else "review_required",
            "blockers": blockers, "goal_coverage": coverage, "plan_coherence": coherence,
            "evidence_ledger": ledger, "goal_satisfaction": satisfaction,
            "source_contradictions": contradictions, "memory_conflict_count": conflict_count,
            "execution_authorized": False, "truth_guaranteed": False}
