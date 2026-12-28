"""CHERRY AI workload limits for a four-core, 16 GB Windows laptop.

This module only measures and limits CHERRY AI work. It does not change
other programs on the computer, and it does not load a speech model.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Callable

PROFILES = ("balanced", "performance", "battery_saver", "resource_protection")

_PROFILE_POLICY = {
    "balanced": {"screen_interval_ms": 2500, "jpeg_quality": 0.72, "max_edge": 1280, "worker_cap": None},
    "performance": {"screen_interval_ms": 1500, "jpeg_quality": 0.8, "max_edge": 1600, "worker_cap": None},
    "battery_saver": {"screen_interval_ms": 5000, "jpeg_quality": 0.6, "max_edge": 960, "worker_cap": 2},
    "resource_protection": {"screen_interval_ms": 8000, "jpeg_quality": 0.55, "max_edge": 800, "worker_cap": 1},
}


def _default_profile_path() -> Path:
    configured = os.getenv("CHERRY_RESOURCE_PROFILE_PATH", "").strip()
    if configured:
        return Path(configured)
    return Path(__file__).resolve().parent / "data" / "performance_profile.json"


def read_memory() -> dict[str, int | None]:
    """Return memory in megabytes. Missing fields stay None instead of a guess."""
    total = available = None
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        values: dict[str, int] = {}
        for line in meminfo.read_text(encoding="utf-8", errors="replace").splitlines():
            key, _, rest = line.partition(":")
            number = rest.strip().split(" ", 1)[0]
            if number.isdigit():
                values[key] = int(number) // 1024
        total = values.get("MemTotal")
        available = values.get("MemAvailable")
    process = None
    status = Path("/proc/self/status")
    if status.is_file():
        for line in status.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("VmRSS:"):
                number = line.split()[1]
                if number.isdigit():
                    process = int(number) // 1024
                break
    return {"total_mb": total, "available_mb": available, "process_mb": process}


def apply_library_thread_limits() -> int:
    """Limit math libraries used by CHERRY AI. Existing environment values win."""
    cores = os.cpu_count() or 4
    limit = max(1, min(4, cores // 2 or 1))
    for name in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        os.environ.setdefault(name, str(limit))
    return limit


class ResourceManager:
    def __init__(self, memory_reader: Callable[[], dict[str, int | None]] | None = None, profile_path: Path | None = None):
        self._lock = threading.Lock()
        self._memory_reader = memory_reader or read_memory
        self._profile_path = profile_path or _default_profile_path()
        self.profile = "balanced"
        self.active_workers = 0
        self.queue_depth = 0
        self.queue_limit = 8
        self._load_profile()

    def _load_profile(self) -> None:
        try:
            stored = json.loads(self._profile_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        profile = str(stored.get("profile") or "")
        if profile in PROFILES:
            self.profile = profile

    def set_profile(self, profile: str) -> str:
        if profile not in PROFILES:
            raise ValueError("Choose Balanced, Performance, Battery Saver, or Resource Protection.")
        with self._lock:
            self.profile = profile
            self._profile_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self._profile_path.with_suffix(".tmp")
            temporary.write_text(json.dumps({"profile": profile}), encoding="utf-8")
            temporary.replace(self._profile_path)
        return profile

    def pressure(self, memory: dict[str, int | None] | None = None) -> str:
        sample = memory if memory is not None else self._memory_reader()
        available = sample.get("available_mb")
        if isinstance(available, int) and available < 1024:
            return "high"
        if self.profile == "resource_protection":
            return "protected"
        return "normal"

    def effective_workers(self, requested: int) -> int:
        requested = max(1, int(requested))
        policy = _PROFILE_POLICY[self.profile]
        cap = policy["worker_cap"]
        if self.pressure() == "high":
            cap = 1 if cap is None else min(int(cap), 1)
        if cap is None:
            return requested
        return max(1, min(requested, int(cap)))

    def screen_policy(self) -> dict[str, int | float]:
        policy = dict(_PROFILE_POLICY[self.profile])
        if self.pressure() == "high":
            policy["screen_interval_ms"] = max(int(policy["screen_interval_ms"]), 8000)
            policy["max_edge"] = min(int(policy["max_edge"]), 800)
            policy["jpeg_quality"] = min(float(policy["jpeg_quality"]), 0.55)
        return {
            "interval_ms": int(policy["screen_interval_ms"]),
            "max_edge": int(policy["max_edge"]),
            "jpeg_quality": float(policy["jpeg_quality"]),
        }

    def try_enqueue(self) -> bool:
        with self._lock:
            if self.queue_depth >= self.queue_limit:
                return False
            self.queue_depth += 1
            return True

    def finish_queued(self) -> None:
        with self._lock:
            self.queue_depth = max(0, self.queue_depth - 1)

    def worker_started(self) -> None:
        with self._lock:
            self.active_workers += 1

    def worker_finished(self) -> None:
        with self._lock:
            self.active_workers = max(0, self.active_workers - 1)

    def snapshot(self, tts_loaded: bool = False, tts_device: str = "unloaded") -> dict[str, Any]:
        memory = self._memory_reader()
        screen = self.screen_policy()
        with self._lock:
            active = self.active_workers
            queued = self.queue_depth
            profile = self.profile
        return {
            "profile": profile,
            "pressure": self.pressure(memory),
            "cpu_count": os.cpu_count() or 0,
            "logical_processors": os.cpu_count() or 0,
            "memory": memory,
            "active_workers": active,
            "queue_depth": queued,
            "queue_limit": self.queue_limit,
            "worker_limit": self.effective_workers(16),
            "screen": screen,
            "tts": {"loaded": bool(tts_loaded), "device": tts_device, "loads_on_startup": False, "requires_approval": True},
            "dedicated_gpu_required": False,
        }


resources = ResourceManager()
