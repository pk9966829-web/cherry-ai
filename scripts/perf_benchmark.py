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


def _rss_kb(pid: int) -> int:
    try:
        import psutil

        return int(psutil.Process(pid).memory_info().rss / 1024)
    except ImportError:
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
