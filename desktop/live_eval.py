"""Scripted live-loop scenarios for CI latency and task-success measurement."""
from __future__ import annotations

import time
from typing import Any

from PIL import Image

from desktop.live_capture import FakeFrameSource, LiveCapturePipeline
from desktop.live_drive import FakeDesktopExecutor
from desktop.live_goal import GoalTracker
from desktop.live_loop import LiveObserveActLoop, ScriptedPlanner


SCENARIOS = [
    {
        "id": "open-notepad-and-type",
        "utterance": "open Notepad and write a shopping list",
        "turns": [
            {
                "speak": "Opening Notepad.",
                "steps": [{
                    "step_id": "launch-1",
                    "capability": "device.app.launch",
                    "arguments": {"app": "notepad"},
                    "title": "Open Notepad",
                }],
            },
            {
                "speak": "Writing the list.",
                "steps": [{
                    "step_id": "type-1",
                    "capability": "device.keyboard.type_text",
                    "arguments": {"text": "milk, eggs"},
                    "title": "Type shopping list",
                }],
            },
        ],
    }
]


def run_scenario(scenario: dict[str, Any]) -> dict[str, Any]:
    frames = [Image.new("RGB", (320, 180), (20 + index * 12, 40, 70)) for index in range(16)]
    capture = LiveCapturePipeline(FakeFrameSource(frames=frames), target_fps=10.0, heartbeat_seconds=0.05)
    executor = FakeDesktopExecutor()
    loop = LiveObserveActLoop(
        capture=capture,
        planner=ScriptedPlanner(list(scenario.get("turns") or [])),
        planner_interval=0.05,
    )
    loop.bind_drive(executor)
    loop.update_transcript(str(scenario.get("utterance") or ""), final=True)
    started = time.perf_counter()
    loop.capture.grant_consent()
    for _ in range(len(scenario.get("turns") or []) + 2):
        loop.tick_once()
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    status = loop.status()
    expected = sum(len(turn.get("steps") or []) for turn in scenario.get("turns") or [])
    success = len(executor.executed) >= expected
    return {
        "id": scenario.get("id"),
        "success": success,
        "executed": len(executor.executed),
        "expected": expected,
        "elapsed_ms": elapsed_ms,
        "timings": status.get("timings"),
        "goal": status.get("goal"),
    }


def run_all() -> dict[str, Any]:
    results = [run_scenario(item) for item in SCENARIOS]
    passed = sum(1 for item in results if item["success"])
    return {
        "scenarios": results,
        "success_rate": round(passed / max(1, len(results)), 3),
        "count": len(results),
    }


if __name__ == "__main__":
    import json
    print(json.dumps(run_all(), indent=2))
