"""Contract and security tests for the stateless MCP connector bridge."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

import mcp_compat_api as mcp


def _client(monkeypatch):
    app = FastAPI()
    app.include_router(mcp.router)
    monkeypatch.setattr(mcp, "_account", lambda auth: {"user_id": "account-a"})
    return TestClient(app)


def test_mcp_initialize_and_ping_follow_json_rpc_contract(monkeypatch):
    client = _client(monkeypatch)
    initialized = client.post("/mcp", json={
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2024-11-05"},
    }).json()
    assert initialized["result"]["serverInfo"]["name"] == "cherry-ai-connectors"
    unsupported = client.post("/mcp", json={
        "jsonrpc": "2.0", "id": 10, "method": "initialize",
        "params": {"protocolVersion": "2099-01-01"},
    }).json()
    assert unsupported["result"]["protocolVersion"] == "2024-11-05"
    assert client.post("/mcp", json={
        "jsonrpc": "2.0", "id": 2, "method": "ping",
    }).json() == {"jsonrpc": "2.0", "id": 2, "result": {}}


def test_tools_list_exposes_only_read_only_allowlisted_tools(monkeypatch):
    client = _client(monkeypatch)
    result = client.post("/mcp", json={
        "jsonrpc": "2.0", "id": 3, "method": "tools/list",
    }, headers={"Authorization": "Bearer account-token"}).json()
    names = {tool["name"] for tool in result["result"]["tools"]}
    assert names == {
        "gmail_search", "gmail_read_message", "calendar_list_events",
        "drive_search", "drive_read_metadata",
    }
    assert "gmail_send" not in names
    assert "calendar_create_event" not in names


def test_tools_call_dispatches_with_authenticated_account(monkeypatch):
    client = _client(monkeypatch)
    calls = []
    monkeypatch.setattr(
        mcp, "dispatch_connector_action",
        lambda request, authorization: calls.append((request, authorization)) or {
            "success": True, "result": {"messages": []},
        },
    )
    response = client.post("/mcp", json={
        "jsonrpc": "2.0", "id": "call-1", "method": "tools/call",
        "params": {"name": "gmail_search", "arguments": {"query": "invoice", "count": 5}},
    }, headers={"Authorization": "Bearer account-token"}).json()
    assert response["result"]["isError"] is False
    assert calls[0][0].connector_id == "google_gmail"
    assert calls[0][0].operation == "search"
    assert calls[0][0].payload == {"query": "invoice", "count": 5}
    assert calls[0][1] == "Bearer account-token"


def test_tools_call_rejects_unknown_and_mutating_tools(monkeypatch):
    client = _client(monkeypatch)
    for name in ("shell_execute", "gmail_send", "calendar_create_event"):
        response = client.post("/mcp", json={
            "jsonrpc": "2.0", "id": 4, "method": "tools/call",
            "params": {"name": name, "arguments": {}},
        }, headers={"Authorization": "Bearer account-token"}).json()
        assert response["error"]["code"] == -32602


def test_tools_call_rejects_extra_arguments_before_dispatch(monkeypatch):
    client = _client(monkeypatch)
    monkeypatch.setattr(
        mcp, "dispatch_connector_action",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not dispatch")),
    )
    response = client.post("/mcp", json={
        "jsonrpc": "2.0", "id": 5, "method": "tools/call",
        "params": {"name": "gmail_search", "arguments": {
            "query": "invoice", "authorization": "attacker-token",
        }},
    }, headers={"Authorization": "Bearer account-token"}).json()
    assert response["error"]["code"] == -32602

def test_tools_call_rejects_empty_required_string_before_dispatch(monkeypatch):
    client = _client(monkeypatch)
    monkeypatch.setattr(
        mcp, "dispatch_connector_action",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not dispatch")),
    )
    response = client.post("/mcp", json={
        "jsonrpc": "2.0", "id": 6, "method": "tools/call",
        "params": {"name": "gmail_read_message", "arguments": {"message_id": ""}},
    }, headers={"Authorization": "Bearer account-token"}).json()
    assert response["error"]["code"] == -32602

def test_mcp_rejects_null_params_and_non_scalar_request_ids(monkeypatch):
    client = _client(monkeypatch)
    null_params = client.post("/mcp", json={
        "jsonrpc": "2.0", "id": 7, "method": "tools/list", "params": None,
    }).json()
    invalid_id = client.post("/mcp", json={
        "jsonrpc": "2.0", "id": {"nested": "id"}, "method": "ping",
    }).json()
    assert null_params["error"]["code"] == -32602
    assert invalid_id["error"]["code"] == -32600


def test_mcp_bounds_and_validates_connector_response(monkeypatch):
    client = _client(monkeypatch)
    for connector_result in (
        {"success": True, "data": "x" * 65_000},
        {"success": True, "data": float("nan")},
    ):
        monkeypatch.setattr(mcp, "dispatch_connector_action", lambda *args, value=connector_result, **kwargs: value)
        response = client.post("/mcp", json={
            "jsonrpc": "2.0", "id": "bounded", "method": "tools/call",
            "params": {"name": "gmail_search", "arguments": {"query": "test"}},
        }, headers={"Authorization": "Bearer account-token"}).json()
        assert response["error"]["code"] == -32603
