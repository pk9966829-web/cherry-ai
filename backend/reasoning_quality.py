"""Deterministic, advisory diagnostics for goal and plan reasoning quality.

These helpers expose explainable signals to the intelligence layer. They do not
execute tasks, grant capabilities, or claim calibrated model confidence.
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

_TOKEN = re.compile(r"\b[a-z0-9][a-z0-9'-]{1,}\b", re.I)
_STOP = {
    "a", "an", "and", "are", "as", "at", "be", "by", "do", "for", "from",
    "get", "give", "i", "in", "into", "is", "it", "me", "my", "of", "on",
    "or", "our", "please", "so", "that", "the", "their", "them", "then",
    "there", "this", "to", "us", "we", "with", "you", "your",
}
_KIND_RULES = (
    ("constraint", re.compile(r"\b(must|must not|never|only|without|within|at least|at most|under|before|after)\b", re.I)),
    ("verification", re.compile(r"\b(test|verify|validate|confirm|prove|check|measure|audit)\b", re.I)),
    ("deliverable", re.compile(r"\b(build|create|implement|write|produce|deliver|generate|design)\b", re.I)),
)
_VAGUE = re.compile(
    r"\b(stuff|things|something|somehow|etc\.?|as needed|appropriately|"
    r"properly|make it good|handle it|fix it|optimize it|improve it)\b", re.I
)
_UNRESOLVED = re.compile(r"\b(it|this|that|these|those|them|there)\b", re.I)
_POLARITY = {
    "include": ("include", "exclude"),
    "enable": ("enable", "disable"),
    "keep": ("keep", "remove"),
    "merge": ("merge", "do not merge"),
    "publish": ("publish", "keep private"),
    "online": ("online", "offline"),
}


def _tokens(value: str) -> set[str]:
    return {token.casefold() for token in _TOKEN.findall(value) if token.casefold() not in _STOP}


def _bounded_text(value: object, limit: int = 12000) -> str:
    return value[:limit].strip() if isinstance(value, str) else ""


def _step_fields(step: object, index: int) -> tuple[str, str, tuple[str, ...], str]:
    if isinstance(step, str):
        return str(index), step[:2000], (), ""
    if not isinstance(step, Mapping):
        return str(index), "", (), "invalid_step"
    raw_id = step.get("step_id", step.get("id"))
    raw_title = step.get("title", step.get("description", step.get("action", "")))
    raw_deps = step.get("depends_on", ())
    step_id = raw_id.strip()[:100] if isinstance(raw_id, str) and raw_id.strip() else str(index)
    title = raw_title.strip()[:2000] if isinstance(raw_title, str) else ""
    issue = "" if isinstance(raw_id, str) and raw_id.strip() else "missing_step_id"
    if not isinstance(raw_deps, Sequence) or isinstance(raw_deps, (str, bytes)):
        return step_id, title, (), "invalid_dependencies"
    deps = tuple(item.strip()[:100] for item in raw_deps if isinstance(item, str) and item.strip())
    if len(deps) != len(raw_deps):
        return step_id, title, deps, "invalid_dependencies"
    if len(set(deps)) != len(deps):
        return step_id, title, deps, "duplicate_dependencies"
    return step_id, title, deps, issue


def extract_goal_requirements(goal: str, *, max_requirements: int = 30) -> dict[str, Any]:
    """Split explicit goal clauses into bounded, typed requirements without inventing details."""
    text = _bounded_text(goal)
    limit = max(0, min(max_requirements, 50)) if type(max_requirements) is int else 30
    clauses = re.split(r"[\n\r;]+|(?<=[.!?])\s+", text)
    requirements: list[dict[str, str]] = []
    seen: set[str] = set()
    if limit == 0:
        return {"requirements": [], "count": 0, "truncated": bool(text), "has_goal": bool(text)}
    truncated = False
    for clause_index, clause in enumerate(clauses):
        normalized = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", clause).strip()
        normalized = re.sub(r"\s+", " ", normalized)[:500]
        key = normalized.casefold().strip(" .!?")
        if len(_tokens(normalized)) < 2 or key in seen:
            continue
        seen.add(key)
        kind = next((name for name, pattern in _KIND_RULES if pattern.search(normalized)), "requirement")
        requirements.append({"text": normalized, "kind": kind})
        if len(requirements) >= limit:
            truncated = any(part.strip() for part in clauses[clause_index + 1:])
            break
    return {
        "requirements": requirements,
        "count": len(requirements),
        "truncated": truncated,
        "has_goal": bool(text),
    }


def evaluate_goal_coverage(
    goal: str,
    plan_steps: Sequence[object],
    *,
    minimum_overlap: float = 0.34,
) -> dict[str, Any]:
    """Match each explicit goal clause to the best plan step using transparent lexical overlap."""
    extracted = extract_goal_requirements(goal)
    if not isinstance(plan_steps, Sequence) or isinstance(plan_steps, (str, bytes)):
        return {"coverage_ratio": 0.0, "covered": [], "uncovered": extracted["requirements"],
                "issues": ["invalid_plan_steps"], "coverage_complete": False}
    steps = [_step_fields(step, index) for index, step in enumerate(plan_steps[:1000])]
    step_tokens = [(step_id, title, _tokens(title)) for step_id, title, _, _ in steps if title]
    covered: list[dict[str, str]] = []
    uncovered: list[dict[str, str]] = []
    threshold = minimum_overlap if isinstance(minimum_overlap, (int, float)) and not isinstance(minimum_overlap, bool) else 0.34
    try:
        threshold = float(threshold)
    except (TypeError, ValueError, OverflowError):
        threshold = 0.34
    if not (0.0 < threshold < float("inf")):
        threshold = 0.34
    threshold = max(0.1, min(threshold, 1.0))
    for requirement in extracted["requirements"]:
        terms = _tokens(requirement["text"])
        best: tuple[float, str, str] | None = None
        for step_id, title, candidate_terms in step_tokens:
            overlap = len(terms & candidate_terms) / max(1, len(terms))
            current = (overlap, step_id, title)
            if best is None or current[0] > best[0]:
                best = current
        if best and best[0] >= threshold:
            covered.append({"requirement": requirement["text"], "step_id": best[1],
                            "step_title": best[2], "overlap": round(best[0], 3)})
        else:
            uncovered.append(requirement)
    total = len(extracted["requirements"])
    ratio = len(covered) / total if total else 0.0
    issues = []
    if not total:
        issues.append("no_extractable_requirements")
    if uncovered:
        issues.append("uncovered_goal_requirements")
    if len(plan_steps) > 1000:
        issues.append("plan_step_limit_exceeded")
    return {"coverage_ratio": round(ratio, 3), "covered": covered, "uncovered": uncovered,
            "issues": issues, "coverage_complete": bool(total and not uncovered and not issues)}


def detect_instruction_conflicts(text: str) -> dict[str, Any]:
    """Find narrow, explicit opposing instruction pairs; avoid guessing implicit intent."""
    source = _bounded_text(text)
    clauses = [part.strip() for part in re.split(r"[\n\r;]+|(?<=[.!?])\s+", source) if part.strip()]
    conflicts: list[dict[str, str]] = []
    for index, left in enumerate(clauses):
        left_lower = left.casefold()
        for right in clauses[index + 1:]:
            right_lower = right.casefold()
            for topic, (positive, negative) in _POLARITY.items():
                pair = (positive in left_lower and negative in right_lower) or (
                    negative in left_lower and positive in right_lower
                )
                if not pair:
                    continue
                left_terms, right_terms = _tokens(left), _tokens(right)
                shared = sorted(left_terms & right_terms)
                # Require a shared subject beyond the polarity words.
                if shared:
                    conflicts.append({"topic": topic, "first_instruction": left[:300],
                                      "second_instruction": right[:300],
                                      "shared_subject_terms": shared[:8]})
                break
    return {"conflicts": conflicts, "count": len(conflicts), "has_conflict": bool(conflicts)}


def detect_plan_ambiguities(plan_steps: Sequence[object]) -> dict[str, Any]:
    """Flag vague wording and missing action/outcome fields for human clarification."""
    if not isinstance(plan_steps, Sequence) or isinstance(plan_steps, (str, bytes)):
        return {"ambiguities": [], "issues": ["invalid_plan_steps"], "count": 0}
    ambiguities: list[dict[str, str]] = []
    for index, step in enumerate(plan_steps[:1000]):
        step_id, title, _, field_issue = _step_fields(step, index)
        if field_issue:
            ambiguities.append({"step_id": step_id, "code": field_issue,
                                "detail": "Dependency declaration is not a valid sequence."})
        if not title:
            ambiguities.append({"step_id": step_id, "code": "missing_step_description",
                                "detail": "Provide a concrete action and expected result."})
            continue
        vague = _VAGUE.search(title)
        if vague:
            ambiguities.append({"step_id": step_id, "code": "vague_instruction",
                                "detail": f"Replace vague wording '{vague.group(0)}' with a measurable action."})
        if _UNRESOLVED.search(title) and len(_tokens(title)) <= 5:
            ambiguities.append({"step_id": step_id, "code": "unresolved_reference",
                                "detail": "Clarify what the pronoun or location refers to."})
        if not re.search(r"\b(verify|check|confirm|test|measure|ensure|compare|save|create|open|close|send|write|read|search|install|update|delete|click|type|launch|set|turn|enable|disable|build|implement|collect|analy[sz]e|review|record|export|import)\b", title, re.I):
            ambiguities.append({"step_id": step_id, "code": "unclear_action",
                                "detail": "State the concrete action this step performs."})
    return {"ambiguities": ambiguities, "count": len(ambiguities),
            "issues": ["plan_step_limit_exceeded"] if len(plan_steps) > 1000 else []}


def evaluate_plan_coherence(plan_steps: Sequence[object]) -> dict[str, Any]:
    """Validate unique IDs and dependency graph integrity using an iterative topological pass."""
    if not isinstance(plan_steps, Sequence) or isinstance(plan_steps, (str, bytes)):
        return {"coherent": False, "issues": ["invalid_plan_steps"], "topological_order": []}
    if len(plan_steps) > 1000:
        return {"coherent": False, "issues": ["plan_step_limit_exceeded"], "topological_order": []}
    records = [_step_fields(step, index) for index, step in enumerate(plan_steps)]
    ids = [record[0] for record in records]
    issues: list[str] = []
    if len(set(ids)) != len(ids):
        issues.append("duplicate_step_ids")
    known = set(ids)
    edges: dict[str, set[str]] = {step_id: set() for step_id in known}
    indegree = {step_id: 0 for step_id in known}
    for step_id, _, deps, field_issue in records:
        if field_issue:
            issues.append(field_issue)
        for dependency in deps:
            if dependency not in known:
                issues.append("unknown_dependency")
            elif dependency == step_id:
                issues.append("self_dependency")
            elif dependency not in edges[step_id]:
                edges[step_id].add(dependency)
                indegree[step_id] += 1
    ready = sorted(step_id for step_id, degree in indegree.items() if degree == 0)
    order: list[str] = []
    while ready:
        current = ready.pop(0)
        order.append(current)
        for step_id in sorted(edges):
            if current in edges[step_id]:
                indegree[step_id] -= 1
                if indegree[step_id] == 0:
                    ready.append(step_id)
                    ready.sort()
    if len(order) != len(known):
        issues.append("dependency_cycle")
    return {"coherent": not issues, "issues": sorted(set(issues)),
            "topological_order": order if not issues else []}


def assess_reasoning_confidence(
    *,
    goal_coverage: Mapping[str, Any],
    plan_coherence: Mapping[str, Any],
    ambiguities: Mapping[str, Any],
    instruction_conflicts: Mapping[str, Any],
    evidence_count: int = 0,
) -> dict[str, Any]:
    """Return an explainable confidence band, never a calibrated probability."""
    goal_coverage = goal_coverage if isinstance(goal_coverage, Mapping) else {}
    plan_coherence = plan_coherence if isinstance(plan_coherence, Mapping) else {}
    ambiguities = ambiguities if isinstance(ambiguities, Mapping) else {}
    instruction_conflicts = instruction_conflicts if isinstance(instruction_conflicts, Mapping) else {}
    coverage = goal_coverage.get("coverage_ratio", 0.0)
    coverage = float(coverage) if isinstance(coverage, (int, float)) and not isinstance(coverage, bool) else 0.0
    if not (0.0 <= coverage <= 1.0):
        coverage = 0.0
    coherent = plan_coherence.get("coherent") is True
    ambiguity_count = ambiguities.get("count", 0)
    ambiguity_count = ambiguity_count if type(ambiguity_count) is int and ambiguity_count >= 0 else 100
    conflict_count = instruction_conflicts.get("count", 0)
    conflict_count = conflict_count if type(conflict_count) is int and conflict_count >= 0 else 100
    evidence_count = evidence_count if type(evidence_count) is int and evidence_count >= 0 else 0
    reasons: list[str] = []
    if coverage < 1:
        reasons.append("goal_coverage_incomplete")
    if not coherent:
        reasons.append("plan_not_coherent")
    if ambiguity_count:
        reasons.append("plan_has_ambiguities")
    if conflict_count:
        reasons.append("instructions_conflict")
    if evidence_count == 0:
        reasons.append("no_external_evidence_counted")
    score = coverage * 0.45 + (0.25 if coherent else 0.0)
    score += max(0.0, 0.2 - min(ambiguity_count, 10) * 0.02)
    score += 0.1 if evidence_count > 0 else 0.0
    score -= min(conflict_count, 5) * 0.1
    score = max(0.0, min(score, 1.0))
    band = "high" if score >= 0.85 and not reasons else "moderate" if score >= 0.55 else "low"
    return {"confidence_band": band, "diagnostic_score": round(score, 3),
            "is_calibrated_probability": False, "reasons": reasons,
            "requires_clarification": bool(conflict_count or ambiguity_count or coverage < 1)}
