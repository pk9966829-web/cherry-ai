"""Repeatable, privacy-safe HTTP health probe benchmark for deployment baselines."""
from __future__ import annotations

import argparse
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def validate_base_url(base_url: str) -> str:
    try:
        parsed = urlsplit(base_url)
        _ = parsed.port
    except ValueError as exc:
        raise ValueError("base_url must be a valid HTTP(S) origin.") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("base_url must be an HTTP(S) origin without credentials, path, or query.")
    if parsed.scheme == "http" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Remote benchmark targets must use HTTPS.")
    return base_url.rstrip("/")


def percentile(values: list[float], quantile: float) -> float:
    if not values or not 0 < quantile <= 1:
        raise ValueError("values and a quantile in (0, 1] are required.")
    ordered = sorted(values)
    index = max(0, math.ceil(quantile * len(ordered)) - 1)
    return round(ordered[index], 2)


def _probe(url: str, timeout: float) -> tuple[float, str | None]:
    started = time.perf_counter()
    try:
        request = Request(url, headers={"Accept": "application/json"})
        with urlopen(request, timeout=timeout) as response:
            response.read(1024)
            if response.status != 200:
                return (time.perf_counter() - started) * 1000, "HTTPStatus"
    except HTTPError:
        return (time.perf_counter() - started) * 1000, "HTTPError"
    except (URLError, TimeoutError, OSError):
        return (time.perf_counter() - started) * 1000, "NetworkError"
    return (time.perf_counter() - started) * 1000, None


def measure_endpoint(
    url: str,
    requests: int = 100,
    concurrency: int = 8,
    timeout: float = 5.0,
    probe=_probe,
) -> dict:
    if type(requests) is not int or not 1 <= requests <= 10_000:
        raise ValueError("requests must be an integer between 1 and 10000.")
    if type(concurrency) is not int or not 1 <= concurrency <= 64:
        raise ValueError("concurrency must be an integer between 1 and 64.")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= 30:
        raise ValueError("timeout must be between 0 and 30 seconds.")

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        results = list(executor.map(lambda _: probe(url, timeout), range(requests)))
    elapsed = max(time.perf_counter() - started, 0.000001)
    latencies = [result[0] for result in results]
    errors = sum(result[1] is not None for result in results)
    return {
        "url": url,
        "requests": requests,
        "concurrency": concurrency,
        "errors": errors,
        "duration_seconds": round(elapsed, 3),
        "requests_per_second": round(requests / elapsed, 2),
        "latency_ms": {
            "p50": percentile(latencies, 0.50),
            "p95": percentile(latencies, 0.95),
            "p99": percentile(latencies, 0.99),
            "max": round(max(latencies), 2),
        },
    }


def run_benchmark(base_url: str, requests: int = 100, concurrency: int = 8, timeout: float = 5.0) -> dict:
    base_url = validate_base_url(base_url)
    return {
        "requests_per_endpoint": requests,
        "concurrency": concurrency,
        "timeout_seconds": timeout,
        "results": [
            measure_endpoint(f"{base_url}/health/live", requests, concurrency, timeout),
            measure_endpoint(f"{base_url}/health/ready", requests, concurrency, timeout),
        ],
        "note": "Health-probe baseline only; this does not simulate AI-provider or screen-upload workloads.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8001")
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--timeout", type=float, default=5.0)
    args = parser.parse_args()
    print(json.dumps(run_benchmark(args.base_url, args.requests, args.concurrency, args.timeout), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
