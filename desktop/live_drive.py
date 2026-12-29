"""Gated drive sink for the live loop.

The sink re-checks the capability allow-list, plan_guard, risk, and approvals
immediately before DesktopExecutor.execute_step. A caller cannot skip those
gates by invoking the sink directly. CI uses FakeDesktopExecutor.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Callable

from desktop.live_safety import executor_allow_list, gate_live_steps


class FakeDesktopExecutor:
    """Records gated steps. Never posts OS input."""

    def __init__(self, *, delay_seconds: float = 0.0) -> None:
        self.executed: list[dict[str, Any]] = []
        self.delay_seconds = delay_seconds
        self.interrupt = threading.Event()
        self.signing_private_key_pem = None
        self.device_id = "fake-live-device"
        self.device_token = "fake-live-token"

    def execute_step(self, step: dict[str, Any]) -> dict[str, Any]:
        deadline = time.monotonic() + max(0.0, self.delay_seconds)
        while time.monotonic() < deadline:
            if self.interrupt.is_set():
                return {
                    "success": False,
                    "verified": False,
                    "posted": False,
                    "interrupted": True,
                    "error": "Drive execution was interrupted by pause or stop.",
                }
            time.sleep(0.02)
        if self.interrupt.is_set():
            return {
                "success": False,
                "verified": False,
                "posted": False,
                "interrupted": True,
                "error": "Drive execution was interrupted by pause or stop.",
            }
        self.executed.append(dict(step))
        return {
            "success": True,
            "verified": False,
            "posted": True,
            "dry_run": False,
            "capability": step.get("capability"),
            "fake": True,
        }


class GatedExecutorSink:
    """Only a step that still passes the live safety gate may reach the executor."""

    def __init__(
        self,
        executor: Any,
        *,
        approved_step_ids: Callable[[], set[str]] | None = None,
        interrupt: Callable[[], bool] | None = None,
        input_since_observe: Callable[[], int] | None = None,
    ) -> None:
        self.executor = executor
        self._approved = approved_step_ids or (lambda: set())
        self._interrupt = interrupt or (lambda: False)
        self._input_since_observe = input_since_observe or (lambda: 0)
        self.refused: list[dict[str, Any]] = []

    def interrupt_execution(self) -> None:
        event = getattr(self.executor, "interrupt", None)
        if isinstance(event, threading.Event):
            event.set()
        stop_event = getattr(self.executor, "stop_event", None)
        if isinstance(stop_event, threading.Event):
            stop_event.set()

    def execute(self, step: dict[str, Any]) -> dict[str, Any]:
        if self._interrupt():
            outcome = {
                "success": False,
                "verified": False,
                "posted": False,
                "interrupted": True,
                "error": "Kill switch is active; the executor was not called.",
            }
            self.refused.append({"step": dict(step), "reason": "kill_switch"})
            return outcome
        gate = gate_live_steps(
            [step],
            allowed_capabilities=executor_allow_list(),
            approved_step_ids=self._approved(),
            input_since_observe=self._input_since_observe(),
        )
        ready_ids = {item.get("step_id") for item in gate.get("ready") or []}
        if not gate.get("ok") or step.get("step_id") not in ready_ids:
            reason = "held_for_approval" if gate.get("held") else "safety_gate"
            self.refused.append({"step": dict(step), "reason": reason, "gate": gate})
            return {
                "success": False,
                "verified": False,
                "posted": False,
                "error": "The live safety gate refused this step; the executor was not called.",
                "gate_ok": bool(gate.get("ok")),
            }
        outcome = self.executor.execute_step(step)
        if isinstance(outcome, dict):
            outcome = dict(outcome)
            outcome.setdefault("dry_run", False)
            outcome.setdefault("posted", True)
            return outcome
        return {"success": False, "verified": False, "posted": False, "error": "invalid_executor_outcome"}


def bind_drive_sink(
    *,
    approved_step_ids: Callable[[], set[str]] | None = None,
    interrupt: Callable[[], bool] | None = None,
    input_since_observe: Callable[[], int] | None = None,
    executor: Any | None = None,
) -> tuple[GatedExecutorSink | None, dict[str, Any]]:
    """Bind the paired Windows executor, or a fake executor for CI/dev."""
    if executor is not None:
        sink = GatedExecutorSink(
            executor,
            approved_step_ids=approved_step_ids,
            interrupt=interrupt,
            input_since_observe=input_since_observe,
        )
        kind = "injected"
        return sink, {"bound": True, "kind": kind, "device_id": getattr(executor, "device_id", None)}

    fake_requested = os.getenv("VOSI_LIVE_DRIVE_FAKE", "").strip().lower() in {"1", "true", "yes"}
    if os.name != "nt" or fake_requested or os.getenv("PYTEST_CURRENT_TEST"):
        fake = FakeDesktopExecutor()
        sink = GatedExecutorSink(
            fake,
            approved_step_ids=approved_step_ids,
            interrupt=interrupt,
            input_since_observe=input_since_observe,
        )
        return sink, {"bound": True, "kind": "fake", "device_id": fake.device_id}

    try:
        from desktop.executor import DesktopExecutor

        real = DesktopExecutor(base_url=os.getenv("CHERRY_BACKEND_URL", "http://127.0.0.1:8001"))
    except Exception as exc:
        return None, {"bound": False, "kind": "unavailable", "reason": type(exc).__name__}
    if not real.device_token or not real.device_id:
        return None, {"bound": False, "kind": "unpaired", "reason": "desktop_executor_not_paired"}
    sink = GatedExecutorSink(
        real,
        approved_step_ids=approved_step_ids,
        interrupt=interrupt,
        input_since_observe=input_since_observe,
    )
    return sink, {"bound": True, "kind": "paired", "device_id": real.device_id}
