"""Configured-provider adapter for CHERRY AI's bounded specialist dispatcher."""
from __future__ import annotations

from typing import Any, Mapping

from openai import OpenAI

from agent_runtime import AgentRuntime
from companion_brain import _provider_candidates
from model_routing import order_providers_for_task
from specialist_worker import run_specialist_work_order
from specialist_work_orders import SpecialistWorkOrderStore


def configured_specialist_runner(
    *, store: SpecialistWorkOrderStore, task: Mapping[str, Any],
):
    """Build a server-configured worker runner; secrets never leave this module."""
    # The agent runtime and specialist queue share one SQLite database. Keep a
    # live reader here so worker execution never relies solely on the dispatcher's
    # earlier parent-task snapshot.
    runtime = AgentRuntime(store.database_path)
    providers = _provider_candidates()
    if not providers:
        raise RuntimeError("No specialist model provider is configured.")

    ordered, category, selected_name = order_providers_for_task(
        str(task.get("goal") or "specialist task"), providers
    )
    if not ordered:
        raise RuntimeError("No eligible specialist model provider is configured.")

    # Keep a bounded single-provider choice per work order. The worker persists a
    # failure receipt if generation fails; blindly trying another provider after
    # claim/result persistence would violate the one-claim/one-result lifecycle.
    provider = ordered[0]
    client = OpenAI(
        api_key=provider["api_key"],
        base_url=provider["base_url"],
        timeout=45.0,
        max_retries=0,
    )

    def run(*, task: Mapping[str, Any], work_order: Mapping[str, Any], worker_id: str):
        return run_specialist_work_order(
            store=store,
            task=task,
            work_order=work_order,
            worker_id=worker_id,
            client=client,
            model=provider["model"],
            lease_seconds=120,
            json_mode=provider.get("local") != "true",
            task_loader=lambda: runtime.get_task(str(work_order.get("task_id") or task.get("task_id"))),
        )

    return run, {
        "provider": provider["name"],
        "model": provider["model"],
        "route_category": category,
        "route_selected": selected_name,
    }
