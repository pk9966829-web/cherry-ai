from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

import main
from operational_runtime import OperationalMetrics, authorize_metrics_access


def test_metrics_are_bounded_and_report_latency_percentiles():
    metrics = OperationalMetrics(sample_limit=3, window_seconds=60)
    metrics.record_request("/health/live", 200, 10)
    metrics.record_request("/health/ready", 503, 80)
    metrics.record_request("/health/live", 200, 30)
    metrics.record_request("/health/live", 200, 40)

    snapshot = metrics.snapshot()
    assert snapshot["sample_capacity"] == 3
    assert snapshot["samples_in_window"] == 3
    assert snapshot["requests_total_since_start"] == 4
    assert snapshot["server_errors_in_window"] == 1
    assert snapshot["latency_ms"]["p50"] == 40
    assert snapshot["latency_ms"]["p95"] == 80
    assert snapshot["latency_ms"]["p99"] == 80


def test_metrics_reject_untrusted_route_labels_and_invalid_values():
    metrics = OperationalMetrics(sample_limit=8, window_seconds=60)
    metrics.record_request("/users/alice?token=secret", 200, float("nan"))
    metrics.record_request("not-a-route", True, float("inf"))
    snapshot = metrics.snapshot()
    assert all(entry["route"] == "/__unmatched__" for entry in snapshot["routes"])
    assert snapshot["server_errors_in_window"] == 1
    assert snapshot["latency_ms"]["max"] == 0


def test_route_cardinality_is_capped():
    metrics = OperationalMetrics(sample_limit=512, window_seconds=60)
    for index in range(200):
        metrics.record_request(f"/dynamic/{index}", 200, index)
    snapshot = metrics.snapshot()
    assert len(snapshot["routes"]) <= 129
    assert any(entry["route"] == "/__other__" for entry in snapshot["routes"])


def test_metrics_recording_is_thread_safe():
    metrics = OperationalMetrics(sample_limit=4096, window_seconds=60)
    with ThreadPoolExecutor(max_workers=12) as pool:
        list(pool.map(lambda index: metrics.record_request("/work", 200, index % 17), range(1500)))
    snapshot = metrics.snapshot()
    assert snapshot["requests_total_since_start"] == 1500
    assert snapshot["samples_in_window"] == 1500


def test_metrics_authentication_fails_closed_and_uses_bearer_secret():
    secret = "s" * 40
    admin = "a" * 40
    assert not authorize_metrics_access(None, secret, admin, admin)
    assert not authorize_metrics_access("Bearer " + secret, secret, admin, "")
    assert not authorize_metrics_access("Bearer " + secret, secret, admin, secret)
    assert not authorize_metrics_access("Basic " + secret, secret, admin, admin)
    assert not authorize_metrics_access("Bearer " + "x" * 40, secret, admin, admin)
    assert not authorize_metrics_access("Bearer " + secret, secret, "wrong", admin)
    assert authorize_metrics_access("Bearer " + secret, secret, admin, admin)


def test_operator_metrics_endpoint_requires_valid_service_secret(monkeypatch):
    client = TestClient(main.app)
    secret = "service-secret-value-that-is-long-enough-123456"
    admin = "operator-secret-value-that-is-long-enough-123456"
    monkeypatch.setenv("VOSI_AGENT_TOKEN", secret)
    monkeypatch.setenv("VOSI_ORCHESTRATION_ADMIN_TOKEN", admin)
    main.operational_metrics.reset()

    assert client.get("/ops/metrics").status_code == 401
    assert client.get("/ops/metrics", headers={"Authorization": "Bearer " + secret}).status_code == 401
    response = client.get("/ops/metrics", headers={"Authorization": "Bearer " + secret, "X-VOSI-Admin-Token": admin})
    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert payload["metrics"]["samples_in_window"] >= 2
    assert "access_token" not in response.text
    assert secret not in response.text
    assert admin not in response.text


