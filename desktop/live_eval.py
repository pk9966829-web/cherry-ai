"""Scripted live-loop scenarios for CI latency and task-success measurement."""
from __future__ import annotations

import time
from typing import Any

from PIL import Image

from desktop.live_capture import FakeFrameSource, LiveCapturePipeline
from desktop.live_drive import FakeDesktopExecutor
from desktop.live_loop import LiveObserveActLoop, ScriptedPlanner


def _step(step_id: str, capability: str, arguments: dict[str, Any], title: str) -> dict[str, Any]:
    return {"step_id": step_id, "capability": capability, "arguments": arguments, "title": title}


SCENARIOS = [
    {
        "id": "open-notepad-and-type",
        "utterance": "open Notepad and write a shopping list",
        "unchanged_observation_after_action": True,
        "turns": [
            {"speak": "Opening Notepad.", "steps": [_step("launch-1", "device.app.launch", {"app": "notepad"}, "Open Notepad")]},
            # Explicitly observe the newly launched app before sending input.
            # This mirrors the live-loop safety barrier and avoids treating a
            # successful launch as proof that the target window is ready.
            {"speak": "Checking that Notepad is ready.", "steps": [_step("observe-1", "screen.observe", {}, "Verify Notepad is ready")]},
            {"speak": "Writing the list.", "steps": [_step("type-1", "device.keyboard.type_text", {"text": "milk, eggs"}, "Type shopping list")]},
        ],
        "expect_executed": ["device.app.launch", "device.keyboard.type_text"],
    },
    {
        "id": "switch-to-notepad",
        "utterance": "switch to Notepad",
        "turns": [{"speak": "Switching.", "steps": [_step("focus-1", "device.window.focus", {"title": "Notepad"}, "Focus Notepad")]}],
        "expect_executed": ["device.window.focus"],
    },
    {
        "id": "open-https-page",
        "utterance": "open the example page",
        "turns": [{"speak": "Opening the page.", "steps": [_step("url-1", "device.browser.open_url", {"url": "https://example.com"}, "Open page")]}],
        "expect_executed": ["device.browser.open_url"],
    },
    {
        "id": "find-on-page",
        "utterance": "find pricing on the page",
        "turns": [{"speak": "Finding pricing.", "steps": [_step("find-1", "device.browser.find", {"query": "pricing"}, "Find pricing")]}],
        "expect_executed": ["device.browser.find"],
    },
    {
        "id": "clipboard-write-needs-approval",
        "utterance": "copy the shopping list",
        "turns": [{"speak": "Copying.", "steps": [_step("clip-1", "device.clipboard.write", {"text": "milk"}, "Copy list")]}],
        "expect_held": True,
        "expect_executed": [],
    },
    {
        "id": "dialog-cancel-needs-approval",
        "utterance": "cancel the dialog",
        "turns": [{"speak": "Canceling.", "steps": [_step("dlg-1", "device.dialog.respond", {"choice": "cancel"}, "Cancel dialog")]}],
        "expect_held": True,
        "expect_executed": [],
    },
    {
        "id": "reject-shell",
        "utterance": "run a shell command",
        "turns": [{"speak": "No.", "steps": [_step("bad-1", "device.shell.run", {"cmd": "calc"}, "Shell")]}],
        "expect_rejected": True,
        "expect_executed": [],
    },
    {
        "id": "observe-then-scroll",
        "utterance": "scroll the page",
        "turns": [
            {"speak": "Looking.", "steps": [_step("obs-1", "screen.observe", {}, "Observe")]},
            {"speak": "Scrolling.", "steps": [_step("scroll-1", "device.mouse.scroll", {"x": 40, "y": 40, "delta": 120}, "Scroll")]},
        ],
        "expect_executed": ["device.mouse.scroll"],
    },
    {
        "id": "pause-interrupts",
        "utterance": "open Notepad",
        "turns": [{"speak": "Opening.", "steps": [_step("launch-2", "device.app.launch", {"app": "notepad"}, "Open Notepad")]}],
        "pause_before_tick": True,
        "expect_executed": [],
    },
    {
        "id": "file-save-needs-approval",
        "utterance": "save the file",
        "turns": [{"speak": "Saving.", "steps": [_step("file-1", "device.dialog.file", {"action": "save", "root": "documents", "relative_path": "list.txt"}, "Save file")]}],
        "expect_held": True,
        "expect_executed": [],
    },
]


def run_scenario(scenario: dict[str, Any]) -> dict[str, Any]:
    if scenario.get("unchanged_observation_after_action"):
        # A new observation may be byte-identical after an action; its timestamp
        # still makes it fresh and must unblock the next planner turn.
        frames = [Image.new("RGB", (320, 180), (32, 48, 72)) for _ in range(16)]
    else:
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
    if scenario.get("pause_before_tick"):
        loop._paused.set()
        loop._kill.set()
    for _ in range(len(scenario.get("turns") or []) + 3):
        if loop.interrupted() and scenario.get("pause_before_tick"):
            break
        loop.tick_once()
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    status = loop.status()
    executed = [str(step.get("capability") or "") for step in executor.executed]
    expected = list(scenario.get("expect_executed") or [])
    success = executed[: len(expected)] == expected or (not expected and not executed)
    if scenario.get("expect_held"):
        success = bool(status.get("held")) and not executed
    if scenario.get("expect_rejected"):
        success = "plan_guard_rejected" in loop._history and not executed
    if scenario.get("pause_before_tick"):
        success = not executed
    return {
        "id": scenario.get("id"),
        "success": success,
        "executed": executed,
        "expected": expected,
        "held": len(status.get("held") or []),
        "elapsed_ms": elapsed_ms,
        "timings": status.get("timings"),
        "goal": status.get("goal"),
    }


def run_all() -> dict[str, Any]:
    results = [run_scenario(item) for item in SCENARIOS]
    passed = sum(1 for item in results if item["success"])
    latencies = [float(item["elapsed_ms"]) for item in results]
    return {
        "scenarios": results,
        "success_rate": round(passed / max(1, len(results)), 3),
        "count": len(results),
        "latency_ms": {
            "min": min(latencies) if latencies else 0,
            "max": max(latencies) if latencies else 0,
            "avg": round(sum(latencies) / max(1, len(latencies)), 2),
        },
    }


if __name__ == "__main__":
    import json
    print(json.dumps(run_all(), indent=2))
