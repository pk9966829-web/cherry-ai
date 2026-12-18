"""Evidence-grounded reasoning extensions for CHERRY AI.

Pure bounded policies only. Embeddings are supplied by an optional caller; this
module does not call a model, persist memory, mutate plans, or authorize actions.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

from reasoning_assessment import evaluate_goal_satisfaction


def _vector(value: object, *, limit: int = 1536) -> list[float] | None:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or not value or len(value) > limit:
        return None
    result = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            return None
        number = float(item)
        if not math.isfinite(number):
            return None
        result.append(number)
    return result


def match_requirements_with_embeddings(
    requirements: Sequence[Mapping[str, Any]],
    plan_steps: Sequence[Mapping[str, Any]],
    *, threshold: float = 0.72,
) -> dict[str, Any]:
    """Cosine-match caller-supplied vectors; no vector is generated or trusted implicitly."""
    if (not isinstance(requirements, Sequence) or isinstance(requirements, (str, bytes))
            or not isinstance(plan_steps, Sequence) or isinstance(plan_steps, (str, bytes))):
        return {"matches": [], "unmatched": [], "issues": ["invalid_collections"], "coverage_ratio": 0.0}
    try:
        cutoff = float(threshold)
    except (TypeError, ValueError, OverflowError):
        cutoff = 0.72
    if isinstance(threshold, bool) or not math.isfinite(cutoff):
        cutoff = 0.72
    cutoff = min(1.0, max(-1.0, cutoff))
    vectors = []
    for index, step in enumerate(plan_steps[:1000]):
        if not isinstance(step, Mapping):
            continue
        vector = _vector(step.get("embedding"))
        title = step.get("title", step.get("description", ""))
        if vector is not None and isinstance(title, str):
            vectors.append((str(step.get("step_id", index))[:100], title[:500], vector))
    matches, unmatched, issues = [], [], []
    for req in requirements[:50]:
        if not isinstance(req, Mapping) or not isinstance(req.get("text"), str):
            issues.append("invalid_requirement")
            continue
        vector = _vector(req.get("embedding"))
        if vector is None:
            unmatched.append(req["text"][:500])
            issues.append("missing_or_invalid_requirement_embedding")
            continue
        best = None
        for step_id, title, candidate in vectors:
            if len(vector) != len(candidate):
                continue
            denom = math.sqrt(sum(x*x for x in vector) * sum(y*y for y in candidate))
            score = sum(x*y for x, y in zip(vector, candidate)) / denom if denom else 0.0
            if best is None or score > best[0]:
                best = (score, step_id, title)
        if best is not None and best[0] >= cutoff:
            matches.append({"requirement": req["text"][:500], "step_id": best[1],
                            "step_title": best[2], "similarity": round(best[0], 4),
                            "match_method": "caller_supplied_embedding_cosine"})
        else:
            unmatched.append(req["text"][:500])
    total = len(matches) + len(unmatched)
    if len(requirements) > 50:
        issues.append("requirement_limit_applied")
    return {"matches": matches, "unmatched": unmatched,
            "coverage_ratio": round(len(matches)/total, 3) if total else 0.0,
            "issues": sorted(set(issues)), "embedding_provider_invoked": False}


def rank_memory_conflicts_by_provenance(
    conflicts: Sequence[Mapping[str, Any]], *, now: datetime | None = None,
) -> dict[str, Any]:
    """Order detected conflicts by explicit provenance and recency, not memory authority."""
    if not isinstance(conflicts, Sequence) or isinstance(conflicts, (str, bytes)):
        return {"conflicts": [], "issues": ["invalid_conflicts"]}
    if now is not None and not isinstance(now, datetime):
        return {"conflicts": [], "issues": ["invalid_reference_time"]}
    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    ranked = []
    for index, item in enumerate(conflicts[:50]):
        if not isinstance(item, Mapping):
            continue
        source = item.get("source", "unknown")
        source_weight = {"user_explicit": 1.0, "user_confirmed": 0.9,
                         "imported": 0.5, "model_inferred": 0.3}.get(source, 0.2)
        updated = item.get("updated_at")
        age_days = None
        if isinstance(updated, str):
            try:
                parsed = datetime.fromisoformat(updated.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                age_days = max(0.0, (reference - parsed).total_seconds() / 86400)
            except ValueError:
                pass
        recency = 1.0 / (1.0 + age_days / 30.0) if age_days is not None else 0.5
        ranked.append({"conflict": dict(item), "source_weight": source_weight,
                       "recency_weight": round(recency, 3),
                       "review_priority": round(0.7*source_weight + 0.3*recency, 3),
                       "memory_is_authoritative": False, "original_index": index})
    ranked.sort(key=lambda row: (-row["review_priority"], row["original_index"]))
    return {"conflicts": ranked, "count": len(ranked),
            "note": "Priority orders review only; current user instructions remain authoritative."}


def update_clarification_context(
    prior_context: Mapping[str, Any], *, question: str, answer: str,
    resolved_fields: Sequence[str] = (),
) -> dict[str, Any]:
    """Append one bounded clarification turn while preserving prior unresolved questions."""
    if not isinstance(prior_context, Mapping) or not isinstance(question, str) or not isinstance(answer, str):
        return {"valid": False, "issues": ["invalid_context_or_turn"]}
    turns = prior_context.get("turns", [])
    unresolved = prior_context.get("unresolved_fields", [])
    if (not isinstance(turns, Sequence) or isinstance(turns, (str, bytes))
            or not isinstance(unresolved, Sequence) or isinstance(unresolved, (str, bytes))):
        return {"valid": False, "issues": ["invalid_prior_state"]}
    safe_turns = []
    for turn in turns[-9:]:
        if isinstance(turn, Mapping) and isinstance(turn.get("question"), str) and isinstance(turn.get("answer"), str):
            safe_turns.append({"question": turn["question"][:500], "answer": turn["answer"][:500]})
    safe_turns.append({"question": question[:500], "answer": answer[:500]})
    resolved = {field for field in resolved_fields[:20] if isinstance(field, str)}
    remaining = [field[:100] for field in unresolved[:20]
                 if isinstance(field, str) and field not in resolved]
    return {"valid": True, "turns": safe_turns[-10:], "unresolved_fields": remaining,
            "resolved_fields": sorted(resolved), "turn_count": len(safe_turns),
            "ready_for_reassessment": not remaining}


def refine_unexecuted_plan(
    existing_steps: Sequence[Mapping[str, Any]],
    proposed_steps: Sequence[Mapping[str, Any]],
    *, completed_step_ids: Sequence[str] = (),
) -> dict[str, Any]:
    """Validate a proposed plan revision; completed steps are immutable and retained."""
    if any(not isinstance(value, Sequence) or isinstance(value, (str, bytes))
           for value in (existing_steps, proposed_steps, completed_step_ids)):
        return {"accepted": False, "issues": ["invalid_collections"], "steps": []}
    if len(existing_steps) > 1000 or len(proposed_steps) > 1000 or len(completed_step_ids) > 1000:
        return {"accepted": False, "issues": ["plan_limit_exceeded"], "steps": []}
    if any(not isinstance(item, str) or not item.strip() for item in completed_step_ids):
        return {"accepted": False, "issues": ["invalid_completed_step_ids"], "steps": []}
    completed = set(completed_step_ids)
    old = {}
    for step in existing_steps:
        if not isinstance(step, Mapping) or not isinstance(step.get("step_id"), str) or not step["step_id"].strip():
            return {"accepted": False, "issues": ["invalid_existing_step"], "steps": []}
        if step["step_id"] in old:
            return {"accepted": False, "issues": ["duplicate_existing_step_id"], "steps": []}
        old[step["step_id"]] = dict(step)
    new = {}
    for step in proposed_steps:
        if not isinstance(step, Mapping) or not isinstance(step.get("step_id"), str) or not step["step_id"].strip():
            return {"accepted": False, "issues": ["invalid_proposed_step"], "steps": []}
        sid = step["step_id"]
        if sid in new:
            return {"accepted": False, "issues": ["duplicate_proposed_step_id"], "steps": []}
        new[sid] = dict(step)
    issues = []
    for sid in completed:
        if sid not in old or sid not in new or new[sid] != old[sid]:
            issues.append("completed_step_mutation_or_removal")
    if issues:
        return {"accepted": False, "issues": issues, "steps": []}
    ids = set(new)
    indegree = {sid: 0 for sid in ids}
    downstream = {sid: [] for sid in ids}
    for sid, step in new.items():
        deps = step.get("depends_on", [])
        if (not isinstance(deps, Sequence) or isinstance(deps, (str, bytes))
                or any(not isinstance(dep, str) or dep not in ids or dep == sid for dep in deps)
                or len(set(deps)) != len(deps)):
            issues.append("invalid_dependency")
            continue
        indegree[sid] = len(deps)
        for dep in deps:
            downstream[dep].append(sid)
    if not issues:
        ready = [sid for sid, degree in indegree.items() if degree == 0]
        visited = 0
        while ready:
            sid = ready.pop()
            visited += 1
            for child in downstream[sid]:
                indegree[child] -= 1
                if indegree[child] == 0:
                    ready.append(child)
        if visited != len(ids):
            issues.append("dependency_cycle")
    if issues:
        return {"accepted": False, "issues": sorted(set(issues)), "steps": []}
    return {"accepted": True, "issues": [], "steps": list(new.values()),
            "preserved_completed_step_ids": sorted(completed),
            "added_step_ids": sorted(ids-set(old)), "removed_step_ids": sorted(set(old)-ids),
            "execution_authorized": False}


def evaluate_claim_support(
    claims: Sequence[Mapping[str, Any]], evidence: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Map answer claims to cited evidence IDs; unsupported claims are explicitly withheld."""
    if any(not isinstance(value, Sequence) or isinstance(value, (str, bytes))
           for value in (claims, evidence)):
        return {"supported": [], "unsupported": [], "issues": ["invalid_collections"]}
    evidence_by_id = {}
    for item in evidence[:100]:
        if isinstance(item, Mapping) and isinstance(item.get("evidence_id"), str):
            evidence_by_id[item["evidence_id"]] = item
    supported, unsupported, issues = [], [], []
    for claim in claims[:100]:
        if not isinstance(claim, Mapping) or not isinstance(claim.get("text"), str):
            issues.append("invalid_claim")
            continue
        ids = claim.get("evidence_ids", [])
        if not isinstance(ids, Sequence) or isinstance(ids, (str, bytes)) or not ids:
            unsupported.append(claim["text"][:500])
            continue
        valid = [evidence_by_id.get(item) for item in ids if isinstance(item, str)]
        valid = [item for item in valid if item is not None and item.get("verified") is True
                 and isinstance(item.get("snippet"), str) and item["snippet"].strip()]
        if valid and len(valid) == len(ids):
            supported.append({"claim": claim["text"][:500], "evidence_ids": list(ids)[:10],
                              "support_status": "evidence_linked_not_truth_proven"})
        else:
            unsupported.append(claim["text"][:500])
    if len(claims) > 100 or len(evidence) > 100:
        issues.append("evaluation_limit_applied")
    return {"supported": supported, "unsupported": unsupported,
            "supported_count": len(supported), "unsupported_count": len(unsupported),
            "issues": sorted(set(issues)), "truth_guaranteed": False}


def evaluate_end_to_end_mission(
    expected_step_ids: Sequence[str], receipts: Sequence[Mapping[str, Any]],
    claims: Sequence[Mapping[str, Any]], evidence: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Require both verified step receipts and evidence-linked claims for mission completion."""
    goal = evaluate_goal_satisfaction(expected_step_ids, receipts)
    claim_result = evaluate_claim_support(claims, evidence)
    complete = (goal.get("satisfied") is True and not claim_result.get("unsupported")
                and not claim_result.get("issues"))
    return {"state": "verified_complete" if complete else "incomplete_or_unverified",
            "goal_satisfaction": goal, "claim_support": claim_result,
            "success_claim_allowed": bool(complete), "execution_authorized": False}