def test_metrics_snapshot_never_contains_request_query_or_body():
    metrics = OperationalMetrics(sample_limit=16, window_seconds=60)
    metrics.record_request("/health/live", 200, 1)
    serialized = str(metrics.snapshot())
    assert "secret" not in serialized
    assert "user_id" not in serialized


def test_metrics_emit_threshold_alerts(monkeypatch):
    monkeypatch.setenv("VOSI_OPS_P95_LATENCY_WARN_MS", "100")
    monkeypatch.setenv("VOSI_OPS_ERROR_RATE_WARN_PERCENT", "10")
    monkeypatch.setenv("VOSI_OPS_ALERT_MIN_REQUESTS", "3")
    metrics = OperationalMetrics(sample_limit=16, window_seconds=60)
    metrics.record_request("/slow", 503, 150)
    metrics.record_request("/slow", 200, 200)
    metrics.record_request("/slow", 200, 250)
    snapshot = metrics.snapshot()
    codes = {alert["code"] for alert in snapshot["alerts"]}
    assert codes == {"high_p95_latency", "high_server_error_rate"}


def test_metrics_do_not_alert_before_minimum_sample_count(monkeypatch):
    monkeypatch.setenv("VOSI_OPS_P95_LATENCY_WARN_MS", "1")
    monkeypatch.setenv("VOSI_OPS_ALERT_MIN_REQUESTS", "10")
    metrics = OperationalMetrics(sample_limit=16, window_seconds=60)
    metrics.record_request("/slow", 200, 5000)
    assert metrics.snapshot()["alerts"] == []


def test_resource_pressure_is_reported_and_threshold_alerts_are_bounded(monkeypatch):
    monkeypatch.setenv("VOSI_OPS_SYSTEM_MEMORY_WARN_PERCENT", "80")
    monkeypatch.setenv("VOSI_OPS_PROCESS_MEMORY_WARN_MB", "100")
    metrics = OperationalMetrics(sample_limit=8, window_seconds=60)
    metrics._resource_snapshot = lambda: {
        "available": True,
        "system_memory_percent": 91.0,
        "process_memory_mb": 120.0,
        "process_memory_percent": 2.0,
    }
    snapshot = metrics.snapshot()
    codes = {alert["code"] for alert in snapshot["alerts"]}
    assert snapshot["resources"]["system_memory_percent"] == 91.0
    assert codes == {"high_system_memory_pressure", "high_process_memory_usage"}


def test_resource_probe_failure_is_non_fatal():
    metrics = OperationalMetrics(sample_limit=8, window_seconds=60)
    metrics._resource_snapshot = lambda: {
        "available": False,
        "system_memory_percent": None,
        "process_memory_mb": None,
        "process_memory_percent": None,
    }
    snapshot = metrics.snapshot()
    assert snapshot["resources"]["available"] is False
    assert not any("memory" in alert["code"] for alert in snapshot["alerts"])


def test_invalid_resource_thresholds_fall_back_safely(monkeypatch):
    monkeypatch.setenv("VOSI_OPS_SYSTEM_MEMORY_WARN_PERCENT", "nan")
    monkeypatch.setenv("VOSI_OPS_PROCESS_MEMORY_WARN_MB", "-1")
    metrics = OperationalMetrics(sample_limit=8, window_seconds=60)
    metrics._resource_snapshot = lambda: {
        "available": True,
        "system_memory_percent": 95.0,
        "process_memory_mb": 2048.0,
        "process_memory_percent": 5.0,
    }
    snapshot = metrics.snapshot()
    thresholds = snapshot["alert_thresholds"]
    assert thresholds["system_memory_warn_percent"] == 90.0
    assert thresholds["process_memory_warn_mb"] == 1024.0
    assert {alert["code"] for alert in snapshot["alerts"]} == {
        "high_system_memory_pressure", "high_process_memory_usage"
    }


def test_metrics_recording_failure_does_not_break_http_response(monkeypatch):
    client = TestClient(main.app)
    monkeypatch.setattr(main.operational_metrics, "record_request", lambda *args: (_ for _ in ()).throw(RuntimeError("metrics down")))
    response = client.get("/health/live")
    assert response.status_code == 200
