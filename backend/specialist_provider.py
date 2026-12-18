"""Configured-provider adapter for CHERRY AI's bounded specialist dispatcher."""
from __future__ import annotations

from typing import Any, Mapping

from openai import OpenAI

from companion_brain import _provider_candidates
from model_routing import order_providers_for_task
from specialist_worker import run_specialist_work_order
from specialist_work_orders import SpecialistWorkOrderStore


def configured_specialist_runner(
    *, store: SpecialistWorkOrderStore, task: Mapping[str, Any],
):
    """Build a server-configured worker runner; secrets never leave this module."""
    providers = _provider_candidates()
    if not providers:
        raise RuntimeError("No specialist model provider is configured.")

    ordered, category, selected_name = order_providers_for_task(
        str(task.get("goal") or "specialist task"), providers
    )
    if not ordered:
        raise RuntimeError("No eligible specialist model provider is configured.")

    # Build ordered clients before the work order is claimed. The worker may
    # fail over on transport errors while retaining the same claim and attempt.
    configured = []
    for candidate in ordered:
        try:
            candidate_client = OpenAI(
                api_key=candidate["api_key"],
                base_url=candidate["base_url"],
                timeout=45.0,
                max_retries=0,
            )
        except Exception:
            continue
        configured.append((candidate, candidate_client))
    if not configured:
        raise RuntimeError("No specialist model provider could be initialized.")

    # At most two 45-second requests fit safely inside the 120-second work-order
    # lease, leaving time for validation and durable result submission.
    configured = configured[:2]
    provider, client = configured[0]
    fallback_clients = [(candidate_client, candidate["model"])
                        for candidate, candidate_client in configured[1:]]

    def run(*, task: Mapping[str, Any], work_order: Mapping[str, Any], worker_id: str):
        return run_specialist_work_order(
            store=store,
            task=task,
            work_order=work_order,
            worker_id=worker_id,
            client=client,
            model=provider["model"],
            fallback_clients=fallback_clients,
            lease_seconds=120,
        )

    return run, {
        "provider": provider["name"],
        "model": provider["model"],
        "fallback_count": len(fallback_clients),
        "route_category": category,
        "route_preferred": selected_name,
        "route_selected": provider["name"],
    }
