"""CHERRY AI workload limits for a four-core, 16 GB Windows laptop.

This module only measures and limits CHERRY AI work. It does not change
other programs on the computer, and it does not load a speech model.
"""
from __future__ import annotations

import ctypes
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

PROFILES = ("balanced", "performance", "battery_saver", "resource_protection")

# Hysteresis thresholds in MB (enter, recover) to avoid profile thrashing.
_CRITICAL_ENTER_MB = 384
_CRITICAL_EXIT_MB = 512
_HIGH_ENTER_MB = 1024
_HIGH_EXIT_MB = 1344
_MODERATE_ENTER_MB = 2048
_MODERATE_EXIT_MB = 2560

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


def _read_windows_memory() -> dict[str, int | None]:
    """Read system and current-process memory on Windows using ctypes (no psutil required)."""
    total = available = process_mb = None
    try:
        from ctypes import wintypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", wintypes.DWORD),
                ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            total = int(stat.ullTotalPhys // (1024 * 1024))
            available = int(stat.ullAvailPhys // (1024 * 1024))
    except Exception:
        pass

    try:
        from ctypes import wintypes

        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        handle = k32.GetCurrentProcess()
        fn = getattr(k32, "K32GetProcessMemoryInfo", None)
        if fn is None:
            fn = ctypes.windll.psapi.GetProcessMemoryInfo
        fn.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        fn.restype = wintypes.BOOL
        if fn(handle, ctypes.byref(counters), counters.cb):
            process_mb = int(counters.WorkingSetSize // (1024 * 1024))
    except Exception:
        pass

    return {"total_mb": total, "available_mb": available, "process_mb": process_mb}


def _read_proc_memory() -> dict[str, int | None]:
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


def read_memory() -> dict[str, int | None]:
    """Return memory in megabytes. Missing fields stay None instead of a guess."""
    if os.name == "nt":
        mem = _read_windows_memory()
        if mem["total_mb"] is not None or mem["process_mb"] is not None:
            return mem
    else:
        mem = _read_proc_memory()
        if mem["total_mb"] is not None or mem["process_mb"] is not None:
            return mem
    try:
        import psutil

        vm = psutil.virtual_memory()
        rss = psutil.Process(os.getpid()).memory_info().rss
        return {
            "total_mb": int(vm.total // (1024 * 1024)),
            "available_mb": int(vm.available // (1024 * 1024)),
            "process_mb": int(rss // (1024 * 1024)),
        }
    except Exception:
        return {"total_mb": None, "available_mb": None, "process_mb": None}


def _windows_process_cpu_time() -> float | None:
    """Return cumulative user+kernel CPU seconds for current process via ctypes."""
    try:
        from ctypes import wintypes

        creation = wintypes.FILETIME()
        exit_t = wintypes.FILETIME()
        kernel = wintypes.FILETIME()
        user = wintypes.FILETIME()
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.GetProcessTimes.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
        ]
        k32.GetProcessTimes.restype = wintypes.BOOL
        handle = k32.GetCurrentProcess()
        if not k32.GetProcessTimes(
            handle,
            ctypes.byref(creation),
            ctypes.byref(exit_t),
            ctypes.byref(kernel),
            ctypes.byref(user),
        ):
            return None
        k_100ns = (kernel.dwHighDateTime << 32) | kernel.dwLowDateTime
        u_100ns = (user.dwHighDateTime << 32) | user.dwLowDateTime
        return (k_100ns + u_100ns) / 10_000_000.0
    except Exception:
        return None


def _process_cpu_time() -> float | None:
    if os.name == "nt":
        return _windows_process_cpu_time()
    try:
        times = os.times()
        return float(times.user + times.system)
    except Exception:
        return None


class _ProcessCpuSampler:
    """Lightweight delta-based process CPU percentage tracker."""

    def __init__(self) -> None:
        self._last_cpu = _process_cpu_time()
        self._last_wall = time.monotonic()
        self._last_pct: float | None = 0.0
        self._lock = threading.Lock()

    def sample(self) -> float | None:
        now = time.monotonic()
        cpu = _process_cpu_time()
        if cpu is None:
            return None
        with self._lock:
            if self._last_cpu is None:
                self._last_cpu = cpu
                self._last_wall = now
                return self._last_pct
            elapsed = now - self._last_wall
            if elapsed < 0.25:
                return self._last_pct
            delta_cpu = max(0.0, cpu - self._last_cpu)
            cores = max(1, os.cpu_count() or 1)
            pct = round(min(100.0, (delta_cpu / elapsed) * 100.0 / cores), 2)
            self._last_cpu = cpu
            self._last_wall = now
            self._last_pct = pct
            return pct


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
        self._cpu_sampler = _ProcessCpuSampler()
        self.profile = "balanced"
        self.active_workers = 0
        self.queue_depth = 0
        self.queue_limit = 8
        self._last_pressure = "normal"
        self._cached_memory: dict[str, int | None] | None = None
        self._cached_cpu_pct: float | None = None
        self._last_sample_at = 0.0
        self._sampler_stop = threading.Event()
        self._sampler_thread: threading.Thread | None = None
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

    def start_sampler(self, interval_seconds: float = 2.0) -> None:
        interval = max(0.5, float(interval_seconds))
        with self._lock:
            if self._sampler_thread is not None and self._sampler_thread.is_alive():
                return
            self._sampler_stop.clear()
            self._sampler_thread = threading.Thread(
                target=self._sampler_loop,
                args=(interval,),
                name="cherry-resource-sampler",
                daemon=True,
            )
            self._sampler_thread.start()

    def stop_sampler(self) -> None:
        self._sampler_stop.set()
        thread = self._sampler_thread
        if thread is not None:
            thread.join(timeout=2.0)
        self._sampler_thread = None

    def _sampler_loop(self, interval: float) -> None:
        while not self._sampler_stop.is_set():
            self._refresh_sample()
            self._sampler_stop.wait(interval)

    def _refresh_sample(self) -> tuple[dict[str, int | None], float | None]:
        memory = self._memory_reader()
        cpu_pct = self._cpu_sampler.sample()
        with self._lock:
            self._cached_memory = memory
            self._cached_cpu_pct = cpu_pct
            self._last_sample_at = time.monotonic()
        return memory, cpu_pct

    def _memory_sample(self, *, max_age_seconds: float = 0.0) -> dict[str, int | None]:
        if max_age_seconds > 0:
            with self._lock:
                if self._cached_memory is not None and (time.monotonic() - self._last_sample_at) < max_age_seconds:
                    return dict(self._cached_memory)
        memory, _ = self._refresh_sample()
        return memory

    def pressure(self, memory: dict[str, int | None] | None = None) -> str:
        sample = memory if memory is not None else self._memory_reader()
        available = sample.get("available_mb")
        if isinstance(available, int):
            previous = self._last_pressure
            if available < _CRITICAL_ENTER_MB or (previous == "critical" and available < _CRITICAL_EXIT_MB):
                level = "critical"
            elif available < _HIGH_ENTER_MB or (previous in {"high", "critical"} and available < _HIGH_EXIT_MB):
                level = "high"
            elif available < _MODERATE_ENTER_MB or (previous in {"moderate", "high", "critical"} and available < _MODERATE_EXIT_MB):
                level = "moderate"
            else:
                level = "normal"
            self._last_pressure = level
            if level != "normal":
                return level
        if self.profile == "resource_protection":
            return "protected"
        return "normal"

    def effective_workers(self, requested: int) -> int:
        requested = max(1, int(requested))
        policy = _PROFILE_POLICY[self.profile]
        cap = policy["worker_cap"]
        level = self.pressure()
        if level in {"high", "critical"}:
            cap = 1 if cap is None else min(int(cap), 1)
        elif level == "moderate":
            cap = 2 if cap is None else min(int(cap), 2)
        if cap is None:
            return requested
        return max(1, min(requested, int(cap)))

    def screen_policy(self) -> dict[str, int | float]:
        policy = dict(_PROFILE_POLICY[self.profile])
        level = self.pressure()
        if level == "critical":
            policy["screen_interval_ms"] = max(int(policy["screen_interval_ms"]), 12000)
            policy["max_edge"] = min(int(policy["max_edge"]), 640)
            policy["jpeg_quality"] = min(float(policy["jpeg_quality"]), 0.45)
        elif level == "high":
            policy["screen_interval_ms"] = max(int(policy["screen_interval_ms"]), 8000)
            policy["max_edge"] = min(int(policy["max_edge"]), 800)
            policy["jpeg_quality"] = min(float(policy["jpeg_quality"]), 0.55)
        elif level == "moderate":
            policy["screen_interval_ms"] = max(int(policy["screen_interval_ms"]), 3500)
            policy["max_edge"] = min(int(policy["max_edge"]), 1024)
            policy["jpeg_quality"] = min(float(policy["jpeg_quality"]), 0.65)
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
        memory = self._memory_sample(max_age_seconds=1.5 if self._sampler_thread else 0.0)
        cpu_pct = self._cached_cpu_pct if self._cached_cpu_pct is not None else self._cpu_sampler.sample()
        screen = self.screen_policy()
        level = self.pressure(memory)
        with self._lock:
            active = self.active_workers
            queued = self.queue_depth
            profile = self.profile
            sampler_running = bool(self._sampler_thread and self._sampler_thread.is_alive())
        return {
            "profile": profile,
            "pressure": level,
            "cpu_count": os.cpu_count() or 0,
            "logical_processors": os.cpu_count() or 0,
            "process_cpu_pct": cpu_pct,
            "memory": memory,
            "active_workers": active,
            "queue_depth": queued,
            "queue_limit": self.queue_limit,
            "worker_limit": self.effective_workers(16),
            "screen": screen,
            "sampler_running": sampler_running,
            "tts": {"loaded": bool(tts_loaded), "device": tts_device, "loads_on_startup": False, "requires_approval": True},
            "dedicated_gpu_required": False,
        }


resources = ResourceManager()
