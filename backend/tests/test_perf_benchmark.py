from __future__ import annotations

import importlib.util
from pathlib import Path


def test_perf_benchmark_reports_startup_idle_and_live_numbers():
    path = Path(__file__).resolve().parents[2] / "scripts" / "perf_benchmark.py"
    spec = importlib.util.spec_from_file_location("perf_benchmark", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    report = module.run(port=8013)
    assert report["startup_ms"] > 0
    assert report["idle_rss_kb"] > 0
    assert report["idle_cpu_pct"] >= 0
    assert report["live_cpu_pct"] >= 0
