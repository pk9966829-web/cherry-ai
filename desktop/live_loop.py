"""Overlapping observe-act loop for CHERRY AI live desktop assistance.

Capture continues while the planner thinks and while a gated action runs.
Every action still passes live_safety (allow-list, plan_guard, risk,
observation barriers, approvals) before an ActionSink sees it. The default
sink is a dry-run recorder; OS input requires an explicit drive sink.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Protocol

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(_ROOT / "backend"))

from desktop.live_capture import Frame, LiveCaptureError, LiveCapturePipeline, default_frame_source
from desktop.live_frames import crop_changed_region
from desktop.live_goal import GoalTracker
from desktop.live_grounding import ground_click
from desktop.live_narration import LiveNarrator
from desktop.live_memory import planner_memory_lines
from desktop.live_recovery import assess_recovery
from desktop.live_suggest import suggest_from_watching
from desktop.live_safety import build_live_receipt, gate_live_steps
from desktop.live_timing import LoopTimings
from desktop.live_voice import StreamingTranscript
from desktop.plan_guard import INPUT_CAPABILITIES, OBSERVATION_CAPABILITIES
from desktop.target_marker import target_marker

LOGGER = logging.getLogger("cherry_ai.live_loop")


class Planner(Protocol):
    def plan(self, **kwargs: Any) -> dict[str, Any]:
        ...


class ActionSink(Protocol):
    def execute(self, step: dict[str, Any]) -> dict[str, Any]:
        ...


class RecordingActionSink:
    """Preview sink: records gated steps and never touches the OS."""

    def __init__(self) -> None:
        self.executed: list[dict[str, Any]] = []
        self.delay_seconds = 0.0

    def execute(self, step: dict[str, Any]) -> dict[str, Any]:
        if self.delay_seconds:
            time.sleep(self.delay_seconds)
        self.executed.append(dict(step))
        capability = str(step.get("capability") or "")
        observed = capability in OBSERVATION_CAPABILITIES
        return {
            "success": True,
            "verified": observed,
            "dry_run": True,
            "posted": False,
            "capability": capability,
        }


class ExecutorActionSink:
    """Drive sink that reuses DesktopExecutor.execute_step and its native consent."""

    def __init__(self, executor: Any) -> None:
        self.executor = executor

    def execute(self, step: dict[str, Any]) -> dict[str, Any]:
        outcome = self.executor.execute_step(step)
        if isinstance(outcome, dict):
            outcome = dict(outcome)
            outcome["dry_run"] = False
            outcome["posted"] = True
            return outcome
        return {"success": False, "verified": False, "dry_run": False, "error": "invalid_executor_outcome"}


class ScriptedPlanner:
    def __init__(self, turns: list[dict[str, Any]] | None = None) -> None:
        self.turns = list(turns or [])
        self.calls: list[dict[str, Any]] = []

    def plan(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        if self.turns:
            turn = dict(self.turns.pop(0))
        else:
            turn = {"ok": True, "speak": "", "watching": [], "steps": []}
        turn.setdefault("ok", True)
        turn.setdefault("degraded", False)
        turn.setdefault("watching", [])
        turn.setdefault("steps", [])
        turn.setdefault("speak", "")
        return turn


class LiveObserveActLoop:
    def __init__(
        self,
        *,
        capture: LiveCapturePipeline | None = None,
        planner: Planner | None = None,
        sink: ActionSink | None = None,
        transcript: StreamingTranscript | None = None,
        signing_private_key_pem: str | None = None,
        planner_interval: float | None = None,
    ) -> None:
        self.capture = capture or LiveCapturePipeline(default_frame_source(), target_fps=8.0)
        self.planner = planner
        self.sink = sink or RecordingActionSink()
        self.transcript = transcript or StreamingTranscript()
        self.signing_private_key_pem = signing_private_key_pem
        default_interval = 0.35
        if planner is not None:
            default_interval = float(getattr(planner, "plan_interval_seconds", default_interval) or default_interval)
        self.planner_interval = float(planner_interval if planner_interval is not None else default_interval)
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._ready_event = threading.Event()
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()
        self._approved: set[str] = set()
        self._held: list[dict[str, Any]] = []
        self._ready: list[dict[str, Any]] = []
        self._receipts: list[dict[str, Any]] = []
        self._history: list[str] = []
        self._watching: list[dict[str, Any]] = []
        self._speak = ""
        self._input_since_observe = 0
        self._needs_fresh_observation = False
        self._last_planned_digest = ""
        self._last_planned_transcript = ""
        self._last_plan_monotonic = 0.0
        self._acting = False
        self._planner_busy = False
        self._kill = threading.Event()
        self._highlight: dict[str, Any] | None = None
        self._pre_action_digest = ""
        self._action_started_at = 0.0
        self.mode = "preview"
        self.drive_binding: dict[str, Any] = {"bound": False, "kind": "preview"}
        self._last_audio_wav: bytes | None = None
        self._plan_fingerprints: set[tuple[str, str, str]] = set()
        self.started = False
        self.last_gate: dict[str, Any] | None = None
        self.last_plan: dict[str, Any] | None = None
        self.degraded_reason: str | None = None
        self.timings = LoopTimings()
        self.goal = GoalTracker()
        self.narrator = LiveNarrator()
        self.accessibility_tree = None
        self._previous_jpeg: bytes | None = None
        self._timeline: list[dict[str, Any]] = []
        self.recovery: dict[str, Any] = {"action": "continue", "reason": ""}
        self._awaiting_user = False
        self._expected_window = ""
        self.suggestion: dict[str, Any] = {"suggest_only": True, "text": "", "steps": []}

    def interrupted(self) -> bool:
        return self._kill.is_set() or self._paused.is_set() or self._stop.is_set()

    def bind_drive(self, executor: Any | None = None) -> dict[str, Any]:
        from desktop.live_drive import bind_drive_sink

        sink, binding = bind_drive_sink(
            approved_step_ids=lambda: set(self._approved),
            interrupt=self.interrupted,
            input_since_observe=lambda: self._input_since_observe,
            executor=executor,
        )
        self.drive_binding = binding
        if sink is None:
            self.mode = "preview"
            return binding
        self.sink = sink
        self.mode = "drive"
        if getattr(executor or getattr(sink, "executor", None), "signing_private_key_pem", None):
            self.signing_private_key_pem = sink.executor.signing_private_key_pem
        return binding

    def start(self, *, consent: bool) -> dict[str, Any]:
        if consent is not True:
            raise LiveCaptureError("Starting the live loop requires explicit session consent.")
        if self.started:
            return self.status()
        self.capture.grant_consent()
        self.capture.start()
        self._stop.clear()
        self._paused.clear()
        self._kill.clear()
        interrupt = getattr(getattr(self.sink, "executor", None), "interrupt", None)
        if hasattr(interrupt, "clear"):
            interrupt.clear()
        self.started = True
        self._threads = [
            threading.Thread(target=self._planner_worker, name="cherry-live-planner", daemon=True),
            threading.Thread(target=self._action_worker, name="cherry-live-action", daemon=True),
        ]
        for thread in self._threads:
            thread.start()
        return self.status()

    def pause(self) -> dict[str, Any]:
        self._kill.set()
        self._paused.set()
        self.capture.pause()
        interrupt = getattr(self.sink, "interrupt_execution", None)
        if callable(interrupt):
            interrupt()
        with self._lock:
            self._ready.clear()
            self._highlight = None
        return self.status()

    def resume(self) -> dict[str, Any]:
        if not self.started:
            raise LiveCaptureError("The live loop is not running.")
        self.capture.resume()
        self._paused.clear()
        self._kill.clear()
        interrupt = getattr(getattr(self.sink, "executor", None), "interrupt", None)
        if hasattr(interrupt, "clear"):
            interrupt.clear()
        stop_event = getattr(getattr(self.sink, "executor", None), "stop_event", None)
        if hasattr(stop_event, "clear"):
            stop_event.clear()
        return self.status()

    def stop(self) -> dict[str, Any]:
        self._kill.set()
        self._stop.set()
        self._paused.clear()
        interrupt = getattr(self.sink, "interrupt_execution", None)
        if callable(interrupt):
            interrupt()
        self.capture.stop()
        self.capture.revoke_consent()
        self.capture.stats.started_at = 0.0
        for thread in self._threads:
            thread.join(timeout=2.0)
        self._threads = []
        self.started = False
        self.goal.status = "idle"
        self.narrator.barge_in()
        with self._lock:
            self._ready.clear()
            self._held.clear()
            self._acting = False
            self._highlight = None
        return self.status()

    def timeline(self) -> list[dict[str, Any]]:
        return list(self._timeline)

    def export_timeline(self) -> dict[str, Any]:
        return {
            "events": list(self._timeline),
            "receipts": list(self._receipts),
            "execution_authorized": False,
            "screenshot_retained": False,
        }

    def _note(self, kind: str, detail: dict[str, Any]) -> None:
        self._timeline.append({"kind": kind, "at": time.time(), **detail})
        self._timeline = self._timeline[-80:]

    def approve(self, step_id: str) -> dict[str, Any]:
        cleaned = str(step_id or "").strip()
        if not cleaned:
            raise ValueError("A held step_id is required.")
        with self._lock:
            self._approved.add(cleaned)
            held = [step for step in self._held if step.get("step_id") == cleaned]
            self._held = [step for step in self._held if step.get("step_id") != cleaned]
            for step in held:
                self._ready.append(step)
            if held:
                self._ready_event.set()
        return self.status()

    def update_transcript(self, text: str, *, final: bool = False) -> dict[str, Any]:
        snapshot = self.transcript.update(text, final=final)
        if snapshot.get("planner_text"):
            self._awaiting_user = False
            self.narrator.barge_in()
            if final or not self.goal.goal:
                self.goal.start(str(snapshot.get("planner_text") or ""))
                self.narrator.clear_interrupt()
        return snapshot

    def status(self) -> dict[str, Any]:
        latest = self.capture.latest()
        snap = self.transcript.snapshot()
        with self._lock:
            held = [dict(step) for step in self._held]
            ready = [dict(step) for step in self._ready]
            receipts = list(self._receipts[-8:])
            watching = list(self._watching)
            speak = self._speak
            acting = self._acting
            planner_busy = self._planner_busy
        overlay = []
        for item in watching:
            if isinstance(item, dict):
                overlay.append(item)
        pending_marker = target_marker(held[0] if held else (ready[0] if ready else None))
        return {
            "running": self.started and not self._stop.is_set(),
            "paused": self._paused.is_set(),
            "mode": self.mode,
            "consent": self.capture.consented,
            "capture": {
                "fps_target": self.capture.target_fps,
                "fps_emitted": self.capture.stats.fps() if self.capture.stats.started_at else 0.0,
                "captured": self.capture.stats.captured,
                "emitted": self.capture.stats.emitted,
                "duplicates": self.capture.stats.duplicates,
                "blocked": self.capture.stats.blocked,
                "last_encode_ms": self.capture.stats.last_encode_ms,
                "last_error": self.capture.last_error,
                "latest": latest.as_public_dict() if latest else None,
            },
            "transcript": snap,
            "speak": speak,
            "watching": overlay,
            "pending_target": pending_marker,
            "highlight": dict(self._highlight) if isinstance(self._highlight, dict) else None,
            "drive": dict(self.drive_binding),
            "kill_switch": self._kill.is_set(),
            "held": held,
            "ready": ready,
            "receipts": receipts,
            "acting": acting,
            "planner_busy": planner_busy,
            "observing_while_acting": bool(self.started and not self._paused.is_set()),
            "input_since_observe": self._input_since_observe,
            "needs_fresh_observation": self._needs_fresh_observation,
            "degraded_reason": self.degraded_reason,
            "timings": self.timings.snapshot(),
            "goal": self.goal.snapshot(),
            "narration": {"speaking": self.narrator.speaking, "last": self.narrator.spoken[-1] if self.narrator.spoken else ""},
            "recovery": dict(self.recovery),
            "awaiting_user": self._awaiting_user,
            "suggestion": dict(getattr(self, "suggestion", {}) or {}),
            "timeline": list(self._timeline[-20:]),
            "last_gate_ok": None if self.last_gate is None else bool(self.last_gate.get("ok")),
            "execution_authorized": False,
            "screenshot_retained": False,
        }

    def tick_once(self) -> dict[str, Any]:
        """Synchronous helper for tests: capture, plan, gate, maybe act."""
        if not self.capture.consented:
            raise LiveCaptureError("Live capture requires explicit session consent.")
        frame = self.capture.capture_once()
        self._plan_from_frame(frame or self.capture.latest())
        for _ in range(6):
            if self.interrupted() or not self._ready:
                break
            self._drain_ready_once()
        return self.status()

    def _planner_worker(self) -> None:
        while not self._stop.is_set():
            if self._paused.is_set():
                self._stop.wait(0.1)
                continue
            frame = self.capture.latest()
            transcript = self.transcript.planner_text()
            digest = frame.digest if frame else ""
            due = (time.monotonic() - getattr(self, "_last_plan_monotonic", 0.0)) >= self.planner_interval
            if (
                frame is not None
                and due
                and (digest != self._last_planned_digest or transcript != self._last_planned_transcript)
            ):
                self._plan_from_frame(frame)
                self._last_plan_monotonic = time.monotonic()
            wait_for = max(0.1, min(0.5, self.planner_interval))
            if self.degraded_reason:
                wait_for = max(wait_for, 1.0)
            frame_event = getattr(self.capture, "frame_event", None)
            if frame_event is not None:
                frame_event.wait(timeout=wait_for)
                frame_event.clear()
            else:
                self._stop.wait(wait_for)

    def _action_worker(self) -> None:
        while not self._stop.is_set():
            if self._paused.is_set():
                self._stop.wait(0.1)
                continue
            self._drain_ready_once()
            with self._lock:
                has_more = bool(self._ready)
            if has_more:
                continue
            self._ready_event.wait(timeout=0.25)
            self._ready_event.clear()

    def _plan_from_frame(self, frame: Frame | None) -> None:
        if frame is None:
            return
        if self._needs_fresh_observation:
            # A fresh frame is an observation even when its pixels are unchanged.
            # Comparing only digests can deadlock the loop after an action whose
            # result is visually subtle (or when the next frame is identical).
            action_started_at = float(getattr(self, "_action_started_at", 0.0) or 0.0)
            if not frame.captured_at or frame.captured_at + 0.001 < action_started_at:
                return
            self._needs_fresh_observation = False
            self._input_since_observe = 0
        planner = self.planner
        transcript = self.transcript.planner_text()
        cropped, crop = crop_changed_region(self._previous_jpeg, frame.jpeg_bytes)
        self._previous_jpeg = frame.jpeg_bytes
        history = list(self._history[-6:]) + self.goal.model_history() + planner_memory_lines()
        self._plan_fingerprints = set()
        audio_enabled = os.getenv("VOSI_NVIDIA_AUDIO", "").strip().lower() in {"1", "true", "yes", "on"}
        plan_started = time.perf_counter()
        with self._lock:
            self._planner_busy = True
        try:
            if planner is None:
                plan = {
                    "ok": False,
                    "degraded": True,
                    "speak": "No planner is configured.",
                    "watching": [],
                    "steps": [],
                }
            else:
                plan = planner.plan(
                    jpeg_bytes=cropped,
                    transcript=transcript,
                    history=history,
                    on_partial=self._accept_partial_plan,
                    cancel=self.interrupted,
                    audio_wav_bytes=self._last_audio_wav if audio_enabled else None,
                )
        finally:
            with self._lock:
                self._planner_busy = False
            self.timings.mark("model", plan_started)
        if crop:
            plan["crop"] = crop
        self.last_plan = plan
        self._note("plan", {"speak": str(plan.get("speak") or "")[:180], "steps": len(plan.get("steps") or [])})
        self._last_planned_digest = frame.digest
        self._last_planned_transcript = transcript
        if plan.get("degraded"):
            self.degraded_reason = str(plan.get("reason") or plan.get("speak") or "planner_degraded")
        else:
            self.degraded_reason = None
        watching = plan.get("watching") if isinstance(plan.get("watching"), list) else []
        speak = str(plan.get("speak") or "")[:400]
        # Mid-utterance: keep watching; only gate steps when the transcript is usable.
        steps = plan.get("steps") if isinstance(plan.get("steps"), list) else []
        if transcript and not self.transcript.ready_for_partial_plan() and not self.transcript.snapshot()["final"]:
            steps = []
        suggestion = suggest_from_watching(watching, transcript=transcript)
        self.suggestion = suggestion
        if suggestion.get("suggest_only"):
            steps = []
            if suggestion.get("text") and not speak:
                speak = str(suggestion["text"])
        steps = self._unseen_steps(steps)
        safety_started = time.perf_counter()
        gate = gate_live_steps(
            steps,
            approved_step_ids=self._approved,
            input_since_observe=self._input_since_observe,
        )
        self.timings.mark("safety", safety_started)
        self.last_gate = gate
        with self._lock:
            incoming = [item for item in watching if isinstance(item, dict)][:8]
            if incoming:
                self._watching = incoming
            self._speak = speak or self._speak
            if not gate.get("ok"):
                self._history.append("plan_guard_rejected")
                self._note("gate_rejected", {"issues": gate.get("issues") or []})
                return
            if self._awaiting_user:
                self._note("ask_user", {"reason": self.recovery.get("reason")})
                return
            held_ids = {step.get("step_id") for step in self._held}
            ready_ids = {step.get("step_id") for step in self._ready}
            for step in gate.get("held") or []:
                if step.get("step_id") not in held_ids:
                    self._held.append(step)
                    self._note("approval_required", {"step_id": step.get("step_id"), "capability": step.get("capability")})
            for step in gate.get("ready") or []:
                if self._needs_fresh_observation and str(step.get("capability") or "") in INPUT_CAPABILITIES:
                    continue
                if step.get("step_id") not in ready_ids:
                    self._ready.append(step)
                    self._ready_event.set()
        if speak:
            self._history.append(speak[:180])
            if len(self._history) > 40:
                self._history = self._history[-40:]

    def _drain_ready_once(self) -> None:
        with self._lock:
            if self._acting or not self._ready:
                return
            step = self._ready.pop(0)
            self._acting = True
        try:
            capability = str(step.get("capability") or "")
            if capability in OBSERVATION_CAPABILITIES or capability == "screen.observe":
                frame = self.capture.latest() or self.capture.capture_once()
                outcome = {
                    "success": frame is not None,
                    "verified": frame is not None,
                    "dry_run": True,
                    "observation": True,
                }
                self._input_since_observe = 0
                self._needs_fresh_observation = False
            else:
                if self.interrupted():
                    outcome = {
                        "success": False,
                        "verified": False,
                        "interrupted": True,
                        "error": "Kill switch interrupted the plan before execution.",
                    }
                else:
                    grounded = ground_click(step, tree=self.accessibility_tree)
                    regate = gate_live_steps(
                        [grounded],
                        approved_step_ids=self._approved,
                        input_since_observe=self._input_since_observe,
                    )
                    if not regate.get("ok") or grounded.get("step_id") not in {
                        item.get("step_id") for item in regate.get("ready") or []
                    }:
                        outcome = {
                            "success": False,
                            "verified": False,
                            "error": "Grounded step failed the safety re-check.",
                        }
                    else:
                        step = grounded
                        self._highlight = self._highlight_for(step)
                        before = self.capture.latest()
                        self._pre_action_digest = before.digest if before else ""
                        self._action_started_at = time.time()
                        execute_started = time.perf_counter()
                        outcome = self.sink.execute(step)
                        self.timings.mark("execution", execute_started)
                        after = self.capture.latest()
                        self.recovery = assess_recovery(
                            before_digest=self._pre_action_digest,
                            after_digest=after.digest if after else "",
                            capability=capability,
                            expected_window=self._expected_window,
                            foreground_title=str((outcome or {}).get("title") or ""),
                            visible_text=" ".join(
                                str(item.get("label") or "")
                                for item in ((self.last_plan or {}).get("watching") or [])
                                if isinstance(item, dict)
                            ),
                            success=bool(isinstance(outcome, dict) and outcome.get("success")),
                        )
                        if capability == "device.app.launch":
                            self._expected_window = str((step.get("arguments") or {}).get("app") or "")
                        if self.recovery.get("ask_user"):
                            self._awaiting_user = True
                        elif self.recovery.get("action") == "replan":
                            self.goal.status = "replanning"
                        self._note("recovery", dict(self.recovery))
                        if plan_speak := str((self.last_plan or {}).get("speak") or ""):
                            self.narrator.say(plan_speak)
                    if capability in INPUT_CAPABILITIES:
                        self._input_since_observe += 1
                        self._needs_fresh_observation = True
                        verified = self._confirm_fresh_observation()
                        self.goal.note_action(step, outcome if isinstance(outcome, dict) else {}, verified=verified)
                    self._highlight = None
                    self.timings.commit_sample()
            receipt = build_live_receipt(
                step,
                outcome if isinstance(outcome, dict) else {"success": False},
                signing_private_key_pem=self.signing_private_key_pem,
            )
            with self._lock:
                self._receipts.append(receipt)
                if len(self._receipts) > 200:
                    self._receipts = self._receipts[-200:]
            self._note("receipt", {"step_id": receipt.get("step_id"), "capability": receipt.get("capability"), "success": receipt.get("success"), "signed": receipt.get("signed")})
        finally:
            with self._lock:
                self._acting = False

    def _accept_partial_plan(self, partial: dict[str, Any]) -> None:
        if self.interrupted() or not isinstance(partial, dict):
            return
        steps = partial.get("steps") if isinstance(partial.get("steps"), list) else []
        transcript = self.transcript.planner_text()
        if not transcript:
            return
        if not self.transcript.ready_for_partial_plan() and not self.transcript.snapshot()["final"]:
            return
        steps = self._unseen_steps(steps)
        if not steps:
            return
        gate = gate_live_steps(
            steps,
            approved_step_ids=self._approved,
            input_since_observe=self._input_since_observe,
        )
        if not gate.get("ok"):
            return
        with self._lock:
            ready_ids = {step.get("step_id") for step in self._ready}
            held_ids = {step.get("step_id") for step in self._held}
            for step in gate.get("held") or []:
                if step.get("step_id") not in held_ids:
                    self._held.append(step)
            for step in gate.get("ready") or []:
                if self._needs_fresh_observation and str(step.get("capability") or "") in INPUT_CAPABILITIES:
                    continue
                if step.get("step_id") not in ready_ids:
                    self._ready.append(step)
                    self._ready_event.set()

    def remember_audio(self, wav_bytes: bytes) -> None:
        self._last_audio_wav = wav_bytes[: 512_000] if wav_bytes else None

    def _unseen_steps(self, steps: list[Any]) -> list[dict[str, Any]]:
        fresh: list[dict[str, Any]] = []
        for step in steps:
            if not isinstance(step, dict):
                continue
            fingerprint = (
                str(step.get("capability") or ""),
                json.dumps(step.get("arguments") or {}, sort_keys=True, default=str),
                str(step.get("title") or ""),
            )
            if fingerprint in self._plan_fingerprints:
                continue
            self._plan_fingerprints.add(fingerprint)
            fresh.append(step)
        return fresh

    def _highlight_for(self, step: dict[str, Any]) -> dict[str, Any]:
        marker = target_marker(step)
        latest = self.capture.latest()
        highlight = {
            "label": marker.get("label"),
            "capability": marker.get("capability"),
            "point": marker.get("point"),
            "phase": "before_action",
            "step_id": step.get("step_id"),
        }
        point = marker.get("point") if isinstance(marker.get("point"), dict) else None
        if point and latest is not None:
            from desktop.live_monitors import map_screen_point

            mapped = map_screen_point(
                int(point["x"]),
                int(point["y"]),
                source_width=latest.source_width,
                source_height=latest.source_height,
            )
            highlight["mapped"] = mapped
            highlight["region"] = {
                "x": mapped["overlay_x"] - 24,
                "y": mapped["overlay_y"] - 24,
                "w": 48,
                "h": 48,
            }
        return highlight

    def _confirm_fresh_observation(self) -> bool:
        deadline = time.monotonic() + 1.2
        action_started = getattr(self, "_action_started_at", 0.0)
        pre_digest = getattr(self, "_pre_action_digest", "")
        frame_event = getattr(self.capture, "frame_event", None)
        while time.monotonic() < deadline and not self.interrupted():
            frame = self.capture.latest()
            if frame is None:
                try:
                    frame = self.capture.capture_once()
                except Exception:
                    frame = None
            newer = frame is not None and frame.captured_at + 0.001 >= action_started
            changed = frame is not None and bool(frame.digest) and (not pre_digest or frame.digest != pre_digest)
            if newer or changed:
                self._needs_fresh_observation = False
                self._input_since_observe = 0
                return True
            remaining = max(0.01, min(0.08, deadline - time.monotonic()))
            if frame_event is not None:
                frame_event.wait(timeout=remaining)
                frame_event.clear()
            else:
                time.sleep(remaining)
        return False


_LOOP: LiveObserveActLoop | None = None
_LOOP_LOCK = threading.Lock()


def get_live_loop() -> LiveObserveActLoop:
    global _LOOP
    with _LOOP_LOCK:
        if _LOOP is None:
            _LOOP = LiveObserveActLoop()
        return _LOOP


def reset_live_loop(loop: LiveObserveActLoop | None = None) -> LiveObserveActLoop:
    global _LOOP
    with _LOOP_LOCK:
        if _LOOP is not None and _LOOP.started:
            _LOOP.stop()
        _LOOP = loop or LiveObserveActLoop()
        return _LOOP


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=os.getenv("CHERRY_EXECUTOR_LOG_LEVEL", "INFO").upper())
    parser = argparse.ArgumentParser(description="CHERRY AI live observe-act loop")
    parser.add_argument("--consent", action="store_true", help="Grant session consent and start.")
    parser.add_argument("--seconds", type=float, default=3.0)
    args = parser.parse_args(argv)
    if not args.consent:
        parser.error("Pass --consent to start live capture.")
    from backend.nemotron_client import FallbackPlanner, NemotronClient

    loop = LiveObserveActLoop(planner=FallbackPlanner(NemotronClient()))
    loop.start(consent=True)
    try:
        time.sleep(max(0.2, args.seconds))
        LOGGER.info("Live loop status: %s", loop.status())
    finally:
        loop.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
