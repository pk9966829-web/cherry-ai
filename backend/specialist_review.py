"""Deterministic parent-side review of delegated specialist outputs.

This module aggregates already validated queue results. It never executes or
approves proposed actions and treats specialist text as untrusted data.
"""
from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

MAX_REVIEW_ORDERS = 100
MAX_REVIEW_DELIVERABLE_CHARS = 6000
MAX_REVIEW_ACTIONS_PER_ORDER = 20


def build_specialist_review(work_orders: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Build a stable review packet for a parent task from account-scoped queue rows."""
    if not isinstance(work_orders, (list, tuple)):
        raise ValueError("Specialist work orders must be a list.")
    if len(work_orders) > MAX_REVIEW_ORDERS:
        raise ValueError("Specialist review is limited to 100 work orders.")

    reviewed = []
    seen_order_ids: set[str] = set()
    deliverables: dict[str, list[dict[str, str]]] = {}
    action_groups: dict[str, dict[str, Any]] = {}
    counts = {"assigned": 0, "claimed": 0, "completed": 0, "blocked": 0, "failed": 0, "cancelled": 0}

    for item in work_orders:
        if not isinstance(item, Mapping):
            raise ValueError("Specialist work order entry is invalid.")
        role = item.get("specialist")
        order_id = item.get("work_order_id")
        status = item.get("status")
        if (not isinstance(role, str) or not role or len(role) > 80
                or not isinstance(order_id, str) or not order_id or len(order_id) > 100
                or status not in counts):
            raise ValueError("Specialist work order metadata is invalid.")
        if order_id in seen_order_ids:
            raise ValueError("Specialist review contains a duplicate work order ID.")
        seen_order_ids.add(order_id)
        counts[status] += 1
        result = item.get("result")
        result_status = None
        summary = None
        if result is not None:
            if not isinstance(result, Mapping):
                raise ValueError("Stored specialist result is invalid.")
            # Queue validation adds these flags before persistence. Refuse to
            # represent a result as reviewed if its trust boundary is missing.
            if (result.get("execution_authority") != "none"
                    or result.get("proposed_actions_untrusted") is not True
                    or result.get("requires_parent_runtime_revalidation") is not True):
                raise ValueError("Stored specialist result is missing its safety boundary.")
            result_status = result.get("status")
            summary = result.get("summary")
            if (result_status not in {"completed", "blocked", "failed"}
                    or not isinstance(summary, str) or not summary.strip() or len(summary) > MAX_REVIEW_DELIVERABLE_CHARS
                    or status != result_status):
                raise ValueError("Stored specialist result status or summary is invalid.")
            outputs = result.get("deliverables", {})
            if not isinstance(outputs, Mapping):
                raise ValueError("Stored specialist deliverables are invalid.")
            for name, value in outputs.items():
                if (not isinstance(name, str) or not name or len(name) > 120
                        or not isinstance(value, str) or len(value) > MAX_REVIEW_DELIVERABLE_CHARS):
                    raise ValueError("Stored specialist deliverable is invalid.")
                deliverables.setdefault(name, []).append({
                    "specialist": role,
                    "work_order_id": order_id,
                    "content": value,
                })
            actions = result.get("proposed_actions", [])
            if not isinstance(actions, list):
                raise ValueError("Stored specialist proposals are invalid.")
            if len(actions) > MAX_REVIEW_ACTIONS_PER_ORDER:
                raise ValueError("Specialist result exceeds the proposed-action review limit.")
            for action in actions:
                if not isinstance(action, Mapping):
                    raise ValueError("Stored specialist proposal is invalid.")
                key = json.dumps(action, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                entry = action_groups.setdefault(key, {
                    "action": dict(action), "proposed_by": [], "execution_authority": "none",
                    "requires_parent_runtime_revalidation": True,
                })
                entry["proposed_by"].append({"specialist": role, "work_order_id": order_id})

        reviewed.append({
            "work_order_id": order_id,
            "specialist": role,
            "work_order_status": status,
            "result_status": result_status,
            "summary": summary,
        })

    conflicts = []
    for name, entries in deliverables.items():
        distinct = {entry["content"] for entry in entries}
        if len(distinct) > 1:
            conflicts.append({
                "deliverable": name,
                "work_orders": [entry["work_order_id"] for entry in entries],
                "reason": "Specialists returned different content for the same deliverable.",
            })

    if counts["assigned"] or counts["claimed"]:
        review_status = "incomplete"
    elif counts["cancelled"]:
        review_status = "cancelled"
    elif counts["failed"]:
        review_status = "contains_failures"
    elif counts["blocked"]:
        review_status = "blocked"
    elif conflicts:
        # Conflicting outputs are not a ready-to-accept packet. The parent
        # must resolve the disagreement before relying on any deliverable.
        review_status = "conflicts_require_resolution"
    else:
        review_status = "ready_for_parent_review"

    return {
        "review_status": review_status,
        "counts": counts,
        "work_orders": reviewed,
        "deliverables": deliverables,
        "deliverable_conflicts": conflicts,
        "proposed_actions": list(action_groups.values()),
        "proposed_actions_untrusted": True,
        "execution_authority": "none",
        "requires_parent_runtime_revalidation": True,
        "parent_decision_required": True,
    }
