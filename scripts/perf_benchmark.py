"""Measure CHERRY AI backend startup, idle CPU, RSS, and live-loop CPU."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"


def _win_process_times(pid: int) -> float | None:
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        k32 = ctypes.windll.kernel32
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        k32.GetProcessTimes.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
        ]
        k32.GetProcessTimes.restype = wintypes.BOOL
        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        try:
            creation = wintypes.FILETIME()
            exit_t = wintypes.FILETIME()
            kernel = wintypes.FILETIME()
            user = wintypes.FILETIME()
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
        finally:
            k32.CloseHandle(handle)
    except Exception:
        return None


def _rss_kb(pid: int) -> int:
    try:
        import psutil

        return int(psutil.Process(pid).memory_info().rss / 1024)
    except ImportError:
        if os.name == "nt":
            import ctypes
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

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if handle:
                try:
                    counters = PROCESS_MEMORY_COUNTERS()
                    counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
                    fn = getattr(ctypes.windll.kernel32, "K32GetProcessMemoryInfo", None) or ctypes.windll.psapi.GetProcessMemoryInfo
                    if fn(handle, ctypes.byref(counters), counters.cb):
                        return int(counters.WorkingSetSize // 1024)
                finally:
                    ctypes.windll.kernel32.CloseHandle(handle)
            return 0
        status = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
        return int(status.split("VmRSS:")[1].split()[0])


def _cpu_pct(pid: int, seconds: float = 2.0) -> float:
    try:
        import psutil

        process = psutil.Process(pid)
        process.cpu_percent(interval=None)
        time.sleep(seconds)
        return round(float(process.cpu_percent(interval=None)), 2)
    except ImportError:
        if os.name == "nt":
            start = _win_process_times(pid)
            wall_start = time.monotonic()
            time.sleep(seconds)
            end = _win_process_times(pid)
            elapsed = max(0.001, time.monotonic() - wall_start)
            if start is not None and end is not None:
                return round((max(0.0, end - start) / elapsed) * 100.0, 2)
            return 0.0

        def ticks() -> int:
            parts = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").split()
            return int(parts[13]) + int(parts[14])

        clk = os.sysconf("SC_CLK_TCK")
        start = ticks()
        time.sleep(seconds)
        return round((ticks() - start) / clk / seconds * 100.0, 2)


def _wait(url: str, timeout: float = 20.0) -> float:
    started = time.perf_counter()
    deadline = started + timeout
    while time.perf_counter() < deadline:
        try:
            urllib.request.urlopen(url, timeout=1).read()
            return round((time.perf_counter() - started) * 1000.0, 1)
        except Exception:
            time.sleep(0.05)
    raise RuntimeError(f"Backend did not become ready at {url}")


def run(port: int = 8012) -> dict[str, float | int]:
    env = os.environ.copy()
    env["PYTHONPATH"] = f"{ROOT}:{BACKEND}"
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=BACKEND,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        startup_ms = _wait(f"http://127.0.0.1:{port}/")
        time.sleep(0.4)
        idle_cpu = _cpu_pct(proc.pid)
        idle_rss = _rss_kb(proc.pid)
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/live/start",
            data=json.dumps({"consent": True, "fps": 8}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(request, timeout=5).read()
        time.sleep(0.4)
        live_cpu = _cpu_pct(proc.pid)
        live_rss = _rss_kb(proc.pid)
        urllib.request.urlopen(
            urllib.request.Request(f"http://127.0.0.1:{port}/live/stop", data=b"{}", method="POST"),
            timeout=5,
        ).read()
        index = ROOT / "screen ai" / "dist" / "index.html"
        return {
            "startup_ms": startup_ms,
            "idle_cpu_pct": idle_cpu,
            "idle_rss_kb": idle_rss,
            "live_cpu_pct": live_cpu,
            "live_rss_kb": live_rss,
            "index_html_bytes": index.stat().st_size if index.exists() else 0,
        }
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
