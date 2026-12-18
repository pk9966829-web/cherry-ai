import sqlite3
from datetime import datetime, timezone
import sys
import time
import uuid
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND_DIR))

import agent_api  # noqa: E402
from agent_runtime import AgentRuntime  # noqa: E402
from device_registry import DeviceRegistry  # noqa: E402
from receipt_security import arguments_sha256, sign_receipt  # noqa: E402


def make_client():
    app = FastAPI()
    app.include_router(agent_api.router)
    return TestClient(app)


def test_agent_api_requires_configured_token(monkeypatch):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "")
    response = make_client().get("/agent/capabilities")
    assert response.status_code == 503


def test_agent_api_rejects_invalid_token(monkeypatch):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "secret-token")
    response = make_client().get(
        "/agent/capabilities",
        headers={"Authorization": "Bearer wrong-token"},
    )
    assert response.status_code == 401


def test_agent_api_creates_and_reads_task(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "secret-token")
    agent_api.runtime = AgentRuntime(tmp_path / "api.sqlite3")
    client = make_client()
    headers = {"Authorization": "Bearer secret-token"}
    payload = {
        "goal": "Set phone volume",
        "origin_device_id": "desktop-1",
        "idempotency_key": "goal-001",
        "steps": [{
            "step_id": "set-volume",
            "capability": "device.volume.set",
            "target_platform": "android",
            "title": "Set phone volume",
            "arguments": {"volume": 45},
        }],
    }

    created = client.post("/agent/tasks", json=payload, headers=headers)
    assert created.status_code == 200
    task_id = created.json()["task"]["task_id"]

    fetched = client.get(f"/agent/tasks/{task_id}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["task"]["goal"] == payload["goal"]


def test_device_task_queue_is_scoped_to_paired_platform_and_capabilities(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "device-queue.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    admin = {"Authorization": "Bearer admin-secret"}

    def pair(platform, label, capabilities):
        pairing = client.post(
            "/agent/devices/pairing",
            headers=admin,
            json={"platform": platform, "label": label},
        ).json()["pairing"]
        return client.post(
            "/agent/devices/pair",
            json={"pairing_code": pairing["pairing_code"], "capabilities": capabilities},
        ).json()["device"]

    browser = pair("browser", "Chrome", ["browser.search_products"])
    android = pair("android", "Phone", ["phone.contacts.read"])
    created = agent_api.runtime.create_task("Search body spray", [{
        "step_id": "search", "capability": "browser.search_products",
        "target_platform": "browser", "title": "Search product listings",
        "arguments": {"query": "body spray under 1000"},
    }])

    browser_headers = {"Authorization": f"Bearer {browser['device_token']}"}
    android_headers = {"Authorization": f"Bearer {android['device_token']}"}
    assert client.get("/agent/tasks/available", headers=android_headers).json()["tasks"] == []
    available = client.get("/agent/tasks/available", headers=browser_headers)
    assert available.status_code == 200
    assert available.json()["tasks"][0]["task_id"] == created["task_id"]

    claim = client.post(
        f"/agent/tasks/{created['task_id']}/claim",
        headers=browser_headers,
    )
    assert claim.status_code == 200
    assert claim.json()["step"]["step_id"] == "search"
    assert client.get("/agent/tasks/available", headers=browser_headers).json()["tasks"] == []


def test_paired_worker_claim_renew_and_result_lifecycle(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "worker-lease-lifecycle.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    admin = {"Authorization": "Bearer admin-secret"}
    pairing = client.post(
        "/agent/devices/pairing",
        headers=admin,
        json={"platform": "browser", "label": "Lifecycle browser"},
    ).json()["pairing"]
    device = client.post(
        "/agent/devices/pair",
        json={
            "pairing_code": pairing["pairing_code"],
            "capabilities": ["browser.search_products"],
        },
    ).json()["device"]
    worker_headers = {"Authorization": f"Bearer {device['device_token']}"}
    task = agent_api.runtime.create_task(
        "Search for a desk lamp",
        origin_device_id="owner-phone",
        owner_user_id=device["user_id"],
        steps=[{
            "step_id": "lookup",
            "capability": "browser.search_products",
            "target_platform": "browser",
            "title": "Search for a desk lamp",
            "arguments": {"query": "desk lamp"},
        }],
    )
    task_id = task["task_id"]

    claim = client.post(f"/agent/tasks/{task_id}/claim", headers=worker_headers)
    assert claim.status_code == 200, claim.text
    assert claim.json()["step"]["step_id"] == "lookup"

    renewed = client.post(
        f"/agent/tasks/{task_id}/steps/lookup/lease",
        headers=worker_headers,
    )
    assert renewed.status_code == 200, renewed.text
    assert renewed.json()["lease"]["claimed_by"] == device["device_id"]

    result = client.post(
        f"/agent/tasks/{task_id}/steps/lookup/result",
        headers=worker_headers,
        json={"success": True, "verified": False, "receipt": {}},
    )
    assert result.status_code == 200, result.text
    assert result.json()["task"]["state"] == "completed"
    assert result.json()["task"]["steps"][0]["state"] == "completed"

    terminal_renewal = client.post(
        f"/agent/tasks/{task_id}/steps/lookup/lease",
        headers=worker_headers,
    )
    assert terminal_renewal.status_code == 422, terminal_renewal.text


def test_worker_lease_renewal_is_account_device_and_capability_scoped(monkeypatch, tmp_path):
    runtime = AgentRuntime(tmp_path / "lease-renewal-api.sqlite3")
    agent_api.runtime = runtime
    task = runtime.create_task(
        "Run a browser lookup",
        origin_device_id="origin-phone",
        owner_user_id="owner-account",
        steps=[{
            "step_id": "lookup",
            "capability": "browser.search_products",
            "target_platform": "browser",
            "title": "Search products",
            "arguments": {"query": "desk lamp"},
        }],
    )
    runtime.claim_next_step(
        task["task_id"], "browser-worker", "browser", {"browser.search_products"},
    )
    authenticated = {
        "device_id": "browser-worker",
        "user_id": "owner-account",
        "platform": "browser",
        "capabilities": ["browser.search_products"],
    }
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: authenticated)
    client = make_client()
    path = f"/agent/tasks/{task['task_id']}/steps/lookup/lease"
    headers = {"Authorization": "Bearer worker-token"}

    renewed = client.post(path, headers=headers)
    assert renewed.status_code == 200, renewed.text
    assert renewed.json()["lease"]["claimed_by"] == "browser-worker"

    authenticated["device_id"] = "different-worker"
    denied = client.post(path, headers=headers)
    assert denied.status_code == 422, denied.text

    authenticated.update({
        "device_id": "browser-worker",
        "user_id": "different-account",
    })
    denied_account = client.post(path, headers=headers)
    assert denied_account.status_code == 403, denied_account.text


def test_available_queue_hides_stale_non_idempotent_actions(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "stale-action-queue.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    admin = {"Authorization": "Bearer admin-secret"}
    pairing = client.post(
        "/agent/devices/pairing",
        headers=admin,
        json={"platform": "desktop", "label": "Windows PC"},
    ).json()["pairing"]
    desktop = client.post(
        "/agent/devices/pair",
        json={
            "pairing_code": pairing["pairing_code"],
            "capabilities": ["device.ui.click_named_element"],
        },
    ).json()["device"]
    task = agent_api.runtime.create_task(
        "Click the purchase button",
        [{
            "step_id": "purchase-click",
            "capability": "device.ui.click_named_element",
            "target_platform": "desktop",
            "title": "Click purchase",
            "arguments": {"label": "Purchase"},
        }],
    )
    headers = {"Authorization": f"Bearer {desktop['device_token']}"}
    claimed = client.post(f"/agent/tasks/{task['task_id']}/claim", headers=headers)
    assert claimed.status_code == 200
    with sqlite3.connect(db_path) as db:
        db.execute(
            "UPDATE agent_steps SET claimed_at = ? WHERE task_id = ? AND step_id = ?",
            ("2000-01-01T00:00:00+00:00", task["task_id"], "purchase-click"),
        )

    available = client.get("/agent/tasks/available", headers=headers)
    assert available.status_code == 200
    assert available.json()["tasks"] == []


def test_device_queue_does_not_skip_an_earlier_step_for_another_platform(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "ordered-device-queue.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    admin = {"Authorization": "Bearer admin-secret"}
    pairing = client.post(
        "/agent/devices/pairing",
        headers=admin,
        json={"platform": "browser", "label": "Chrome"},
    ).json()["pairing"]
    browser = client.post(
        "/agent/devices/pair",
        json={"pairing_code": pairing["pairing_code"], "capabilities": ["browser.search_products"]},
    ).json()["device"]
    task = agent_api.runtime.create_task(
        goal="First inspect phone, then search products",
        steps=[
            {"step_id": "phone-first", "capability": "phone.contacts.read",
             "target_platform": "android", "title": "Read the selected contact",
             "arguments": {"name": "Alex"}},
            {"step_id": "browser-second", "capability": "browser.search_products",
             "target_platform": "browser", "title": "Search products",
             "arguments": {"query": "body spray"}},
        ],
    )
    browser_headers = {"Authorization": f"Bearer {browser['device_token']}"}

    response = client.get("/agent/tasks/available", headers=browser_headers)
    assert response.status_code == 200
    assert response.json()["tasks"] == []
    # Even a direct claim request cannot skip the earlier phone step.
    claim = client.post(f"/agent/tasks/{task['task_id']}/claim", headers=browser_headers)
    assert claim.status_code == 200
    assert claim.json()["step"] is None


def test_paired_phone_can_request_only_low_risk_device_tasks(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "phone-task-request.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    admin = {"Authorization": "Bearer admin-secret"}
    pairing = client.post(
        "/agent/devices/pairing",
        headers=admin,
        json={"platform": "android", "label": "VOSI phone"},
    ).json()["pairing"]
    phone = client.post(
        "/agent/devices/pair",
        json={
            "pairing_code": pairing["pairing_code"],
            "capabilities": ["agent.task.request", "device.volume.set"],
        },
    ).json()["device"]
    phone_headers = {"Authorization": f"Bearer {phone['device_token']}"}

    accepted = client.post(
        "/agent/tasks/request",
        headers=phone_headers,
        json={
            "goal": "Set phone volume",
            "idempotency_key": "phone-request-001",
            "steps": [{
                "step_id": "set-volume",
                "capability": "device.volume.set",
                "target_platform": "android",
                "title": "Set phone volume",
                "arguments": {"volume": 45},
            }],
        },
    )
    assert accepted.status_code == 200
    assert accepted.json()["task"]["origin_device_id"] == phone["device_id"]

    unsupported = client.post(
        "/agent/tasks/request",
        headers=phone_headers,
        json={
            "goal": "Set PC volume",
            "steps": [{
                "step_id": "volume",
                "capability": "device.volume.set",
                "target_platform": "desktop",
                "title": "Set PC volume",
                "arguments": {"volume": 50},
            }],
        },
    )
    assert unsupported.status_code == 403

    blocked = client.post(
        "/agent/tasks/request",
        headers=phone_headers,
        json={
            "goal": "Call a contact",
            "steps": [{
                "step_id": "call",
                "capability": "phone.call",
                "target_platform": "android",
                "title": "Call contact",
                "arguments": {"number": "+10000000000"},
            }],
        },
    )
    assert blocked.status_code == 403


def test_phone_without_task_request_capability_cannot_create_tasks(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "phone-task-request-denied.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    admin = {"Authorization": "Bearer admin-secret"}
    pairing = client.post(
        "/agent/devices/pairing",
        headers=admin,
        json={"platform": "android", "label": "Limited phone"},
    ).json()["pairing"]
    phone = client.post(
        "/agent/devices/pair",
        json={"pairing_code": pairing["pairing_code"], "capabilities": ["phone.contacts.read"]},
    ).json()["device"]

    response = client.post(
        "/agent/tasks/request",
        headers={"Authorization": f"Bearer {phone['device_token']}"},
        json={
            "goal": "Search Flipkart",
            "steps": [{
                "step_id": "search",
                "capability": "browser.search_products",
                "target_platform": "browser",
                "title": "Search",
                "arguments": {"query": "headphones"},
            }],
        },
    )
    assert response.status_code == 403


def test_phone_can_request_supported_android_tasks_and_read_its_task_updates(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "phone-android-tasks.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    admin = {"Authorization": "Bearer admin-secret"}
    pairing = client.post(
        "/agent/devices/pairing",
        headers=admin,
        json={"platform": "android", "label": "VOSI phone"},
    ).json()["pairing"]
    private_key = ec.generate_private_key(ec.SECP256R1())
    private_key_pem = private_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")
    public_key_pem = private_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    phone = client.post(
        "/agent/devices/pair",
        json={
            "pairing_code": pairing["pairing_code"],
            "capabilities": ["agent.task.request", "device.volume.set", "device.alarm.create"],
            "public_key_pem": public_key_pem,
        },
    ).json()["device"]
    headers = {"Authorization": f"Bearer {phone['device_token']}"}

    accepted = client.post(
        "/agent/tasks/request",
        headers=headers,
        json={
            "goal": "Set phone volume to 70 percent",
            "steps": [{
                "step_id": "phone-volume",
                "capability": "device.volume.set",
                "target_platform": "android",
                "title": "Set phone media volume",
                "arguments": {"volume": 70},
            }],
        },
    )
    assert accepted.status_code == 200
    task_id = accepted.json()["task"]["task_id"]
    updates = client.get("/agent/tasks/updates", headers=headers)
    assert updates.status_code == 200
    assert updates.json()["updates"][0]["task_id"] == task_id
    assert updates.json()["updates"][0]["state"] == "planned"

    claim = client.post(f"/agent/tasks/{task_id}/claim", headers=headers)
    assert claim.status_code == 200
    assert claim.json()["step"]["capability"] == "device.volume.set"
    claimed_step = claim.json()["step"]
    issued_at = int(time.time())
    receipt_payload = {
        "version": 1, "receipt_id": uuid.uuid4().hex,
        "account_id": claimed_step["receipt_context"]["account_id"],
        "device_id": phone["device_id"], "task_id": task_id,
        "step_id": claimed_step["step_id"], "capability": claimed_step["capability"],
        "args_sha256": arguments_sha256(claimed_step["arguments"]),
        "success": True, "verified": True,
        "issued_at": issued_at, "expires_at": issued_at + 120,
        "evidence": {"confirmation": "Phone volume set to 70%."},
    }
    signed_receipt = sign_receipt(receipt_payload, private_key_pem)
    result = client.post(
        f"/agent/tasks/{task_id}/steps/phone-volume/result",
        headers=headers,
        json={
            "success": True,
            "verified": True,
            "receipt": signed_receipt,
        },
    )
    assert result.status_code == 200
    updates = client.get("/agent/tasks/updates", headers=headers).json()["updates"]
    assert updates[0]["state"] == "completed"
    assert updates[0]["steps"][0]["receipt"]["evidence"]["confirmation"] == "Phone volume set to 70%."


def test_phone_task_updates_are_scoped_to_the_requesting_device(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "phone-updates-scope.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    admin = {"Authorization": "Bearer admin-secret"}

    def pair(label):
        pairing = client.post(
            "/agent/devices/pairing",
            headers=admin,
            json={"platform": "android", "label": label},
        ).json()["pairing"]
        return client.post(
            "/agent/devices/pair",
            json={"pairing_code": pairing["pairing_code"], "capabilities": ["agent.task.request"]},
        ).json()["device"]

    phone_a = pair("Phone A")
    phone_b = pair("Phone B")
    client.post(
        "/agent/tasks/request",
        headers={"Authorization": f"Bearer {phone_a['device_token']}"},
        json={
            "goal": "Search products",
            "steps": [{
                "step_id": "search",
                "capability": "browser.search_products",
                "target_platform": "browser",
                "title": "Search products",
                "arguments": {"query": "headphones"},
            }],
        },
    )
    updates_b = client.get(
        "/agent/tasks/updates",
        headers={"Authorization": f"Bearer {phone_b['device_token']}"},
    )
    assert updates_b.status_code == 200
    assert updates_b.json()["updates"] == []


def test_phone_can_request_supported_windows_volume_and_timer_actions(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "phone-windows-controls.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    pairing = client.post(
        "/agent/devices/pairing",
        headers={"Authorization": "Bearer admin-secret"},
        json={"platform": "android", "label": "VOSI phone"},
    ).json()["pairing"]
    phone = client.post(
        "/agent/devices/pair",
        json={"pairing_code": pairing["pairing_code"], "capabilities": ["agent.task.request"]},
    ).json()["device"]
    headers = {"Authorization": f"Bearer {phone['device_token']}"}

    for capability, arguments in [
        ("device.volume.action", {"action": "mute"}),
        ("device.timer.create", {"seconds": 1200}),
    ]:
        response = client.post(
            "/agent/tasks/request",
            headers=headers,
            json={
                "goal": f"Run {capability}",
                "steps": [{
                    "step_id": capability.replace(".", "-"),
                    "capability": capability,
                    "target_platform": "desktop",
                    "title": f"Run {capability}",
                    "arguments": arguments,
                }],
            },
        )
        assert response.status_code == 200



def test_phone_windows_shutdown_requires_desktop_confirmation(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "windows-power-approval.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    admin = {"Authorization": "Bearer admin-secret"}

    def pair(platform, label, capabilities):
        pairing = client.post("/agent/devices/pairing", headers=admin, json={"platform": platform, "label": label}).json()["pairing"]
        return client.post("/agent/devices/pair", json={"pairing_code": pairing["pairing_code"], "capabilities": capabilities}).json()["device"]

    phone = pair("android", "VOSI phone", ["agent.task.request"])
    desktop = pair("desktop", "VOSI PC", ["device.pc.shutdown", "device.pc.restart"])
    phone_headers = {"Authorization": f"Bearer {phone['device_token']}"}
    desktop_headers = {"Authorization": f"Bearer {desktop['device_token']}"}
    response = client.post("/agent/tasks/request", headers=phone_headers, json={"goal": "Shut down my PC", "steps": [{
        "step_id": "shutdown", "capability": "device.pc.shutdown", "target_platform": "desktop",
        "title": "Shut down Windows after confirmation", "arguments": {},
    }]})
    assert response.status_code == 200
    task = response.json()["task"]
    assert task["state"] == "awaiting_approval"
    assert client.get("/agent/tasks/approvals", headers=desktop_headers).json()["approvals"][0]["task_id"] == task["task_id"]
    assert client.post(f"/agent/tasks/{task['task_id']}/steps/shutdown/approve-device", headers=phone_headers).status_code == 403
    approved = client.post(f"/agent/tasks/{task['task_id']}/steps/shutdown/approve-device", headers=desktop_headers)
    assert approved.status_code == 200
    assert approved.json()["task"]["state"] == "ready"
    claim = client.post(f"/agent/tasks/{task['task_id']}/claim", headers=desktop_headers)
    assert claim.status_code == 200 and claim.json()["step"]["capability"] == "device.pc.shutdown"


def test_desktop_can_reject_windows_power_request(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "windows-power-reject.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    admin = {"Authorization": "Bearer admin-secret"}
    pairing = client.post("/agent/devices/pairing", headers=admin, json={"platform": "android", "label": "Phone"}).json()["pairing"]
    phone = client.post("/agent/devices/pair", json={"pairing_code": pairing["pairing_code"], "capabilities": ["agent.task.request"]}).json()["device"]
    dp = client.post("/agent/devices/pairing", headers=admin, json={"platform": "desktop", "label": "PC"}).json()["pairing"]
    desktop = client.post("/agent/devices/pair", json={"pairing_code": dp["pairing_code"], "capabilities": ["device.pc.shutdown"]}).json()["device"]
    response = client.post("/agent/tasks/request", headers={"Authorization": f"Bearer {phone['device_token']}"}, json={"goal": "Shutdown", "steps": [{
        "step_id": "shutdown", "capability": "device.pc.shutdown", "target_platform": "desktop", "title": "Shutdown PC", "arguments": {},
    }]})
    task_id = response.json()["task"]["task_id"]
    rejected = client.post(f"/agent/tasks/{task_id}/steps/shutdown/reject-device", headers={"Authorization": f"Bearer {desktop['device_token']}"})
    assert rejected.status_code == 200 and rejected.json()["task"]["state"] == "cancelled"


def test_phone_cannot_request_other_high_risk_capabilities(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "high-risk-blocked.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    pairing = client.post("/agent/devices/pairing", headers={"Authorization": "Bearer admin-secret"}, json={"platform": "android", "label": "Phone"}).json()["pairing"]
    phone = client.post("/agent/devices/pair", json={"pairing_code": pairing["pairing_code"], "capabilities": ["agent.task.request"]}).json()["device"]
    response = client.post("/agent/tasks/request", headers={"Authorization": f"Bearer {phone['device_token']}"}, json={"goal": "Send email", "steps": [{
        "step_id": "email", "capability": "email.send", "target_platform": "desktop", "title": "Send email", "arguments": {},
    }]})
    assert response.status_code == 403



def test_phone_cannot_request_unintegrated_browser_interaction_tasks(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "browser-actions.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    pairing = client.post("/agent/devices/pairing", headers={"Authorization": "Bearer admin-secret"}, json={
        "platform": "android", "label": "Phone",
    }).json()["pairing"]
    phone = client.post("/agent/devices/pair", json={
        "pairing_code": pairing["pairing_code"], "capabilities": ["agent.task.request"],
    }).json()["device"]
    headers = {"Authorization": f"Bearer {phone['device_token']}"}
    for capability, arguments in [
        ("browser.open_tab", {"url": "https://www.google.com"}),
        ("browser.read_visible_page", {}),
    ]:
        response = client.post("/agent/tasks/request", headers=headers, json={
            "goal": f"Run {capability}",
            "steps": [{
                "step_id": capability.replace(".", "-"), "capability": capability,
                "target_platform": "browser", "title": f"Run {capability}", "arguments": arguments,
            }],
        })
        assert response.status_code == 403


def test_browser_research_requires_linked_origin_and_is_account_scoped(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_MULTI_TENANT", "true")
    agent_api.runtime = AgentRuntime(tmp_path / "account-bound-browser.sqlite3")
    client = make_client()
    device = {
        "device_id": "paired-phone-account-a",
        "user_id": "account-a",
        "platform": "android",
        "capabilities": ["agent.task.request"],
    }
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: dict(device))
    response = client.post("/agent/tasks/request", headers={"Authorization": "Bearer phone-a"}, json={
        "goal": "Research public products",
        "steps": [{
            "step_id": "search-products",
            "capability": "browser.search_products",
            "target_platform": "browser",
            "title": "Search public listings",
            "arguments": {"query": "wireless headphones"},
        }],
    })
    assert response.status_code == 200
    task = response.json()["task"]
    assert task["owner_user_id"] == "account-a"
    assert task["origin_device_id"] == "paired-phone-account-a"

    # The account-B device cannot see account-A's browser task in its queue.
    device.update(device_id="paired-phone-account-b", user_id="account-b")
    available = client.get("/agent/tasks/available", headers={"Authorization": "Bearer phone-b"})
    assert available.status_code == 200
    assert available.json()["tasks"] == []


def test_unlinked_device_cannot_create_browser_research_task(monkeypatch, tmp_path):
    agent_api.runtime = AgentRuntime(tmp_path / "unlinked-browser.sqlite3")
    client = make_client()
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: {
        "device_id": "unlinked-phone", "user_id": None, "platform": "android",
        "capabilities": ["agent.task.request"],
    })
    response = client.post("/agent/tasks/request", headers={"Authorization": "Bearer phone"}, json={
        "goal": "Research public products",
        "steps": [{
            "step_id": "search-products", "capability": "browser.search_products",
            "target_platform": "browser", "title": "Search public listings",
            "arguments": {"query": "wireless headphones"},
        }],
    })
    assert response.status_code == 403


def test_phone_browser_open_tab_rejects_non_https_and_embedded_credentials(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "browser-url-validation.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    pairing = client.post("/agent/devices/pairing", headers={"Authorization": "Bearer admin-secret"}, json={
        "platform": "android", "label": "Phone",
    }).json()["pairing"]
    phone = client.post("/agent/devices/pair", json={
        "pairing_code": pairing["pairing_code"], "capabilities": ["agent.task.request"],
    }).json()["device"]
    headers = {"Authorization": f"Bearer {phone['device_token']}"}
    for url in ["http://example.com", "javascript:alert(1)", "https://user:pass@example.com"]:
        response = client.post("/agent/tasks/request", headers=headers, json={
            "goal": "Open a website",
            "steps": [{
                "step_id": "open-site", "capability": "browser.open_tab", "target_platform": "browser",
                "title": "Open site", "arguments": {"url": url},
            }],
        })
        assert response.status_code == 403


def test_device_queue_exposes_claims_abandoned_by_a_crashed_worker(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "stale-device-queue.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    admin = {"Authorization": "Bearer admin-secret"}
    pairing = client.post("/agent/devices/pairing", headers=admin, json={
        "platform": "android", "label": "VOSI phone",
    }).json()["pairing"]
    phone = client.post("/agent/devices/pair", json={
        "pairing_code": pairing["pairing_code"], "capabilities": ["device.volume.set"],
    }).json()["device"]
    headers = {"Authorization": f"Bearer {phone['device_token']}"}
    task = client.post("/agent/tasks", headers=admin, json={
        "goal": "Set phone volume", "origin_device_id": phone["device_id"],
        "steps": [{
            "step_id": "volume", "capability": "device.volume.set", "target_platform": "android",
            "title": "Set phone volume", "arguments": {"volume": 40},
        }],
    }).json()["task"]
    claim = client.post(f"/agent/tasks/{task['task_id']}/claim", headers=headers)
    assert claim.json()["step"]["state"] == "running"

    with sqlite3.connect(db_path) as db:
        db.execute(
            "UPDATE agent_steps SET claimed_at = ? WHERE task_id = ? AND step_id = ?",
            ("2000-01-01T00:00:00+00:00", task["task_id"], "volume"),
        )

    available = client.get("/agent/tasks/available", headers=headers)
    assert available.status_code == 200
    assert available.json()["tasks"][0]["task_id"] == task["task_id"]
    recovered = client.post(f"/agent/tasks/{task['task_id']}/claim", headers=headers)
    assert recovered.status_code == 200
    assert recovered.json()["step"]["claimed_by"] == phone["device_id"]


def test_device_result_api_accepts_bounded_retry_hint(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "retry-api.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    admin = {"Authorization": "Bearer admin-secret"}
    pairing = client.post("/agent/devices/pairing", headers=admin, json={
        "platform": "android", "label": "VOSI phone",
    }).json()["pairing"]
    phone = client.post("/agent/devices/pair", json={
        "pairing_code": pairing["pairing_code"], "capabilities": ["device.volume.set"],
    }).json()["device"]
    device_headers = {"Authorization": f"Bearer {phone['device_token']}"}
    task = client.post("/agent/tasks", headers=admin, json={
        "goal": "Set phone volume",
        "origin_device_id": phone["device_id"],
        "steps": [{
            "step_id": "volume", "capability": "device.volume.set",
            "target_platform": "android", "title": "Set volume",
            "arguments": {"volume": 40},
        }],
    }).json()["task"]
    assert client.post(f"/agent/tasks/{task['task_id']}/claim", headers=device_headers).status_code == 200
    response = client.post(
        f"/agent/tasks/{task['task_id']}/steps/volume/result",
        headers=device_headers,
        json={"success": False, "verified": False, "receipt": {"error_code": "device_busy"}, "error": "Temporary service error.", "retryable": True},
    )
    assert response.status_code == 200
    assert response.json()["task"]["state"] == "ready"
    assert response.json()["task"]["steps"][0]["attempt_count"] == 1

def test_desktop_text_entry_task_is_bounded_and_local_approval_gated(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "desktop-text-entry.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    admin = {"Authorization": "Bearer admin-secret"}

    def pair(platform, label, capabilities):
        pairing = client.post("/agent/devices/pairing", headers=admin, json={
            "platform": platform, "label": label,
        }).json()["pairing"]
        return client.post("/agent/devices/pair", json={
            "pairing_code": pairing["pairing_code"], "capabilities": capabilities,
        }).json()["device"]

    phone = pair("android", "Phone", ["agent.task.request"])
    pair("desktop", "PC", ["device.keyboard.type_text"])
    phone_headers = {"Authorization": f"Bearer {phone['device_token']}"}
    response = client.post("/agent/tasks/request", headers=phone_headers, json={
        "goal": "Type a short note into the active app",
        "steps": [{
            "step_id": "type-note",
            "capability": "device.keyboard.type_text",
            "target_platform": "desktop",
            "title": "Type the approved note",
            "arguments": {"text": "Hello from CHERRY AI"},
        }],
    })
    assert response.status_code == 200
    task = response.json()["task"]
    assert task["steps"][0]["capability"] == "device.keyboard.type_text"
    assert task["state"] == "awaiting_approval"

    invalid = client.post("/agent/tasks/request", headers=phone_headers, json={
        "goal": "Type invalid text",
        "steps": [{
            "step_id": "invalid-text",
            "capability": "device.keyboard.type_text",
            "target_platform": "desktop",
            "title": "Invalid text",
            "arguments": {"text": "bad" + chr(10) + "input"},
        }],
    })
    assert invalid.status_code == 422

def test_desktop_shortcut_tasks_are_allow_listed_and_local_approval_gated(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "desktop-shortcut.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    admin = {"Authorization": "Bearer admin-secret"}

    def pair(platform, label, capabilities):
        pairing = client.post("/agent/devices/pairing", headers=admin, json={
            "platform": platform, "label": label,
        }).json()["pairing"]
        return client.post("/agent/devices/pair", json={
            "pairing_code": pairing["pairing_code"], "capabilities": capabilities,
        }).json()["device"]

    phone = pair("android", "Phone", ["agent.task.request"])
    pair("desktop", "PC", ["device.keyboard.shortcut"])
    phone_headers = {"Authorization": f"Bearer {phone['device_token']}"}
    accepted = client.post("/agent/tasks/request", headers=phone_headers, json={
        "goal": "Save the current document",
        "steps": [{
            "step_id": "save",
            "capability": "device.keyboard.shortcut",
            "target_platform": "desktop",
            "title": "Save using shortcut",
            "arguments": {"shortcut": "CTRL+S"},
        }],
    })
    assert accepted.status_code == 200
    assert accepted.json()["task"]["state"] == "awaiting_approval"

    rejected = client.post("/agent/tasks/request", headers=phone_headers, json={
        "goal": "Try an unsupported shortcut",
        "steps": [{
            "step_id": "unsafe",
            "capability": "device.keyboard.shortcut",
            "target_platform": "desktop",
            "title": "Unsupported shortcut",
            "arguments": {"shortcut": "CTRL+ALT+DELETE"},
        }],
    })
    assert rejected.status_code == 422

def test_desktop_foreground_wait_is_allowlisted_and_bounded(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "desktop-focus.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    admin = {"Authorization": "Bearer admin-secret"}

    def pair(platform, label, capabilities):
        pairing = client.post("/agent/devices/pairing", headers=admin, json={
            "platform": platform, "label": label,
        }).json()["pairing"]
        return client.post("/agent/devices/pair", json={
            "pairing_code": pairing["pairing_code"], "capabilities": capabilities,
        }).json()["device"]

    phone = pair("android", "Phone", ["agent.task.request"])
    pair("desktop", "PC", ["device.app.wait_foreground"])
    headers = {"Authorization": "Bearer " + phone["device_token"]}

    accepted = client.post("/agent/tasks/request", headers=headers, json={
        "goal": "Wait for Notepad",
        "steps": [{
            "step_id": "wait-notepad", "capability": "device.app.wait_foreground",
            "target_platform": "desktop", "title": "Confirm Notepad is focused",
            "arguments": {"app": "notepad", "timeout_seconds": 10},
        }],
    })
    assert accepted.status_code == 200
    assert accepted.json()["task"]["steps"][0]["arguments"] == {"app": "notepad", "timeout_seconds": 10}

    invalid = client.post("/agent/tasks/request", headers=headers, json={
        "goal": "Wait for arbitrary app",
        "steps": [{
            "step_id": "wait-chrome", "capability": "device.app.wait_foreground",
            "target_platform": "desktop", "title": "Wait for unsupported app",
            "arguments": {"app": "chrome", "timeout_seconds": 10},
        }],
    })
    assert invalid.status_code == 422


def test_explorer_folder_request_rejects_arbitrary_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "explorer-folders.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    admin = {"Authorization": "Bearer admin-secret"}

    def pair(platform, label, capabilities):
        pairing = client.post("/agent/devices/pairing", headers=admin, json={
            "platform": platform, "label": label,
        }).json()["pairing"]
        return client.post("/agent/devices/pair", json={
            "pairing_code": pairing["pairing_code"], "capabilities": capabilities,
        }).json()["device"]

    phone = pair("android", "Phone", ["agent.task.request"])
    pair("desktop", "PC", ["device.explorer.open_known_folder"])
    headers = {"Authorization": "Bearer " + phone["device_token"]}

    accepted = client.post("/agent/tasks/request", headers=headers, json={
        "goal": "Open Downloads",
        "steps": [{
            "step_id": "downloads", "capability": "device.explorer.open_known_folder",
            "target_platform": "desktop", "title": "Open Downloads folder",
            "arguments": {"folder": "downloads"},
        }],
    })
    assert accepted.status_code == 200

    rejected = client.post("/agent/tasks/request", headers=headers, json={
        "goal": "Open arbitrary path",
        "steps": [{
            "step_id": "arbitrary", "capability": "device.explorer.open_known_folder",
            "target_platform": "desktop", "title": "Open arbitrary path",
            "arguments": {"folder": "C:\\Users\\Public"},
        }],
    })
    assert rejected.status_code == 422


def test_desktop_mouse_tasks_are_bounded_and_approval_gated(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "desktop-mouse.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    admin = {"Authorization": "Bearer admin-secret"}

    def pair(platform, label, capabilities):
        pairing = client.post("/agent/devices/pairing", headers=admin, json={
            "platform": platform, "label": label,
        }).json()["pairing"]
        return client.post("/agent/devices/pair", json={
            "pairing_code": pairing["pairing_code"], "capabilities": capabilities,
        }).json()["device"]

    phone = pair("android", "Phone", ["agent.task.request"])
    pair("desktop", "PC", ["device.mouse.click", "device.mouse.scroll"])
    phone_headers = {"Authorization": f"Bearer {phone['device_token']}"}

    click = client.post("/agent/tasks/request", headers=phone_headers, json={
        "goal": "Click a UI control",
        "steps": [{
            "step_id": "inspect-click-target",
            "capability": "screen.inspect_context",
            "target_platform": "desktop",
            "title": "Inspect the current foreground window",
            "arguments": {},
        }, {
            "step_id": "click-one",
            "depends_on": ["inspect-click-target"],
            "capability": "device.mouse.click",
            "target_platform": "desktop",
            "title": "Click the requested screen point",
            "arguments": {"x": 640, "y": 360, "observation_session_id": "latest", "window_identity": "latest", "coordinate_space": "absolute_screen_pixels"},
        }],
    })
    assert click.status_code == 200
    assert click.json()["task"]["state"] == "awaiting_approval"

    ungrounded_click = client.post("/agent/tasks/request", headers=phone_headers, json={
        "goal": "Reject ungrounded click",
        "steps": [{
            "step_id": "click-ungrounded",
            "capability": "device.mouse.click",
            "target_platform": "desktop",
            "title": "Click without observation binding",
            "arguments": {"x": 640, "y": 360, "button": "left"},
        }],
    })
    assert ungrounded_click.status_code == 422

    scroll = client.post("/agent/tasks/request", headers=phone_headers, json={
        "goal": "Scroll the current app",
        "steps": [{
            "step_id": "inspect-scroll-target",
            "capability": "screen.inspect_context",
            "target_platform": "desktop",
            "title": "Inspect the current foreground window",
            "arguments": {},
        }, {
            "step_id": "scroll-down",
            "depends_on": ["inspect-scroll-target"],
            "capability": "device.mouse.scroll",
            "target_platform": "desktop",
            "title": "Scroll down",
            "arguments": {"x": 640, "y": 360, "delta": -240, "observation_session_id": "a" * 32, "window_identity": "b" * 24, "coordinate_space": "absolute_screen_pixels"},
        }],
    })
    assert scroll.status_code == 200
    assert scroll.json()["task"]["state"] == "awaiting_approval"

    invalid_click = client.post("/agent/tasks/request", headers=phone_headers, json={
        "goal": "Click outside bounds",
        "steps": [{
            "step_id": "click-outside",
            "capability": "device.mouse.click",
            "target_platform": "desktop",
            "title": "Invalid click",
            "arguments": {"x": -1, "y": 999999, "observation_session_id": "a" * 32, "window_identity": "b" * 24, "coordinate_space": "absolute_screen_pixels"},
        }],
    })
    assert invalid_click.status_code == 422

    invalid_scroll = client.post("/agent/tasks/request", headers=phone_headers, json={
        "goal": "Scroll too far",
        "steps": [{
            "step_id": "scroll-too-far",
            "capability": "device.mouse.scroll",
            "target_platform": "desktop",
            "title": "Invalid scroll",
            "arguments": {"x": 640, "y": 360, "delta": -1320, "observation_session_id": "a" * 32, "window_identity": "b" * 24, "coordinate_space": "absolute_screen_pixels"},
        }],
    })
    assert invalid_scroll.status_code == 422

def test_phone_can_request_full_grounded_desktop_screen_workflow(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "grounded-screen-workflow.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    pairing = client.post(
        "/agent/devices/pairing",
        headers={"Authorization": "Bearer admin-secret"},
        json={"platform": "android", "label": "CHERRY AI origin phone"},
    ).json()["pairing"]
    phone = client.post(
        "/agent/devices/pair",
        json={"pairing_code": pairing["pairing_code"], "capabilities": ["agent.task.request"]},
    ).json()["device"]
    headers = {"Authorization": f"Bearer {phone['device_token']}"}

    supported = [
        ("screen.inspect_context", {}),
        ("screen.verify_text", {"expected_text": "Settings", "minimum_confidence": 70}),
        ("screen.verify_control", {"expected_name": "Save", "control_type": "Button"}),
        ("screen.verify_change", {"minimum_change_score": 10}),
        ("device.ui.click_named_element", {"name": "Open menu", "control_type": "Button"}),
    ]
    for index, (capability, arguments) in enumerate(supported):
        response = client.post(
            "/agent/tasks/request",
            headers=headers,
            json={
                "goal": f"Grounded screen workflow capability {index}",
                "idempotency_key": f"grounded-screen-{index}",
                "steps": [{
                    "step_id": f"screen-step-{index}",
                    "capability": capability,
                    "target_platform": "desktop",
                    "title": f"Run {capability}",
                    "arguments": arguments,
                }],
            },
        )
        assert response.status_code == 200, (capability, response.text)
        assert response.json()["task"]["steps"][0]["capability"] == capability

    invalid_cases = [
        ("screen.verify_text", {"expected_text": "Settings", "minimum_confidence": 101}, 422),
        ("screen.verify_control", {"expected_name": "Save", "control_type": "Text"}, 422),
        ("screen.verify_control", {"expected_name": "Save", "control_type": ["Button"]}, 422),
        ("screen.verify_change", {"minimum_change_score": 101}, 422),
        ("device.ui.click_named_element", {"name": "Open menu", "control_type": ["Button"]}, 422),
        ("device.ui.click_named_element", {"name": "Delete account", "control_type": "Button"}, 403),
    ]
    for index, (capability, arguments, expected_status) in enumerate(invalid_cases):
        response = client.post(
            "/agent/tasks/request",
            headers=headers,
            json={
                "goal": f"Reject unsafe screen capability {index}",
                "idempotency_key": f"reject-screen-{index}",
                "steps": [{
                    "step_id": f"unsafe-screen-step-{index}",
                    "capability": capability,
                    "target_platform": "desktop",
                    "title": f"Reject {capability}",
                    "arguments": arguments,
                }],
            },
        )
        assert response.status_code == expected_status, (capability, response.text)

def test_unowned_phone_origin_task_can_be_verified_by_desktop_holding_claim(monkeypatch, tmp_path):
    runtime = AgentRuntime(tmp_path / "cross-device-verification.sqlite3")
    agent_api.runtime = runtime
    task = runtime.create_task(
        "Open a menu and verify the resulting screen",
        origin_device_id="phone-origin",
        steps=[{
            "step_id": "click-menu",
            "capability": "device.ui.click_named_element",
            "target_platform": "desktop",
            "title": "Open menu",
            "arguments": {"name": "Open menu", "control_type": "Button"},
            "verification_required": True,
            "expected_outcome": "text:Settings",
        }],
    )
    runtime.approve_step(task["task_id"], "click-menu")
    runtime.claim_next_step(
        task["task_id"], "desktop-worker", "desktop",
        {"device.ui.click_named_element", "screen.verify_text"},
    )
    runtime.record_step_result(
        task["task_id"], "click-menu", "desktop-worker",
        True, True, {"execution": "Native click was delivered."},
    )
    monkeypatch.setattr(
        agent_api, "_authorize_device",
        lambda authorization: {
            "device_id": "desktop-worker", "user_id": None,
            "capabilities": ["screen.verify_text"],
        },
    )

    response = client.post(
        f"/agent/tasks/{task['task_id']}/steps/click-menu/verify",
        headers={"Authorization": "Bearer paired-desktop-token"},
        json={
            "method": "screen.verify_text",
            "evidence": "Fresh OCR confirmed the expected phrase.",
            "observed_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["task"]["state"] == "completed"

def test_origin_device_manual_confirmation_route_unblocks_verified_step(monkeypatch, tmp_path):
    runtime = AgentRuntime(tmp_path / "manual-owner-confirmation.sqlite3")
    agent_api.runtime = runtime
    task = runtime.create_task(
        "Open menu and confirm visible result",
        origin_device_id="phone-origin",
        steps=[{
            "step_id": "click-menu",
            "capability": "device.ui.click_named_element",
            "target_platform": "desktop",
            "title": "Open menu",
            "arguments": {"name": "Open menu", "control_type": "Button"},
            "verification_required": True,
            "expected_outcome": "text:Settings",
        }],
    )
    runtime.approve_step(task["task_id"], "click-menu")
    runtime.claim_next_step(task["task_id"], "desktop-worker", "desktop", {"device.ui.click_named_element"})
    runtime.record_step_result(task["task_id"], "click-menu", "desktop-worker", True, True, {"execution": "Delivered"})

    monkeypatch.setattr(
        agent_api, "_authorize_device",
        lambda authorization: {"device_id": "phone-origin", "user_id": None, "capabilities": []},
    )
    client = make_client()
    updates = client.get(
        "/agent/tasks/updates",
        headers={"Authorization": "Bearer phone-origin-token"},
    )
    visible_task = next(item for item in updates.json()["updates"] if item["task_id"] == task["task_id"])
    assert visible_task["waiting_for_verification"] is True
    assert visible_task["can_owner_confirm"] is True
    assert visible_task["current_step"]["step_id"] == "click-menu"
    assert visible_task["steps"][0]["expected_outcome"] == "text:Settings"

    response = client.post(
        f"/agent/tasks/{task['task_id']}/steps/click-menu/verify",
        headers={"Authorization": "Bearer phone-origin-token"},
        json={
            "method": "owner.manual_confirmation",
            "evidence": "I visually confirmed the expected outcome.",
            "observed_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["task"]["state"] == "completed"


def test_account_owner_manual_confirmation_is_scoped_to_same_account(monkeypatch, tmp_path):
    runtime = AgentRuntime(tmp_path / "account-owner-confirmation.sqlite3")
    agent_api.runtime = runtime
    task = runtime.create_task(
        "Open settings and confirm the visible result",
        origin_device_id="desktop-origin",
        owner_user_id="account-owner-1",
        steps=[{
            "step_id": "open-settings",
            "capability": "device.ui.click_named_element",
            "target_platform": "desktop",
            "title": "Open settings",
            "arguments": {"name": "Settings", "control_type": "Button"},
            "verification_required": True,
            "expected_outcome": "text:Settings",
        }],
    )
    runtime.approve_step(task["task_id"], "open-settings")
    runtime.claim_next_step(task["task_id"], "desktop-worker", "desktop", {"device.ui.click_named_element"})
    runtime.record_step_result(task["task_id"], "open-settings", "desktop-worker", True, True, {"execution": "Delivered"})

    authenticated = {"device_id": "phone-owner", "user_id": "account-owner-1", "capabilities": []}
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: authenticated)
    client = make_client()
    payload = {
        "method": "owner.manual_confirmation",
        "evidence": "I visually confirmed the expected outcome.",
        "observed_at": datetime.now(timezone.utc).isoformat(),
    }

    authenticated.update({"device_id": "other-account-phone", "user_id": "account-owner-2"})
    denied = client.post(
        f"/agent/tasks/{task['task_id']}/steps/open-settings/verify",
        headers={"Authorization": "Bearer other-account-token"},
        json=payload,
    )
    assert denied.status_code == 403

    authenticated.update({"device_id": "phone-owner", "user_id": "account-owner-1"})
    accepted = client.post(
        f"/agent/tasks/{task['task_id']}/steps/open-settings/verify",
        headers={"Authorization": "Bearer owner-phone-token"},
        json=payload,
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["task"]["state"] == "completed"

def test_manual_confirmation_requires_exact_owner_statement_and_pending_result(monkeypatch, tmp_path):
    runtime = AgentRuntime(tmp_path / "manual-confirmation-contract.sqlite3")
    agent_api.runtime = runtime
    task = runtime.create_task(
        "Open settings and verify the result",
        origin_device_id="phone-origin",
        steps=[{
            "step_id": "open-settings",
            "capability": "device.ui.click_named_element",
            "target_platform": "desktop",
            "title": "Open settings",
            "arguments": {"name": "Settings", "control_type": "Button"},
            "verification_required": True,
            "expected_outcome": "text:Settings",
        }],
    )
    runtime.approve_step(task["task_id"], "open-settings")
    runtime.claim_next_step(
        task["task_id"], "desktop-worker", "desktop", {"device.ui.click_named_element"}
    )
    runtime.record_step_result(
        task["task_id"], "open-settings", "desktop-worker", True, True,
        {"execution": "Delivered"},
    )
    monkeypatch.setattr(
        agent_api, "_authorize_device",
        lambda _authorization: {
            "device_id": "phone-origin", "user_id": None, "capabilities": []
        },
    )
    client = make_client()
    response = client.post(
        f"/agent/tasks/{task['task_id']}/steps/open-settings/verify",
        headers={"Authorization": "Bearer phone-origin-token"},
        json={
            "method": "owner.manual_confirmation",
            "evidence": "The task probably worked.",
            "observed_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    assert response.status_code == 422
    assert runtime.get_task(task["task_id"])["state"] == "awaiting_verification"

def test_unowned_task_manual_confirmation_is_limited_to_origin_device(monkeypatch, tmp_path):
    runtime = AgentRuntime(tmp_path / "unowned-manual-confirmation-scope.sqlite3")
    agent_api.runtime = runtime
    task = runtime.create_task(
        "Verify the desktop result",
        origin_device_id="phone-origin",
        steps=[{
            "step_id": "open-settings",
            "capability": "device.ui.click_named_element",
            "target_platform": "desktop",
            "title": "Open settings",
            "arguments": {"name": "Settings", "control_type": "Button"},
            "verification_required": True,
            "expected_outcome": "text:Settings",
        }],
    )
    runtime.approve_step(task["task_id"], "open-settings")
    runtime.claim_next_step(
        task["task_id"], "desktop-worker", "desktop", {"device.ui.click_named_element"}
    )
    runtime.record_step_result(
        task["task_id"], "open-settings", "desktop-worker", True, True,
        {"execution": "Delivered"},
    )
    authenticated = {"device_id": "unrelated-phone", "user_id": None, "capabilities": []}
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: authenticated)
    client = make_client()
    payload = {
        "method": "owner.manual_confirmation",
        "evidence": "I visually confirmed the expected outcome.",
        "observed_at": datetime.now(timezone.utc).isoformat(),
    }
    denied = client.post(
        f"/agent/tasks/{task['task_id']}/steps/open-settings/verify",
        headers={"Authorization": "Bearer unrelated-phone-token"},
        json=payload,
    )
    assert denied.status_code == 403
    assert runtime.get_task(task["task_id"])["state"] == "awaiting_verification"

    authenticated["device_id"] = "phone-origin"
    accepted = client.post(
        f"/agent/tasks/{task['task_id']}/steps/open-settings/verify",
        headers={"Authorization": "Bearer origin-phone-token"},
        json=payload,
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["task"]["state"] == "completed"

def test_task_event_api_paginates_and_trust_summary_verifies_ledger(monkeypatch, tmp_path):
    runtime = AgentRuntime(tmp_path / "task-event-pagination.sqlite3")
    agent_api.runtime = runtime
    task = runtime.create_task(
        "Inspect and verify desktop state",
        origin_device_id="owner-phone",
        owner_user_id="owner-account",
        steps=[{
            "step_id": "inspect",
            "capability": "screen.inspect_context",
            "target_platform": "desktop",
            "title": "Inspect screen",
            "arguments": {},
        }],
    )
    runtime.cancel_task(task["task_id"])
    authenticated = {"device_id": "owner-phone", "user_id": "owner-account", "capabilities": []}
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: authenticated)
    client = make_client()
    headers = {"Authorization": "Bearer owner-token"}

    first = client.get(f"/agent/tasks/{task['task_id']}/events?limit=1", headers=headers)
    assert first.status_code == 200, first.text
    first_page = first.json()
    assert len(first_page["events"]) == 1
    assert first_page["has_more"] is True
    for invalid_query in ("limit=0", "limit=101", "before_event_id=0"):
        rejected = client.get(
            f"/agent/tasks/{task['task_id']}/events?{invalid_query}", headers=headers,
        )
        assert rejected.status_code == 422, (invalid_query, rejected.text)
    before_id = first_page["next_before_event_id"]
    second = client.get(
        f"/agent/tasks/{task['task_id']}/events?limit=1&before_event_id={before_id}",
        headers=headers,
    )
    assert second.status_code == 200, second.text
    second_page = second.json()
    assert len(second_page["events"]) == 1
    assert second_page["events"][0]["event_id"] < first_page["events"][0]["event_id"]
    assert second_page["events"][0]["event_id"] != first_page["events"][0]["event_id"]

    trust = client.get(f"/agent/tasks/{task['task_id']}/trust-summary", headers=headers)
    assert trust.status_code == 200, trust.text
    assert trust.json()["ledger_integrity"]["valid"] is True
    assert trust.json()["ledger_integrity"]["event_count"] >= 2
    assert trust.json()["events_page"]["total"] >= 2

    authenticated.update({"device_id": "foreign-phone", "user_id": "different-account"})
    for path in (
        f"/agent/tasks/{task['task_id']}/events",
        f"/agent/tasks/{task['task_id']}/events/verify",
        f"/agent/tasks/{task['task_id']}/trust-summary",
    ):
        denied = client.get(path, headers={"Authorization": "Bearer foreign-token"})
        assert denied.status_code == 403, (path, denied.text)


def test_unowned_task_audit_access_is_origin_device_only(monkeypatch, tmp_path):
    runtime = AgentRuntime(tmp_path / "unowned-task-audit-scope.sqlite3")
    agent_api.runtime = runtime
    task = runtime.create_task(
        "Inspect desktop",
        origin_device_id="origin-phone",
        steps=[{
            "step_id": "inspect",
            "capability": "screen.inspect_context",
            "target_platform": "desktop",
            "title": "Inspect screen",
            "arguments": {},
        }],
    )
    authenticated = {"device_id": "unrelated-phone", "user_id": None, "capabilities": []}
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: authenticated)
    client = make_client()
    for suffix in ("events", "events/verify", "trust-summary"):
        denied = client.get(
            f"/agent/tasks/{task['task_id']}/{suffix}",
            headers={"Authorization": "Bearer unrelated-token"},
        )
        assert denied.status_code == 403, (suffix, denied.text)

    authenticated["device_id"] = "origin-phone"
    allowed = client.get(
        f"/agent/tasks/{task['task_id']}/trust-summary",
        headers={"Authorization": "Bearer origin-token"},
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["ledger_integrity"]["valid"] is True


def test_origin_cancel_route_is_scoped_to_account_and_origin_device(monkeypatch, tmp_path):
    runtime = AgentRuntime(tmp_path / "origin-cancel-scope.sqlite3")
    agent_api.runtime = runtime
    task = runtime.create_task(
        "Run a multi-step desktop workflow",
        origin_device_id="owner-phone",
        owner_user_id="owner-account",
        steps=[{
            "step_id": "open-settings",
            "capability": "device.ui.click_named_element",
            "target_platform": "desktop",
            "title": "Open settings",
            "arguments": {"name": "Settings", "control_type": "Button"},
        }],
    )
    authenticated = {
        "device_id": "other-account-phone",
        "user_id": "other-account",
        "capabilities": [],
    }
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: authenticated)
    client = make_client()

    denied_account = client.post(
        f"/agent/tasks/{task['task_id']}/cancel/origin",
        headers={"Authorization": "Bearer other-account-token"},
    )
    assert denied_account.status_code == 403

    authenticated.update({"device_id": "same-account-secondary", "user_id": "owner-account"})
    denied_device = client.post(
        f"/agent/tasks/{task['task_id']}/cancel/origin",
        headers={"Authorization": "Bearer secondary-device-token"},
    )
    assert denied_device.status_code == 403
    assert runtime.get_task(task["task_id"])["state"] != "cancelled"

    authenticated.update({"device_id": "owner-phone", "user_id": "owner-account"})
    accepted = client.post(
        f"/agent/tasks/{task['task_id']}/cancel/origin",
        headers={"Authorization": "Bearer owner-phone-token"},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["task"]["state"] == "cancelled"


def test_origin_cancel_updates_only_expose_eligible_nonterminal_task(monkeypatch, tmp_path):
    runtime = AgentRuntime(tmp_path / "origin-cancel-updates.sqlite3")
    agent_api.runtime = runtime
    task = runtime.create_task(
        "Check desktop status",
        origin_device_id="owner-phone",
        owner_user_id="owner-account",
        steps=[{
            "step_id": "check-status",
            "capability": "screen.inspect_context",
            "target_platform": "desktop",
            "title": "Inspect status",
            "arguments": {},
        }],
    )
    authenticated = {"device_id": "owner-phone", "user_id": "owner-account", "capabilities": []}
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: authenticated)
    client = make_client()
    response = client.get(
        "/agent/tasks/updates",
        headers={"Authorization": "Bearer owner-phone-token"},
    )
    visible = next(item for item in response.json()["updates"] if item["task_id"] == task["task_id"])
    assert visible["can_cancel_origin"] is True

    runtime.cancel_task(task["task_id"])
    refreshed = client.get(
        "/agent/tasks/updates",
        headers={"Authorization": "Bearer owner-phone-token"},
    )
    cancelled = next(item for item in refreshed.json()["updates"] if item["task_id"] == task["task_id"])
    assert cancelled["can_cancel_origin"] is False

def test_unowned_task_can_only_be_cancelled_by_its_origin_device(monkeypatch, tmp_path):
    runtime = AgentRuntime(tmp_path / "unowned-origin-cancel.sqlite3")
    agent_api.runtime = runtime
    task = runtime.create_task(
        "Inspect the desktop",
        origin_device_id="origin-phone",
        steps=[{
            "step_id": "inspect",
            "capability": "screen.inspect_context",
            "target_platform": "desktop",
            "title": "Inspect screen",
            "arguments": {},
        }],
    )
    authenticated = {"device_id": "other-phone", "user_id": None, "capabilities": []}
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: authenticated)
    client = make_client()
    denied = client.post(
        f"/agent/tasks/{task['task_id']}/cancel/origin",
        headers={"Authorization": "Bearer other-phone-token"},
    )
    assert denied.status_code == 403
    assert runtime.get_task(task["task_id"])["state"] != "cancelled"

    authenticated["device_id"] = "origin-phone"
    accepted = client.post(
        f"/agent/tasks/{task['task_id']}/cancel/origin",
        headers={"Authorization": "Bearer origin-phone-token"},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["task"]["state"] == "cancelled"

