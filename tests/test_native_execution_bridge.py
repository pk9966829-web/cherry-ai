from fastapi.testclient import TestClient

import main
from local_command import _open_target


client = TestClient(main.app, client=("127.0.0.1", 54321))


def test_execution_agent_status_reports_native_executor():
    response = client.get("/execution-agent/status")
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert data["available"] is True
    assert data["executor"] == "native_allowlisted_command_router"
    assert "open_app_or_website" in data["native_capabilities"]


def test_execute_allowlisted_open_command(monkeypatch):
    opened = []
    monkeypatch.setattr("local_command._open_target", lambda target: opened.append(target) or True)
    response = client.post("/execution-agent/execute", json={"command": "open YouTube"})
    assert response.status_code == 200
    data = response.json()
    assert data["supported"] is True
    assert data["executed"] is True
    assert data["success"] is True
    assert opened == ["https://www.youtube.com"]


def test_unsupported_command_does_not_execute():
    response = client.post("/execution-agent/execute", json={"command": "run arbitrary shell command"})
    assert response.status_code == 200
    data = response.json()
    assert data["supported"] is False
    assert data["executed"] is False


def test_shutdown_request_is_not_executed_without_confirmation():
    response = client.post("/execution-agent/execute", json={"command": "shutdown my pc"})
    assert response.status_code == 200
    data = response.json()
    assert data["supported"] is True
    assert data["executed"] is False
    assert data["requires_confirmation"] is True
