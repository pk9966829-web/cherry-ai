from datetime import datetime, timedelta, timezone
import hashlib
import json
import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND_DIR))

import agent_api
from agent_runtime import AgentRuntime
from device_registry import DeviceRegistry


def make_client():
    app = FastAPI()
    app.include_router(agent_api.router)
    return TestClient(app)


def pair(client, admin, db_path, platform, label, capabilities):
    pairing = client.post(
        "/agent/devices/pairing",
        headers=admin,
        json={"platform": platform, "label": label},
    ).json()["pairing"]
    return client.post(
        "/agent/devices/pair",
        json={"pairing_code": pairing["pairing_code"], "capabilities": capabilities},
    ).json()["device"]


def auth(device):
    return {"Authorization": "Bearer " + device["device_token"]}


def setup_api(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "orchestrator.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    admin = {"Authorization": "Bearer admin-secret"}
    return client, admin, db_path


def test_scheduled_task_is_persisted_and_not_claimable_early(tmp_path):
    runtime = AgentRuntime(tmp_path / "schedule.sqlite3")
    future = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    task = runtime.create_task(
        "Search tomorrow's deals",
        [{
            "step_id": "search",
            "capability": "browser.search_products",
            "target_platform": "browser",
            "title": "Search product listings",
            "arguments": {"query": "wireless headphones"},
        }],
        scheduled_at=future,
    )
    assert task["state"] == "scheduled"
    assert task["scheduled_at"] == future
    assert runtime.claim_next_step(
        task["task_id"], "chrome-1", "browser", {"browser.search_products"}
    ) is None
    restarted = AgentRuntime(tmp_path / "schedule.sqlite3")
    assert restarted.get_task(task["task_id"])["scheduled_at"] == future


def test_scheduled_at_requires_timezone(tmp_path):
    runtime = AgentRuntime(tmp_path / "bad-schedule.sqlite3")
    try:
        runtime.create_task(
            "Search later",
            [{
                "step_id": "search",
                "capability": "browser.search_products",
                "target_platform": "browser",
                "title": "Search",
                "arguments": {"query": "headphones"},
            }],
            scheduled_at="2026-11-13T08:00:00",
        )
    except ValueError as exc:
        assert "timezone" in str(exc)
    else:
        raise AssertionError("A timezone-naive schedule must be rejected.")


def test_purchase_capability_is_disabled_even_with_a_complete_checkout(monkeypatch, tmp_path):
    client, _admin, _db_path = setup_api(monkeypatch, tmp_path)
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: {
        "device_id": "phone-origin", "user_id": "account-a", "platform": "android",
        "capabilities": ["agent.task.request"],
    })
    checkout = {
        "merchant": "Example food merchant",
        "items": [{"name": "Vegetable meal", "quantity": 1, "unit_price": 180}],
        "delivery_address": "Address selected in merchant checkout",
        "total": 224, "currency": "INR", "payment_method": "UPI",
    }
    response = client.post(
        "/agent/tasks/request",
        headers={"Authorization": "Bearer phone-origin"},
        json={"goal": "Place an order", "steps": [{
            "step_id": "place-order", "capability": "commerce.order.place",
            "target_platform": "browser", "title": "Submit the reviewed order",
            "arguments": {"checkout_summary": checkout},
        }]},
    )
    assert response.status_code == 403
    assert "not supported" in response.json()["detail"].lower()
    assert agent_api.runtime.list_tasks(user_id="account-a") == []
def test_order_request_is_rejected_before_checkout_arguments_are_processed(monkeypatch, tmp_path):
    client, _admin, _db_path = setup_api(monkeypatch, tmp_path)
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: {
        "device_id": "phone-origin", "user_id": "account-a", "platform": "android",
        "capabilities": ["agent.task.request"],
    })
    response = client.post(
        "/agent/tasks/request",
        headers={"Authorization": "Bearer phone-origin"},
        json={
            "goal": "Place an order",
            "steps": [{
                "step_id": "order",
                "capability": "commerce.order.place",
                "target_platform": "browser",
                "title": "Submit order",
                "arguments": {"checkout_summary": {"merchant": "Swiggy"}},
            }],
        },
    )
    assert response.status_code == 403


def test_scheduled_phone_task_is_not_offered_to_executor_before_due(monkeypatch, tmp_path):
    client, admin, db_path = setup_api(monkeypatch, tmp_path)
    phone = pair(client, admin, db_path, "android", "VOSI phone", ["agent.task.request"])
    chrome = pair(client, admin, db_path, "browser", "VOSI Chrome", ["browser.search_products"])
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    created = agent_api.runtime.create_task(
        goal="Search for deals in one hour",
        scheduled_at=future,
        origin_device_id=phone["device_id"],
        steps=[{
            "step_id": "search", "capability": "browser.search_products",
            "target_platform": "browser", "title": "Search deals",
            "arguments": {"query": "deals"},
        }],
    )
    assert created["state"] == "scheduled"
    available = client.get("/agent/tasks/available", headers=auth(chrome))
    assert available.status_code == 200
    assert available.json()["tasks"] == []
