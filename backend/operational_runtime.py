"""Bounded, privacy-preserving operational metrics for CHERRY AI.

This is process-local telemetry: it deliberately stores only route templates,
status codes, and latency samples. It never accepts request bodies, query
strings, credentials, user identifiers, or arbitrary labels.
"""
from __future__ import annotations

from collections import Counter, deque
from datetime import datetime, timezone
import hmac
import math
import os
import re
import threading
import time
from typing import Any

_SAMPLE_LIMIT = 4096
_ROUTE_LIMIT = 128
_WINDOW_SECONDS = 900
_ROUTE_PATTERN = re.compile(r"^/[A-Za-z0-9_./{}:-]{0,159}$")


def authorize_metrics_access(authorization: str | None, configured_secret: str, admin_token: str | None, configured_admin_secret: str) -> bool:
    """Require both service authentication and a distinct operator-only secret."""
    service = configured_secret.strip() if isinstance(configured_secret, str) else ""
    admin = configured_admin_secret.strip() if isinstance(configured_admin_secret, str) else ""
    if len(service) < 32 or len(admin) < 32 or hmac.compare_digest(service, admin):
        return False
    if not isinstance(authorization, str) or not isinstance(admin_token, str):
        return False
    scheme, separator, supplied = authorization.partition(" ")
    return (bool(separator and scheme.lower() == "bearer" and supplied)
            and hmac.compare_digest(supplied.encode("utf-8"), service.encode("utf-8"))
            and hmac.compare_digest(admin_token.encode("utf-8"), admin.encode("utf-8")))


