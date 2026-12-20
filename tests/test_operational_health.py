import json

from fastapi.testclient import TestClient

import database
import main


client = TestClient(main.app)


def test_liveness_does_not_depend_on_storage(monkeypatch):
    def unavailable():
        raise OSError("private database path must not be exposed")

    monkeypatch.setattr(database, "get_connection", unavailable)
    response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "alive"}


def test_readiness_reports_storage_failure_without_leaking_exception(monkeypatch):
    def unavailable():
        raise OSError("private database path must not be exposed")

    monkeypatch.setattr(database, "get_connection", unavailable)
    response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["detail"] == "VOSI storage is not ready."
    assert "private database path" not in response.text


def test_readiness_is_a_read_only_probe(monkeypatch):
    def forbidden_schema_initialization():
        raise AssertionError("readiness must not initialize or migrate schemas")

    monkeypatch.setattr(database, "initialize_database", forbidden_schema_initialization)
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["status"] == "ready"


def test_request_log_is_structured_and_excludes_query_and_body(caplog):
    request_secret = "do-not-log-this-query-secret"
    with caplog.at_level("INFO", logger="cherry_ai.operational"):
        response = client.get(
            f"/health/live?access_token={request_secret}",
            headers={"X-Request-ID": "trace-123"},
        )

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "trace-123"
    records = [record for record in caplog.records if record.name == "cherry_ai.operational"]
    assert records
    payload = json.loads(records[-1].message)
    assert payload == {
        "event": "http_request",
        "request_id": "trace-123",
        "method": "GET",
        "route": "/health/live",
        "status_code": 200,
        "duration_ms": payload["duration_ms"],
    }
    assert request_secret not in records[-1].message
    assert "access_token" not in records[-1].message


def test_invalid_request_id_is_replaced_with_safe_generated_id():
    response = client.get("/health/live", headers={"X-Request-ID": "bad id"})
    assert response.status_code == 200
    request_id = response.headers["X-Request-ID"]
    assert 1 <= len(request_id) <= 64
    assert all(character.isalnum() for character in request_id)
