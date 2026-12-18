"""Stateless, account-authenticated MCP-compatible bridge for CHERRY connectors.

Only read-only, allow-listed connector operations are exposed here. Mutating
operations remain available through the existing confirmation-digest dispatch
contract and are intentionally not exposed as one-click MCP tools.
"""
from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Header, HTTPException
from pydantic import ValidationError

from identity_api import _account
from connectors_dispatch_api import ConnectorDispatchRequest, dispatch_connector_action

router = APIRouter(tags=["MCP Compatibility"])

_READ_TOOLS: dict[str, tuple[str, str, dict[str, Any]]] = {
    "gmail_search": (
        "google_gmail", "search",
        {"type": "object", "properties": {
            "query": {"type": "string", "maxLength": 500},
            "count": {"type": "integer", "minimum": 1, "maximum": 25},
        }, "required": ["query"], "additionalProperties": False},
    ),
    "gmail_read_message": (
        "google_gmail", "read_message",
        {"type": "object", "properties": {
            "message_id": {"type": "string", "minLength": 1, "maxLength": 200},
        }, "required": ["message_id"], "additionalProperties": False},
    ),
    "calendar_list_events": (
        "google_calendar", "list_events",
        {"type": "object", "properties": {
            "max_results": {"type": "integer", "minimum": 1, "maximum": 25},
            "time_min": {"type": "string", "maxLength": 64},
        }, "additionalProperties": False},
    ),
    "drive_search": (
        "google_drive", "search",
        {"type": "object", "properties": {
            "query": {"type": "string", "maxLength": 500},
            "count": {"type": "integer", "minimum": 1, "maximum": 25},
            "page_token": {"type": "string", "maxLength": 2048},
        }, "required": ["query"], "additionalProperties": False},
    ),
    "drive_read_metadata": (
        "google_drive", "read_metadata",
        {"type": "object", "properties": {
            "file_id": {"type": "string", "minLength": 1, "maxLength": 200},
        }, "required": ["file_id"], "additionalProperties": False},
    ),
}


def _rpc_error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _tool_definitions() -> list[dict[str, Any]]:
    return [
        {
            "name": name,
            "description": f"Account-scoped read-only {connector}.{operation}.",
            "inputSchema": schema,
        }
        for name, (connector, operation, schema) in _READ_TOOLS.items()
    ]


@router.post("/mcp")
def mcp_json_rpc(
    body: dict[str, Any],
    authorization: str | None = Header(default=None),
):
    """Handle initialize, ping, tools/list and tools/call using JSON-RPC 2.0."""
    request_id = body.get("id")
    if (
        body.get("jsonrpc") != "2.0"
        or not isinstance(body.get("method"), str)
        or ("id" in body and request_id is not None and type(request_id) not in {str, int})
        or (isinstance(request_id, str) and len(request_id) > 128)
    ):
        return _rpc_error(request_id, -32600, "Invalid JSON-RPC 2.0 request.")
    method = body["method"]
    params = body.get("params", {})
    if not isinstance(params, dict):
        return _rpc_error(request_id, -32602, "params must be an object.")
    try:
        if len(json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")) > 16_384:
            return _rpc_error(request_id, -32600, "JSON-RPC request exceeds the 16 KB limit.")
    except (TypeError, ValueError, OverflowError):
        return _rpc_error(request_id, -32600, "JSON-RPC request must contain finite JSON values.")

    if method in {"initialize", "ping", "notifications/initialized"}:
        if method == "notifications/initialized" or "id" not in body:
            return {}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": request_id, "result": {}}
        return {
            "jsonrpc": "2.0", "id": request_id,
            "result": {
                # Advertise the version this bridge actually implements; do not echo arbitrary client versions.
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "cherry-ai-connectors", "version": "1.0.0"},
            },
        }

    if method not in {"tools/list", "tools/call"}:
        return _rpc_error(request_id, -32601, "Method not found.")
    try:
        account = _account(authorization)
    except HTTPException as exc:
        return _rpc_error(request_id, -32001, "Authentication required.")

    if method == "tools/list":
        return {
            "jsonrpc": "2.0", "id": request_id,
            "result": {"tools": _tool_definitions()},
        }

    name = params.get("name")
    arguments = params.get("arguments", {})
    if not isinstance(name, str) or name not in _READ_TOOLS:
        return _rpc_error(request_id, -32602, "Unknown or unavailable tool.")
    if not isinstance(arguments, dict):
        return _rpc_error(request_id, -32602, "Tool arguments must be an object.")

    connector_id, operation, schema = _READ_TOOLS[name]
    properties = schema.get("properties", {})
    if set(arguments) - set(properties):
        return _rpc_error(request_id, -32602, "Tool arguments contain unsupported fields.")
    for field in schema.get("required", []):
        if field not in arguments:
            return _rpc_error(request_id, -32602, f"Missing required argument: {field}.")
    for key, value in arguments.items():
        definition = properties[key]
        if definition.get("type") == "string" and (
            not isinstance(value, str)
            or len(value) < definition.get("minLength", 0)
            or len(value) > definition.get("maxLength", 4096)
        ):
            return _rpc_error(request_id, -32602, f"Invalid argument: {key}.")
        if definition.get("type") == "integer" and (
            type(value) is not int
            or value < definition.get("minimum", 0)
            or value > definition.get("maximum", 100)
        ):
            return _rpc_error(request_id, -32602, f"Invalid argument: {key}.")

    try:
        dispatch_request = ConnectorDispatchRequest(
            connector_id=connector_id,
            operation=operation,
            payload=arguments,
            idempotency_key="mcp:" + uuid.uuid4().hex,
        )
        result = dispatch_connector_action(dispatch_request, authorization=authorization)
    except HTTPException as exc:
        return _rpc_error(request_id, -32000, f"Connector request failed (HTTP {exc.status_code}).")
    except (ValidationError, TypeError, ValueError):
        return _rpc_error(request_id, -32602, "Tool arguments failed validation.")

    # MCP tool content is text-encoded JSON; connector receipts remain server-side.
    try:
        serialized = json.dumps(
            result, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
        )
    except (TypeError, ValueError, OverflowError):
        return _rpc_error(request_id, -32603, "Connector returned a non-JSON result.")
    if len(serialized.encode("utf-8")) > 64_000:
        return _rpc_error(request_id, -32603, "Connector result exceeds the 64 KB response limit.")
    return {
        "jsonrpc": "2.0", "id": request_id,
        "result": {
            "content": [{"type": "text", "text": serialized}],
            "isError": False,
        },
    }