class OperationalMetrics:
    """Thread-safe rolling request telemetry with bounded memory/cardinality."""

    def __init__(self, *, sample_limit: int = _SAMPLE_LIMIT, window_seconds: int = _WINDOW_SECONDS):
        if type(sample_limit) is not int or not 1 <= sample_limit <= 100_000:
            raise ValueError("sample_limit must be between 1 and 100000")
        if type(window_seconds) is not int or not 1 <= window_seconds <= 86_400:
            raise ValueError("window_seconds must be between 1 and 86400")
        self._samples: deque[tuple[float, str, int, float]] = deque(maxlen=sample_limit)
        self._window_seconds = window_seconds
        self._started = time.monotonic()
        self._lock = threading.RLock()
        self._requests_total = 0
        self._dropped_route_labels = 0

    @staticmethod
    def _percentile(values: list[float], percentile: float) -> float:
        if not values:
            return 0.0
        ordered = sorted(values)
        index = max(0, math.ceil(percentile * len(ordered)) - 1)
        return round(ordered[index], 2)

    @staticmethod
    def _safe_route(route: str) -> str:
        if not isinstance(route, str) or not _ROUTE_PATTERN.fullmatch(route):
            return "/__unmatched__"
        return route

    def record_request(self, route: str, status_code: int, duration_ms: float) -> None:
        """Record only bounded, validated operational fields."""
        if isinstance(status_code, bool) or not isinstance(status_code, int) or not 100 <= status_code <= 599:
            status_code = 500
        if isinstance(duration_ms, bool) or not isinstance(duration_ms, (int, float)) or not math.isfinite(duration_ms):
            duration_ms = 0.0
        duration = min(300_000.0, max(0.0, float(duration_ms)))
        safe_route = self._safe_route(route)
        now = time.time()
        with self._lock:
            known_routes = {sample[1] for sample in self._samples}
            if safe_route not in known_routes and len(known_routes) >= _ROUTE_LIMIT:
                safe_route = "/__other__"
                self._dropped_route_labels += 1
            self._samples.append((now, safe_route, status_code, duration))
            self._requests_total += 1

    def snapshot(self) -> dict[str, Any]:
        now = time.time()
        cutoff = now - self._window_seconds
        with self._lock:
            samples = [sample for sample in self._samples if sample[0] >= cutoff]
            requests_total = self._requests_total
            dropped_labels = self._dropped_route_labels
            uptime = max(0.0, time.monotonic() - self._started)
        durations = [sample[3] for sample in samples]
        status_counts = Counter(str(sample[2] // 100) for sample in samples)
        route_groups: dict[str, list[tuple[int, float]]] = {}
        for _, route, status, duration in samples:
            route_groups.setdefault(route, []).append((status, duration))
        by_route = []
        for route, entries in sorted(route_groups.items()):
            latencies = [entry[1] for entry in entries]
            by_route.append({
                "route": route,
                "requests": len(entries),
                "server_errors": sum(status >= 500 for status, _ in entries),
                "average_latency_ms": round(sum(latencies) / len(latencies), 2),
                "p95_latency_ms": self._percentile(latencies, 0.95),
            })
        total = len(samples)
        error_rate = (sum(sample[2] >= 500 for sample in samples) / total * 100.0) if total else 0.0
        p95_latency = self._percentile(durations, 0.95)
        try:
            latency_threshold = float(os.getenv("VOSI_OPS_P95_LATENCY_WARN_MS", "1500"))
            error_threshold = float(os.getenv("VOSI_OPS_ERROR_RATE_WARN_PERCENT", "5"))
            min_requests = int(os.getenv("VOSI_OPS_ALERT_MIN_REQUESTS", "20"))
            system_memory_threshold = float(os.getenv("VOSI_OPS_SYSTEM_MEMORY_WARN_PERCENT", "90"))
            process_memory_threshold = float(os.getenv("VOSI_OPS_PROCESS_MEMORY_WARN_MB", "1024"))
            if (
                not math.isfinite(latency_threshold) or latency_threshold <= 0
                or not math.isfinite(error_threshold) or not 0 < error_threshold <= 100
                or not 1 <= min_requests <= 1000000
                or not math.isfinite(system_memory_threshold) or not 1 <= system_memory_threshold <= 100
                or not math.isfinite(process_memory_threshold) or process_memory_threshold <= 0
            ):
                raise ValueError
        except (TypeError, ValueError):
            latency_threshold, error_threshold, min_requests = 1500.0, 5.0, 20
            system_memory_threshold, process_memory_threshold = 90.0, 1024.0
        resources = self._resource_snapshot()
        alerts = []
        if total >= min_requests and p95_latency >= latency_threshold:
            alerts.append({"code": "high_p95_latency", "severity": "warning", "value": p95_latency, "threshold": latency_threshold})
        if total >= min_requests and error_rate >= error_threshold:
            alerts.append({"code": "high_server_error_rate", "severity": "critical", "value": round(error_rate, 2), "threshold": error_threshold})
        if resources["available"]:
            system_memory = resources["system_memory_percent"]
            process_memory = resources["process_memory_mb"]
            if system_memory is not None and system_memory >= system_memory_threshold:
                alerts.append({"code": "high_system_memory_pressure", "severity": "warning", "value": system_memory, "threshold": system_memory_threshold})
            if process_memory is not None and process_memory >= process_memory_threshold:
                alerts.append({"code": "high_process_memory_usage", "severity": "warning", "value": process_memory, "threshold": process_memory_threshold})
        return {
            "window_seconds": self._window_seconds,
            "resources": resources,
            "alert_thresholds": {"p95_latency_warn_ms": latency_threshold, "server_error_rate_warn_percent": error_threshold, "minimum_requests": min_requests, "system_memory_warn_percent": system_memory_threshold, "process_memory_warn_mb": process_memory_threshold},
            "alerts": alerts,
            "sample_capacity": self._samples.maxlen,
            "samples_in_window": len(samples),
            "requests_total_since_start": requests_total,
            "server_errors_in_window": sum(sample[2] >= 500 for sample in samples),
            "client_errors_in_window": sum(400 <= sample[2] < 500 for sample in samples),
            "status_families": {f"{key}xx": value for key, value in sorted(status_counts.items())},
            "latency_ms": {
                "average": round(sum(durations) / len(durations), 2) if durations else 0.0,
                "p50": self._percentile(durations, 0.50),
                "p95": p95_latency,
                "p99": self._percentile(durations, 0.99),
                "max": round(max(durations), 2) if durations else 0.0,
            },
            "routes": by_route,
            "route_labels_collapsed": dropped_labels,
            "uptime_seconds": round(uptime, 2),
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    @staticmethod
    def _resource_snapshot() -> dict[str, Any]:
        """Read coarse process/system memory pressure without exposing host identifiers."""
        try:
            import psutil

            process = psutil.Process()
            virtual_memory = psutil.virtual_memory()
            memory_info = process.memory_info()
            return {
                "available": True,
                "system_memory_percent": round(float(virtual_memory.percent), 2),
                "process_memory_mb": round(float(memory_info.rss) / (1024 * 1024), 2),
                "process_memory_percent": round(float(process.memory_percent()), 2),
            }
        except Exception:
            # psutil may be unavailable or restricted in minimal/container runtimes.
            return {
                "available": False,
                "system_memory_percent": None,
                "process_memory_mb": None,
                "process_memory_percent": None,
            }

    def reset(self) -> None:
        """Reset counters and samples; intended for isolated tests and process lifecycle."""
        with self._lock:
            self._samples.clear()
            self._requests_total = 0
            self._dropped_route_labels = 0
            self._started = time.monotonic()


metrics = OperationalMetrics()
