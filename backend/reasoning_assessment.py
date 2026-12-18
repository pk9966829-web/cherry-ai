"""Bounded, explainable reasoning assessments for the CHERRY AI intelligence core.

All scores are heuristics. This module never authorizes, dispatches, or executes work.
"""
from __future__ import annotations

import ipaddress
import math
import re
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

_TOKEN = re.compile(r"[a-z0-9]+", re.I)
_STOP = {"a", "an", "and", "are", "as", "at", "be", "by", "do", "for", "from",
         "get", "give", "i", "in", "into", "is", "it", "me", "my", "of", "on",
         "or", "our", "please", "the", "their", "them", "this", "to", "we", "with",
         "you", "your"}
# Small, auditable concept groups; deliberately not represented as an embedding model.
_CONCEPTS = (
    {"build", "create", "implement", "develop", "make"},
    {"verify", "validate", "test", "confirm", "check"},
    {"remove", "delete", "exclude", "disable"},
    {"preserve", "keep", "retain", "maintain"},
    {"fast", "quick", "low-latency", "responsive"},
    {"secure", "safe", "protected", "private"},
    {"document", "docs", "documentation", "guide"},
    {"mobile", "android", "phone", "handset"},
    {"desktop", "windows", "pc", "computer"},
)
_CONCEPT_INDEX = {term: index for index, group in enumerate(_CONCEPTS) for term in group}


def _terms(value: object) -> set[str]:
    if not isinstance(value, str):
        return set()
    return {t.casefold() for t in _TOKEN.findall(value[:12000]) if t.casefold() not in _STOP and len(t) > 1}


def _concept_terms(value: object) -> set[str]:
    terms = _terms(value)
    return terms | {f"concept:{_CONCEPT_INDEX[t]}" for t in terms if t in _CONCEPT_INDEX}


def evaluate_semantic_requirement_matching(
    requirements: Sequence[Mapping[str, Any]], plan_steps: Sequence[Mapping[str, Any]],
    *, threshold: float = 0.30,
) -> dict[str, Any]:
    """Match using explicit synonym groups plus lexical overlap; not embedding semantics."""
    if (not isinstance(requirements, Sequence) or isinstance(requirements, (str, bytes))
            or not isinstance(plan_steps, Sequence) or isinstance(plan_steps, (str, bytes))):
        return {"matches": [], "unmatched": [], "issues": ["invalid_collections"], "coverage_ratio": 0.0}
    reqs, steps = requirements[:50], plan_steps[:1000]
    try:
        cutoff = float(threshold)
    except (TypeError, ValueError, OverflowError):
        cutoff = 0.30
    if isinstance(threshold, bool) or not math.isfinite(cutoff):
        cutoff = 0.30
    cutoff = min(1.0, max(0.1, cutoff))
    candidates = []
    for index, step in enumerate(steps):
        if not isinstance(step, Mapping):
            continue
        title = step.get("title", step.get("description", ""))
        if isinstance(title, str) and title.strip():
            candidates.append((str(step.get("step_id", index))[:100], title[:2000], _concept_terms(title)))
    matches, unmatched = [], []
    for req in reqs:
        if not isinstance(req, Mapping) or not isinstance(req.get("text"), str):
            continue
        text = req["text"][:500]
        terms = _concept_terms(text)
        best = None
        for step_id, title, candidate_terms in candidates:
            overlap = len(terms & candidate_terms) / max(1, len(terms))
            if best is None or overlap > best[0]:
                best = (overlap, step_id, title)
        if best and best[0] >= cutoff:
            matches.append({"requirement": text, "step_id": best[1],
                            "step_title": best[2], "score": round(best[0], 3),
                            "match_method": "lexical_and_curated_concepts"})
        else:
            unmatched.append(text)
    total = len(matches) + len(unmatched)
    return {"matches": matches, "unmatched": unmatched,
            "coverage_ratio": round(len(matches) / total, 3) if total else 0.0,
            "issues": ["requirement_limit_applied"] if len(requirements) > 50 else [],
            "is_embedding_semantic": False}


