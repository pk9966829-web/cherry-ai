import pytest

from benchmark_api import measure_endpoint, percentile, validate_base_url


def test_percentile_uses_nearest_rank_and_rejects_invalid_inputs():
    assert percentile([10, 30, 20, 40], 0.50) == 20
    assert percentile([10, 30, 20, 40], 0.95) == 40
    with pytest.raises(ValueError):
        percentile([], 0.95)


def test_benchmark_reports_bounded_metrics_without_response_content():
    calls = []

    def fake_probe(url, timeout):
        calls.append((url, timeout))
        return (12.5, None)

    result = measure_endpoint("https://api.example.test/health/live", requests=10, concurrency=2, probe=fake_probe)
    assert result["requests"] == 10
    assert result["errors"] == 0
    assert result["latency_ms"] == {"p50": 12.5, "p95": 12.5, "p99": 12.5, "max": 12.5}
    assert len(calls) == 10


def test_benchmark_rejects_remote_plain_http_and_embedded_credentials():
    with pytest.raises(ValueError):
        validate_base_url("http://api.example.test")
    with pytest.raises(ValueError):
        validate_base_url("https://user:password@api.example.test")
    with pytest.raises(ValueError):
        validate_base_url("https://api.example.test/path")
    with pytest.raises(ValueError):
        validate_base_url("https://api.example.test?token=secret")
    assert validate_base_url("http://127.0.0.1:8001") == "http://127.0.0.1:8001"


def test_benchmark_parameter_bounds_are_enforced():
    with pytest.raises(ValueError):
        measure_endpoint("https://api.example.test/health/live", requests=10_001)
    with pytest.raises(ValueError):
        measure_endpoint("https://api.example.test/health/live", concurrency=65)