def detect_memory_instruction_conflicts(
    current_instructions: str, memories: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Surface direct lexical opposition between current instructions and stored facts."""
    if not isinstance(current_instructions, str) or not isinstance(memories, Sequence) or isinstance(memories, (str, bytes)):
        return {"conflicts": [], "issues": ["invalid_inputs"], "requires_clarification": False}
    current = _terms(current_instructions)
    conflicts = []
    opposites = (("include", "exclude"), ("enable", "disable"), ("keep", "remove"),
                 ("preserve", "delete"), ("public", "private"), ("online", "offline"))
    for index, memory in enumerate(memories[:50]):
        if not isinstance(memory, Mapping):
            continue
        statement = memory.get("content", memory.get("value", ""))
        if not isinstance(statement, str):
            continue
        prior = _terms(statement)
        shared = sorted((current & prior) - {word for pair in opposites for word in pair})
        polarity = next(((a, b) for a, b in opposites
                         if (a in current and b in prior) or (b in current and a in prior)), None)
        if polarity and shared:
            conflicts.append({"memory_index": index, "memory_key": str(memory.get("key", ""))[:100],
                              "current_instruction": current_instructions[:300],
                              "stored_statement": statement[:300],
                              "opposing_terms": list(polarity), "shared_terms": shared[:8]})
    return {"conflicts": conflicts, "count": len(conflicts),
            "requires_clarification": bool(conflicts),
            "note": "Stored memory is contextual evidence, never authority over a current instruction."}


def decide_clarification(
    *, missing_required_fields: Sequence[str] = (), conflict_count: int = 0,
    ambiguity_count: int = 0, irreversible_action: bool = False,
) -> dict[str, Any]:
    """Choose ask/continue/review using explicit blockers, without inventing missing facts."""
    missing = [item[:80] for item in missing_required_fields[:20] if isinstance(item, str) and item.strip()]
    conflicts = conflict_count if type(conflict_count) is int and conflict_count >= 0 else 100
    ambiguities = ambiguity_count if type(ambiguity_count) is int and ambiguity_count >= 0 else 100
    if missing or conflicts:
        return {"decision": "ask_user", "blocking_questions": missing[:1],
                "reasons": (["required_information_missing"] if missing else []) +
                           (["instruction_conflict"] if conflicts else []),
                "execution_authorized": False}
    if ambiguities or irreversible_action:
        return {"decision": "review_before_action",
                "reasons": (["plan_ambiguity"] if ambiguities else []) +
                           (["irreversible_action_requires_review"] if irreversible_action else []),
                "execution_authorized": False}
    return {"decision": "continue_reasoning", "reasons": [], "execution_authorized": False}


def adaptive_reasoning_budget(
    *, complexity_score: int, uncertainty: float = 0.0, latency_sensitive: bool = False,
) -> dict[str, Any]:
    """Return bounded advisory reasoning budgets; never a device/runtime permission."""
    complexity = complexity_score if type(complexity_score) is int else 3
    complexity = max(0, min(7, complexity))
    try:
        uncertainty_value = float(uncertainty)
    except (TypeError, ValueError, OverflowError):
        uncertainty_value = 1.0
    if isinstance(uncertainty, bool) or not math.isfinite(uncertainty_value):
        uncertainty_value = 1.0
    uncertainty_value = min(1.0, max(0.0, uncertainty_value))
    tier = "deep" if complexity >= 5 or uncertainty_value >= 0.65 else "standard" if complexity >= 2 or uncertainty_value >= 0.25 else "light"
    limits = {"light": (2, 4, 3), "standard": (4, 8, 6), "deep": (6, 12, 10)}[tier]
    if latency_sensitive:
        limits = (max(1, limits[0] - 1), max(2, limits[1] - 2), max(2, limits[2] - 2))
    return {"tier": tier, "max_reasoning_passes": limits[0],
            "max_candidate_steps": limits[1], "max_context_sources": limits[2],
            "uncertainty": round(uncertainty_value, 3), "advisory_only": True}


def evaluate_evidence_quality(sources: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Score source completeness, HTTPS provenance and domain diversity with bounded heuristics."""
    if not isinstance(sources, Sequence) or isinstance(sources, (str, bytes)):
        return {"score": 0.0, "quality": "unusable", "accepted_count": 0, "issues": ["invalid_sources"]}
    accepted, issues, domains = [], [], set()
    for index, source in enumerate(sources[:50]):
        if not isinstance(source, Mapping):
            issues.append("invalid_source_record")
            continue
        url, title, snippet = source.get("url"), source.get("title"), source.get("snippet")
        if not all(isinstance(v, str) for v in (url, title, snippet)):
            issues.append("missing_typed_metadata")
            continue
        try:
            parsed = urlsplit(url)
            host = parsed.hostname.casefold() if parsed.hostname else ""
            ip_literal = None
            try:
                ip_literal = ipaddress.ip_address(host)
            except ValueError:
                pass
            public_ip = ip_literal is None or ip_literal.is_global
            safe_url = (parsed.scheme == "https" and bool(host) and not parsed.username
                        and not parsed.password and not parsed.port and public_ip)
        except ValueError:
            safe_url, host = False, ""
        if not safe_url or host in {"localhost"} or host.endswith(".local"):
            issues.append("unsafe_or_invalid_source_url")
            continue
        if not title.strip() or not snippet.strip():
            issues.append("incomplete_source_content")
            continue
        domains.add(host.removeprefix("www."))
        accepted.append({"source_index": index, "domain": host, "has_title": True, "has_snippet": True})
    count = len(accepted)
    completeness = min(1.0, count / 3)
    diversity = min(1.0, len(domains) / max(1, min(count, 3)))
    score = round(0.7 * completeness + 0.3 * diversity, 3) if count else 0.0
    quality = "strong" if score >= 0.8 else "limited" if score >= 0.4 else "weak" if count else "unusable"
    return {"score": score, "quality": quality, "accepted_count": count,
            "distinct_domains": len(domains), "accepted": accepted,
            "issues": sorted(set(issues)), "is_truth_guaranteed": False}


def evaluate_goal_satisfaction(
    expected_step_ids: Sequence[str], receipts: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Evaluate goal completion strictly from one verified successful receipt per expected step."""
    if (not isinstance(expected_step_ids, Sequence) or isinstance(expected_step_ids, (str, bytes))
            or not isinstance(receipts, Sequence) or isinstance(receipts, (str, bytes))):
        return {"satisfied": False, "issues": ["invalid_collections"], "execution_authorized": False}
    expected = list(expected_step_ids[:1000])
    records = list(receipts[:2000])
    if len(expected_step_ids) > 1000 or len(receipts) > 2000:
        return {"satisfied": False, "issues": ["evaluation_limit_exceeded"], "execution_authorized": False}
    if any(not isinstance(item, str) or not item.strip() for item in expected) or len(set(expected)) != len(expected):
        return {"satisfied": False, "issues": ["invalid_or_duplicate_expected_ids"], "execution_authorized": False}
    by_id: dict[str, list[Mapping[str, Any]]] = {}
    issues = []
    for receipt in records:
        if not isinstance(receipt, Mapping):
            issues.append("invalid_receipt")
            continue
        step_id = receipt.get("step_id")
        if not isinstance(step_id, str) or not step_id.strip():
            issues.append("receipt_missing_step_id")
            continue
        by_id.setdefault(step_id, []).append(receipt)
    missing, failed, verified = [], [], []
    for step_id in expected:
        entries = by_id.get(step_id, [])
        if len(entries) != 1:
            (missing if not entries else failed).append(step_id)
            continue
        receipt = entries[0]
        if receipt.get("status") == "completed" and receipt.get("verified") is True:
            verified.append(step_id)
        else:
            failed.append(step_id)
    unexpected = sorted(set(by_id) - set(expected))
    if unexpected:
        issues.append("unexpected_receipts")
    if missing:
        issues.append("missing_receipts")
    if failed:
        issues.append("unverified_or_duplicate_receipts")
    satisfied = bool(expected) and len(verified) == len(expected) and not issues
    return {"satisfied": satisfied, "expected_count": len(expected),
            "verified_step_ids": verified, "missing_step_ids": missing,
            "failed_step_ids": failed, "unexpected_step_ids": unexpected,
            "issues": sorted(set(issues)), "execution_authorized": False,
            "note": "Receipt evaluation is evidence of reported outcomes, not permission to execute."}
