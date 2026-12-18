import sqlite3
import pytest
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
        "step_id": claimed_step["step_id"], "claim_id": claimed_step["claim_id"], "capability": claimed_step["capability"],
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
            "claim_id": claimed_step["claim_id"],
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
    # Pairing alone is not account linking. An unlinked desktop must not
    # receive or approve another device's Windows power request.
    approvals = client.get("/agent/tasks/approvals", headers=desktop_headers)
    assert approvals.status_code == 403
    assert "account-linked" in approvals.json()["detail"]
    assert client.post(f"/agent/tasks/{task['task_id']}/steps/shutdown/approve-device", headers=phone_headers).status_code == 403
    unlinked_approval = client.post(f"/agent/tasks/{task['task_id']}/steps/shutdown/approve-device", headers=desktop_headers)
    assert unlinked_approval.status_code == 403


def test_unlinked_desktop_cannot_reject_windows_power_request(monkeypatch, tmp_path):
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
    # Unlinked devices cannot approve or reject cross-device actions.
    assert rejected.status_code == 403
    assert agent_api.runtime.get_task(task_id)["state"] == "awaiting_approval"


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
    claim = client.post(f"/agent/tasks/{task['task_id']}/claim", headers=device_headers)
    assert claim.status_code == 200
    response = client.post(
        f"/agent/tasks/{task['task_id']}/steps/volume/result",
        headers=device_headers,
        json={"claim_id": claim.json()["step"]["claim_id"], "success": False, "verified": False, "receipt": {"error_code": "device_busy"}, "error": "Temporary service error.", "retryable": True},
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
            "step_id": "click-one",
            "capability": "device.mouse.click",
            "target_platform": "desktop",
            "title": "Click the requested screen point",
            "arguments": {"x": 640, "y": 360},
        }],
    })
    assert click.status_code == 200
    assert click.json()["task"]["state"] == "awaiting_approval"

    scroll = client.post("/agent/tasks/request", headers=phone_headers, json={
        "goal": "Scroll the current app",
        "steps": [{
            "step_id": "scroll-down",
            "capability": "device.mouse.scroll",
            "target_platform": "desktop",
            "title": "Scroll down",
            "arguments": {"x": 640, "y": 360, "delta": -240},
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
            "arguments": {"x": -1, "y": 999999},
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
            "arguments": {"x": 640, "y": 360, "delta": -1320},
        }],
    })
    assert invalid_scroll.status_code == 422

def test_phone_can_request_approval_gated_windows_semantic_ui_click(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "windows-semantic-click.sqlite3"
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

    phone = pair("android", "CHERRY phone", ["agent.task.request"])
    desktop = pair("desktop", "CHERRY PC", ["device.ui.click_named_element"])
    desktop_headers = {"Authorization": f"Bearer {desktop['device_token']}"}
    # Unlinked devices must not receive cross-device approval requests.
    assert client.get("/agent/tasks/approvals", headers=desktop_headers).status_code == 403

    phone_token = phone["device_token"]
    desktop_token = desktop["device_token"]
    def account_authorize(authorization):
        token = (authorization or "").removeprefix("Bearer ").strip()
        if token == phone_token:
            return {**phone, "user_id": "shared-account"}
        if token == desktop_token:
            return {**desktop, "user_id": "shared-account"}
        raise AssertionError("Unexpected device token in test")
    monkeypatch.setattr(agent_api, "_authorize_device", account_authorize)

    response = client.post(
        "/agent/tasks/request",
        headers={"Authorization": f"Bearer {phone['device_token']}"},
        json={
            "goal": "Click the Save button on my PC",
            "steps": [{
                "step_id": "click-save",
                "capability": "device.ui.click_named_element",
                "target_platform": "desktop",
                "title": "Click the exact Save button",
                "arguments": {"name": "Save", "control_type": "Button"},
            }],
        },
    )
    assert response.status_code == 200
    task = response.json()["task"]
    assert task["state"] == "awaiting_approval"
    approvals = client.get(
        "/agent/tasks/approvals",
        headers={"Authorization": f"Bearer {desktop['device_token']}"},
    )
    assert approvals.status_code == 200
    assert approvals.json()["approvals"][0]["task_id"] == task["task_id"]
    assert approvals.json()["approvals"][0]["capability"] == "device.ui.click_named_element"
    approved = client.post(
        f"/agent/tasks/{task['task_id']}/steps/click-save/approve-device",
        headers={"Authorization": f"Bearer {desktop['device_token']}"},
    )
    assert approved.status_code == 200
    assert approved.json()["task"]["state"] == "ready"


def test_windows_semantic_click_rejects_unsupported_control_type(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "windows-semantic-click-invalid.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    admin = {"Authorization": "Bearer admin-secret"}
    pairing = client.post(
        "/agent/devices/pairing",
        headers=admin,
        json={"platform": "android", "label": "CHERRY phone"},
    ).json()["pairing"]
    phone = client.post(
        "/agent/devices/pair",
        json={"pairing_code": pairing["pairing_code"], "capabilities": ["agent.task.request"]},
    ).json()["device"]
    response = client.post(
        "/agent/tasks/request",
        headers={"Authorization": f"Bearer {phone['device_token']}"},
        json={
            "goal": "Click a control on my PC",
            "steps": [{
                "step_id": "click-edit",
                "capability": "device.ui.click_named_element",
                "target_platform": "desktop",
                "title": "Attempt unsupported edit click",
                "arguments": {"name": "Password", "control_type": "Edit"},
            }],
        },
    )
    assert response.status_code == 422

def test_paired_device_can_list_and_fetch_instruction_only_skills(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "skills-api.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    admin = {"Authorization": "Bearer admin-secret"}
    pairing = client.post(
        "/agent/devices/pairing",
        headers=admin,
        json={"platform": "android", "label": "CHERRY phone"},
    ).json()["pairing"]
    device = client.post(
        "/agent/devices/pair",
        json={"pairing_code": pairing["pairing_code"], "capabilities": []},
    ).json()["device"]
    headers = {"Authorization": f"Bearer {device['device_token']}"}

    listed = client.get("/agent/skills", headers=headers)
    assert listed.status_code == 200
    assert any(item["name"] == "safe-task-breakdown" for item in listed.json()["skills"])

    detail = client.get("/agent/skills/safe-task-breakdown", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["execution"] == "instruction_only"
    assert "approval gates" in detail.json()["skill"]["instructions"]

    missing = client.get("/agent/skills/does-not-exist", headers=headers)
    assert missing.status_code == 404


def test_skills_catalog_requires_paired_device_authentication(monkeypatch):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    response = make_client().get("/agent/skills")
    assert response.status_code == 401



def test_mission_status_includes_specialist_parent_next_steps(monkeypatch):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "mission-secret")
    task = {
        "task_id": "mission-1",
        "goal": "Complete a coding task",
        "state": "running",
        "owner_user_id": "account-1",
        "steps": [{
            "step_id": "step-1", "state": "pending", "title": "Implement",
            "depends_on": [], "receipt": None,
        }],
    }
    monkeypatch.setattr(agent_api.runtime, "get_task", lambda task_id: task)
    monkeypatch.setattr(agent_api.runtime, "verify_audit_chain", lambda task_id: {"valid": True, "event_count": 1})
    monkeypatch.setattr(
        agent_api.specialist_work_orders, "list_for_task",
        lambda task_id, account_id=None: [],
    )
    response = make_client().get(
        "/agent/tasks/mission-1/mission-status",
        headers={"Authorization": "Bearer mission-secret"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["specialist_review"] is None
    assert payload["specialist_next_steps"]["status"] == "no_specialist_work"
    assert payload["specialist_next_steps"]["automatic_assignment"] is False
    assert payload["specialist_next_steps"]["execution_authority"] == "none"


def test_mission_status_waits_for_assigned_specialist_work(monkeypatch):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "mission-secret")
    task = {
        "task_id": "mission-2", "goal": "Research and report", "state": "running",
        "owner_user_id": "account-1",
        "steps": [{
            "step_id": "step-1", "state": "pending", "title": "Review",
            "depends_on": [], "receipt": None,
        }],
    }
    orders = [{
        "work_order_id": "order-1", "specialist": "researcher",
        "status": "assigned", "result": None,
    }]
    monkeypatch.setattr(agent_api.runtime, "get_task", lambda task_id: task)
    monkeypatch.setattr(agent_api.runtime, "verify_audit_chain", lambda task_id: {"valid": True, "event_count": 1})
    monkeypatch.setattr(
        agent_api.specialist_work_orders, "list_for_task",
        lambda task_id, account_id=None: orders,
    )
    response = make_client().get(
        "/agent/tasks/mission-2/mission-status",
        headers={"Authorization": "Bearer mission-secret"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["specialist_next_steps"]["status"] == "waiting_for_specialists"
    assert payload["specialist_next_steps"]["recommendations"] == []


def test_mission_status_exposes_safe_parent_decision(monkeypatch):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "mission-secret")
    task = {
        "task_id": "mission-parent-decision", "goal": "Complete work", "state": "running",
        "owner_user_id": "account-1",
        "steps": [{
            "step_id": "step-ready", "state": "pending", "title": "Ready",
            "depends_on": [], "receipt": None,
        }],
    }
    monkeypatch.setattr(agent_api.runtime, "get_task", lambda task_id: task)
    monkeypatch.setattr(agent_api.runtime, "verify_audit_chain", lambda task_id: {"valid": True, "event_count": 1})
    monkeypatch.setattr(
        agent_api.specialist_work_orders, "list_for_task",
        lambda task_id, account_id=None: [],
    )
    response = make_client().get(
        "/agent/tasks/mission-parent-decision/mission-status",
        headers={"Authorization": "Bearer mission-secret"},
    )
    assert response.status_code == 200
    decision = response.json()["parent_decision"]
    assert decision["status"] == "steps_ready"
    assert decision["ready_step_ids"] == ["step-ready"]
    assert decision["automatic_execution"] is False
    assert decision["automatic_approval"] is False
    assert decision["automatic_retry"] is False
    assert decision["execution_authority"] == "none"


def test_mission_status_parent_decision_does_not_bypass_owner_approval(monkeypatch):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "mission-secret")
    task = {
        "task_id": "mission-approval", "goal": "Approve work", "state": "awaiting_approval",
        "owner_user_id": "account-1",
        "steps": [{
            "step_id": "step-approval", "state": "awaiting_approval", "title": "Approval",
            "depends_on": [], "receipt": None,
        }],
    }
    monkeypatch.setattr(agent_api.runtime, "get_task", lambda task_id: task)
    monkeypatch.setattr(agent_api.runtime, "verify_audit_chain", lambda task_id: {"valid": True, "event_count": 1})
    monkeypatch.setattr(
        agent_api.specialist_work_orders, "list_for_task",
        lambda task_id, account_id=None: [],
    )
    response = make_client().get(
        "/agent/tasks/mission-approval/mission-status",
        headers={"Authorization": "Bearer mission-secret"},
    )
    assert response.status_code == 200
    decision = response.json()["parent_decision"]
    assert decision["status"] == "approval_required"
    assert decision["recommended_action"] == "request_owner_approval"
    assert decision["automatic_approval"] is False


def test_mission_status_rejects_tampered_audit_chain(monkeypatch):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "mission-secret")
    task = {"task_id": "mission-audit-tampered", "goal": "Complete work", "state": "completed", "owner_user_id": "account-1", "steps": [{"step_id": "step-1", "state": "completed", "title": "Done", "depends_on": [], "receipt": {"execution_success": True}}]}
    monkeypatch.setattr(agent_api.runtime, "get_task", lambda task_id: task)
    monkeypatch.setattr(agent_api.runtime, "verify_audit_chain", lambda task_id: {"valid": False, "event_count": 2, "invalid_event_id": 2})
    monkeypatch.setattr(agent_api.specialist_work_orders, "list_for_task", lambda task_id, account_id=None: [])
    response = make_client().get("/agent/tasks/mission-audit-tampered/mission-status", headers={"Authorization": "Bearer mission-secret"})
    assert response.status_code == 409
    assert "audit history failed integrity verification" in response.json()["detail"]


def test_mission_status_reports_verified_audit_chain(monkeypatch):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "mission-secret")
    task = {"task_id": "mission-audit-valid", "goal": "Continue work", "state": "running", "owner_user_id": "account-1", "steps": [{"step_id": "step-1", "state": "pending", "title": "Work", "depends_on": [], "receipt": None}]}
    monkeypatch.setattr(agent_api.runtime, "get_task", lambda task_id: task)
    monkeypatch.setattr(agent_api.runtime, "verify_audit_chain", lambda task_id: {"valid": True, "event_count": 7, "invalid_event_id": None})
    monkeypatch.setattr(agent_api.specialist_work_orders, "list_for_task", lambda task_id, account_id=None: [])
    response = make_client().get("/agent/tasks/mission-audit-valid/mission-status", headers={"Authorization": "Bearer mission-secret"})
    assert response.status_code == 200
    assert response.json()["audit_chain"] == {"valid": True, "event_count": 7}


def _valid_specialist_order_for_validation():
    from datetime import datetime, timedelta, timezone
    from agent_runtime import CAPABILITIES
    from specialist_work_orders import create_work_order

    platform = sorted(CAPABILITIES["device.volume.set"]["platforms"])[0]
    task = {
        "task_id": "validation-task-1",
        "owner_user_id": "validation-account-1",
        "steps": [{
            "step_id": "step-1",
            "capability": "device.volume.set",
            "target_platform": platform,
        }],
    }
    order = create_work_order(
        task,
        specialist="device_operator",
        requested_capabilities=["device.volume.set"],
        deliverables=["summary"],
        expires_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
    )
    return task, order


def test_specialist_order_rejects_unhashable_status_as_validation_error():
    from specialist_work_orders import WorkOrderValidationError, validate_work_order

    task, order = _valid_specialist_order_for_validation()
    order["status"] = []
    try:
        validate_work_order(order, task=task)
    except WorkOrderValidationError:
        pass
    else:
        raise AssertionError("Malformed status must be rejected by the work-order validator.")


def test_specialist_order_rejects_unhashable_capability_as_validation_error():
    from specialist_work_orders import WorkOrderValidationError, validate_work_order

    task, order = _valid_specialist_order_for_validation()
    order["allowed_capabilities"] = [[]]
    try:
        validate_work_order(order, task=task)
    except WorkOrderValidationError:
        pass
    else:
        raise AssertionError("Malformed capability entries must be rejected by the work-order validator.")


def test_specialist_order_rejects_duplicate_deliverables_case_insensitively():
    from specialist_work_orders import WorkOrderValidationError, validate_work_order

    task, order = _valid_specialist_order_for_validation()
    order["deliverables"] = ["Summary", " summary "]
    try:
        validate_work_order(order, task=task)
    except WorkOrderValidationError:
        pass
    else:
        raise AssertionError("Duplicate deliverables must be rejected by the work-order validator.")


def test_specialist_dispatch_rejects_account_different_from_parent_owner():
    from specialist_dispatcher import dispatch_specialist_work_orders

    class MustNotBeTouched:
        def recover_expired_claims(self, *args, **kwargs):
            raise AssertionError("Recovery must not run for a mismatched account.")

        def list_for_task(self, *args, **kwargs):
            raise AssertionError("Queue must not be read for a mismatched account.")

    task = {"task_id": "owned-task", "owner_user_id": "account-owner"}
    try:
        dispatch_specialist_work_orders(
            store=MustNotBeTouched(),
            task=task,
            account_id="different-account",
            worker_runner=lambda **kwargs: None,
        )
    except ValueError as exc:
        assert "must match the parent task owner" in str(exc)
    else:
        raise AssertionError("Dispatch must reject an account that does not own the task.")


def test_specialist_claim_rejects_database_scope_mismatch(tmp_path):
    from datetime import datetime, timedelta, timezone
    import pytest
    from agent_runtime import CAPABILITIES
    from specialist_work_orders import SpecialistWorkOrderStore, WorkOrderValidationError, create_work_order

    platform = sorted(CAPABILITIES["device.volume.set"]["platforms"])[0]
    task = {
        "task_id": "scope-task",
        "owner_user_id": "scope-owner",
        "steps": [{
            "step_id": "step-1",
            "capability": "device.volume.set",
            "target_platform": platform,
        }],
    }
    order = create_work_order(
        task,
        specialist="device_operator",
        requested_capabilities=["device.volume.set"],
        deliverables=["summary"],
        expires_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
    )
    store = SpecialistWorkOrderStore(str(tmp_path / "specialists.sqlite3"))
    store.assign(order, task=task)
    with sqlite3.connect(store.database_path) as db:
        db.execute(
            "UPDATE specialist_work_orders SET account_id=? WHERE work_order_id=?",
            ("different-owner", order["work_order_id"]),
        )
    with pytest.raises(WorkOrderValidationError, match="Stored work-order scope"):
        store.claim(
            order["work_order_id"],
            specialist="device_operator",
            worker_id="scope-worker",
            task=task,
        )


def test_specialist_store_rejects_corrupt_persisted_work_order(tmp_path):
    import pytest
    from specialist_work_orders import SpecialistWorkOrderStore, WorkOrderValidationError

    task, order = _valid_specialist_order_for_validation()
    store = SpecialistWorkOrderStore(str(tmp_path / "corrupt-order.sqlite3"))
    store.assign(order, task=task)
    with sqlite3.connect(store.database_path) as db:
        db.execute(
            "UPDATE specialist_work_orders SET order_json=? WHERE work_order_id=?",
            ("{not-json", order["work_order_id"]),
        )
    with pytest.raises(WorkOrderValidationError, match="corrupt"):
        store.get_order(order["work_order_id"])


def test_specialist_store_rejects_corrupt_persisted_result(tmp_path):
    import pytest
    from specialist_work_orders import SpecialistWorkOrderStore, WorkOrderValidationError

    task, order = _valid_specialist_order_for_validation()
    store = SpecialistWorkOrderStore(str(tmp_path / "corrupt-result.sqlite3"))
    store.assign(order, task=task)
    with sqlite3.connect(store.database_path) as db:
        db.execute(
            "UPDATE specialist_work_orders SET status='completed', result_json=? WHERE work_order_id=?",
            ("not-json", order["work_order_id"]),
        )
    with pytest.raises(WorkOrderValidationError, match="corrupt"):
        store.list_for_task(task["task_id"], account_id=task["owner_user_id"])


def test_specialist_result_requires_per_claim_secret_and_is_single_use(tmp_path):
    from datetime import datetime, timedelta, timezone
    import pytest
    from specialist_work_orders import SpecialistWorkOrderStore, WorkOrderValidationError, create_work_order

    from agent_runtime import CAPABILITIES

    platform = sorted(CAPABILITIES["device.volume.set"]["platforms"])[0]
    task = {
        "task_id": "claim-secret-task",
        "owner_user_id": "claim-secret-owner",
        "goal": "Set volume",
        "steps": [{
            "step_id": "step-1",
            "capability": "device.volume.set",
            "target_platform": platform,
        }],
    }
    now = datetime.now(timezone.utc)
    order = create_work_order(
        task,
        specialist="device_operator",
        requested_capabilities=["device.volume.set"],
        deliverables=["summary"],
        expires_at=(now + timedelta(minutes=5)).isoformat(),
        max_attempts=2,
        now=now,
    )
    store = SpecialistWorkOrderStore(str(tmp_path / "claim-secret.sqlite3"))
    store.assign(order, task=task, now=now)
    claim = store.claim(
        order["work_order_id"],
        specialist="device_operator",
        worker_id="trusted-worker",
        task=task,
        now=now,
    )
    token = claim["claim_token"]
    assert isinstance(token, str) and len(token) >= 32
    result = {
        "work_order_id": order["work_order_id"],
        "task_id": task["task_id"],
        "account_id": task["owner_user_id"],
        "attempt": 1,
        "status": "completed",
        "summary": "Volume request analyzed.",
        "deliverables": {"summary": "No device action was executed."},
        "proposed_actions": [],
    }
    with pytest.raises(WorkOrderValidationError, match="per-claim credential"):
        store.submit_result(
            order["work_order_id"],
            worker_id="trusted-worker",
            claim_token="",
            result=result,
            task=task,
            now=now,
        )
    with pytest.raises(WorkOrderValidationError, match="invalid or has been rotated"):
        store.submit_result(
            order["work_order_id"],
            worker_id="trusted-worker",
            claim_token="x" * 48,
            result=result,
            task=task,
            now=now,
        )
    saved = store.submit_result(
        order["work_order_id"],
        worker_id="trusted-worker",
        claim_token=token,
        result=result,
        task=task,
        now=now,
    )
    assert saved["status"] == "completed"
    with pytest.raises(WorkOrderValidationError, match="active worker"):
        store.submit_result(
            order["work_order_id"],
            worker_id="trusted-worker",
            claim_token=token,
            result=result,
            task=task,
            now=now,
        )


def test_specialist_expired_claim_rotates_credential_before_retry(tmp_path):
    from datetime import datetime, timedelta, timezone
    import pytest
    from agent_runtime import CAPABILITIES
    from specialist_work_orders import SpecialistWorkOrderStore, WorkOrderValidationError, create_work_order

    now = datetime.now(timezone.utc)
    platform = sorted(CAPABILITIES["device.volume.set"]["platforms"])[0]
    task = {
        "task_id": "claim-rotation-task",
        "owner_user_id": "claim-rotation-owner",
        "steps": [{
            "step_id": "step-1",
            "capability": "device.volume.set",
            "target_platform": platform,
        }],
    }
    order = create_work_order(
        task,
        specialist="device_operator",
        requested_capabilities=["device.volume.set"],
        deliverables=["summary"],
        expires_at=(now + timedelta(minutes=5)).isoformat(),
        max_attempts=2,
        now=now,
    )
    store = SpecialistWorkOrderStore(str(tmp_path / "claim-rotation.sqlite3"))
    store.assign(order, task=task, now=now)
    first = store.claim(
        order["work_order_id"], specialist="device_operator",
        worker_id="worker-one", task=task, lease_seconds=30, now=now,
    )
    second = store.claim(
        order["work_order_id"], specialist="device_operator",
        worker_id="worker-two", task=task, lease_seconds=30,
        now=now + timedelta(seconds=31),
    )
    assert second["attempts"] == 2
    assert first["claim_token"] != second["claim_token"]
    result = {
        "work_order_id": order["work_order_id"],
        "task_id": task["task_id"],
        "account_id": task["owner_user_id"],
        "attempt": 2,
        "status": "completed",
        "summary": "Retry completed.",
        "deliverables": {"summary": "The stale worker was fenced out."},
        "proposed_actions": [],
    }
    with pytest.raises(WorkOrderValidationError, match="active worker"):
        store.submit_result(
            order["work_order_id"], worker_id="worker-one",
            claim_token=first["claim_token"], result=result, task=task,
            now=now + timedelta(seconds=32),
        )
    with pytest.raises(WorkOrderValidationError, match="invalid or has been rotated"):
        store.submit_result(
            order["work_order_id"], worker_id="worker-two",
            claim_token=first["claim_token"], result=result, task=task,
            now=now + timedelta(seconds=32),
        )
    saved = store.submit_result(
        order["work_order_id"], worker_id="worker-two",
        claim_token=second["claim_token"], result=result, task=task,
        now=now + timedelta(seconds=32),
    )
    assert saved["status"] == "completed"


def test_specialist_store_migrates_legacy_queue_with_claim_secret_column(tmp_path):
    from specialist_work_orders import SpecialistWorkOrderStore

    database = tmp_path / "legacy-specialists.sqlite3"
    with sqlite3.connect(database) as db:
        db.execute("""CREATE TABLE specialist_work_orders (
            work_order_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, account_id TEXT NOT NULL,
            specialist TEXT NOT NULL, status TEXT NOT NULL, order_json TEXT NOT NULL,
            result_json TEXT, claimed_by TEXT, claimed_at TEXT, lease_until TEXT,
            attempts INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        )""")
    SpecialistWorkOrderStore(str(database))
    with sqlite3.connect(database) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(specialist_work_orders)")}
    assert "claim_token_hash" in columns


def test_specialist_expired_order_is_terminalized_instead_of_requeued(tmp_path):
    from datetime import datetime, timedelta, timezone
    from agent_runtime import CAPABILITIES
    from specialist_work_orders import SpecialistWorkOrderStore, create_work_order

    now = datetime.now(timezone.utc)
    platform = sorted(CAPABILITIES["device.volume.set"]["platforms"])[0]
    task = {
        "task_id": "expired-order-task",
        "owner_user_id": "expired-order-owner",
        "steps": [{
            "step_id": "step-1",
            "capability": "device.volume.set",
            "target_platform": platform,
        }],
    }
    order = create_work_order(
        task,
        specialist="device_operator",
        requested_capabilities=["device.volume.set"],
        deliverables=["summary"],
        expires_at=(now + timedelta(seconds=45)).isoformat(),
        max_attempts=2,
        now=now,
    )
    store = SpecialistWorkOrderStore(str(tmp_path / "expired-order.sqlite3"))
    store.assign(order, task=task, now=now)
    claim = store.claim(
        order["work_order_id"], specialist="device_operator",
        worker_id="expired-worker", task=task, lease_seconds=30, now=now,
    )
    recovery = store.recover_expired_claims(
        task["task_id"], account_id=task["owner_user_id"],
        now=now + timedelta(seconds=46),
    )
    assert recovery == {"requeued": 0, "exhausted": 1}
    item = store.list_for_task(task["task_id"], account_id=task["owner_user_id"])[0]
    assert item["status"] == "failed"
    assert item["result"]["status"] == "failed"
    assert item["claimed_by"] is None
    assert item["result"]["execution_authority"] == "none"
    assert claim["claim_token"]


def test_specialist_claim_with_missing_lease_metadata_fails_closed(tmp_path):
    from datetime import datetime, timedelta, timezone
    from agent_runtime import CAPABILITIES
    from specialist_work_orders import SpecialistWorkOrderStore, WorkOrderValidationError, create_work_order

    now = datetime.now(timezone.utc)
    platform = sorted(CAPABILITIES["device.volume.set"]["platforms"])[0]
    task = {
        "task_id": "missing-lease-task",
        "owner_user_id": "missing-lease-owner",
        "steps": [{"step_id": "step-1", "capability": "device.volume.set", "target_platform": platform}],
    }
    order = create_work_order(
        task, specialist="device_operator",
        requested_capabilities=["device.volume.set"], deliverables=["summary"],
        expires_at=(now + timedelta(minutes=5)).isoformat(), max_attempts=2, now=now,
    )
    store = SpecialistWorkOrderStore(str(tmp_path / "missing-lease.sqlite3"))
    store.assign(order, task=task, now=now)
    store.claim(order["work_order_id"], specialist="device_operator", worker_id="lease-worker", task=task, now=now)
    with sqlite3.connect(store.database_path) as db:
        db.execute("UPDATE specialist_work_orders SET lease_until=NULL WHERE work_order_id=?", (order["work_order_id"],))
    with pytest.raises(WorkOrderValidationError, match="requires integrity review"):
        store.recover_expired_claims(task["task_id"], account_id=task["owner_user_id"], now=now + timedelta(minutes=1))
    with pytest.raises(WorkOrderValidationError, match="requires integrity review"):
        store.list_for_task(task["task_id"], account_id=task["owner_user_id"])


def test_specialist_worker_end_to_end_claims_generates_and_persists_result(tmp_path):
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from agent_runtime import CAPABILITIES
    from specialist_work_orders import SpecialistWorkOrderStore, create_work_order
    from specialist_worker import run_specialist_work_order

    now = datetime.now(timezone.utc)
    platform = sorted(CAPABILITIES["device.volume.set"]["platforms"])[0]
    task = {
        "task_id": "worker-e2e-task",
        "owner_user_id": "worker-e2e-owner",
        "goal": "Analyze the requested volume change.",
        "steps": [{
            "step_id": "step-1",
            "capability": "device.volume.set",
            "target_platform": platform,
        }],
    }
    order = create_work_order(
        task,
        specialist="device_operator",
        requested_capabilities=["device.volume.set"],
        deliverables=["summary"],
        expires_at=(now + timedelta(minutes=5)).isoformat(),
        now=now,
    )
    store = SpecialistWorkOrderStore(str(tmp_path / "worker-e2e.sqlite3"))
    store.assign(order, task=task, now=now)

    class FakeCompletions:
        def create(self, **kwargs):
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
                content='{"status":"completed","summary":"Analysis complete.","deliverables":{"summary":"No action executed."},"proposed_actions":[]}'
            ))])

    client = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))
    result = run_specialist_work_order(
        store=store,
        task=task,
        work_order=order,
        worker_id="worker-e2e",
        client=client,
        model="test-model",
        now=now,
    )
    assert result["status"] == "completed"
    assert result["execution_authority"] == "none"
    queued = store.list_for_task(task["task_id"], account_id=task["owner_user_id"])
    assert len(queued) == 1
    assert queued[0]["status"] == "completed"
    assert queued[0]["result"]["summary"] == "Analysis complete."
    assert queued[0]["claimed_by"] is None


def test_specialist_claim_is_atomic_under_competing_workers(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime, timedelta, timezone
    from agent_runtime import CAPABILITIES
    from specialist_work_orders import SpecialistWorkOrderStore, WorkOrderValidationError, create_work_order

    now = datetime.now(timezone.utc)
    platform = sorted(CAPABILITIES["device.volume.set"]["platforms"])[0]
    task = {
        "task_id": "competing-claim-task",
        "owner_user_id": "competing-claim-owner",
        "steps": [{
            "step_id": "step-1",
            "capability": "device.volume.set",
            "target_platform": platform,
        }],
    }
    order = create_work_order(
        task,
        specialist="device_operator",
        requested_capabilities=["device.volume.set"],
        deliverables=["summary"],
        expires_at=(now + timedelta(minutes=5)).isoformat(),
        now=now,
    )
    store = SpecialistWorkOrderStore(str(tmp_path / "competing-claims.sqlite3"))
    store.assign(order, task=task, now=now)

    def attempt(worker_id):
        try:
            return store.claim(
                order["work_order_id"], specialist="device_operator",
                worker_id=worker_id, task=task, now=now,
            )
        except WorkOrderValidationError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, ["racing-worker-a", "racing-worker-b"]))
    winners = [item for item in results if item is not None]
    assert len(winners) == 1
    assert len(winners[0]["claim_token"]) >= 32
    queued = store.list_for_task(task["task_id"], account_id=task["owner_user_id"])
    assert queued[0]["status"] == "claimed"
    assert queued[0]["attempts"] == 1



def test_browser_device_cannot_complete_task_with_unsigned_client_receipt(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "browser-unsigned-result.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    browser = {
        "device_id": "browser-device-a",
        "user_id": "account-a",
        "platform": "browser",
        "capabilities": ["browser.search_products"],
        "public_key_pem": None,
    }
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: dict(browser))
    task = agent_api.runtime.create_task(
        goal="Search public product listings",
        owner_user_id="account-a",
        origin_device_id=browser["device_id"],
        steps=[{
            "step_id": "search-products",
            "capability": "browser.search_products",
            "target_platform": "browser",
            "title": "Search product listings",
            "arguments": {"query": "wireless headphones"},
        }],
    )
    claimed = agent_api.runtime.claim_next_step(
        task["task_id"], browser["device_id"], "browser", {"browser.search_products"},
    )
    assert claimed["step_id"] == "search-products"

    response = client.post(
        f"/agent/tasks/{task['task_id']}/steps/search-products/result",
        headers={"Authorization": "Bearer browser-device"},
        json={
            "claim_id": claimed["claim_id"],
            "success": True,
            "verified": True,
            "receipt": {"execution_success": True, "outcome_verified": True},
        },
    )
    assert response.status_code == 409
    assert "registered signing key" in response.json()["detail"]
    saved = agent_api.runtime.get_task(task["task_id"])
    assert saved["steps"][0]["state"] == "running"
    assert saved["steps"][0]["receipt"] is None
def test_verification_api_requires_active_claim_id(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "verification-claim-id.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    pairing = client.post(
        "/agent/devices/pairing",
        headers={"Authorization": "Bearer admin-secret"},
        json={"platform": "android", "label": "Verification phone"},
    ).json()["pairing"]
    phone = client.post(
        "/agent/devices/pair",
        json={"pairing_code": pairing["pairing_code"], "capabilities": ["device.volume.set"]},
    ).json()["device"]

    response = client.post(
        "/agent/tasks/fake-task/steps/fake-step/verify",
        headers={"Authorization": f"Bearer {phone['device_token']}"},
        json={
            "method": "screen.verify_text",
            "evidence": "Observed the expected state",
            "observed_at": "2026-12-18T12:00:00+00:00",
        },
    )
    assert response.status_code == 422
    assert any(error["loc"][-1] == "claim_id" for error in response.json()["detail"])


def test_verification_api_accepts_only_the_current_claim_id(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "verification-claim-binding.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    admin = {"Authorization": "Bearer admin-secret"}
    pairing = client.post(
        "/agent/devices/pairing",
        headers=admin,
        json={"platform": "desktop", "label": "Verification PC"},
    ).json()["pairing"]
    device = client.post(
        "/agent/devices/pair",
        json={
            "pairing_code": pairing["pairing_code"],
            "capabilities": ["device.volume.action", "screen.verify_text"],
        },
    ).json()["device"]
    device_headers = {"Authorization": f"Bearer {device['device_token']}"}
    task = client.post(
        "/agent/tasks",
        headers=admin,
        json={
            "goal": "Set and verify desktop volume",
            "origin_device_id": device["device_id"],
            "steps": [{
                "step_id": "volume",
                "capability": "device.volume.action",
                "target_platform": "desktop",
                "title": "Set desktop volume",
                "arguments": {"volume": 40},
                "verification_required": True,
                "expected_outcome": "Desktop volume is set to 40 percent",
            }],
        },
    ).json()["task"]
    claim = client.post(f"/agent/tasks/{task['task_id']}/claim", headers=device_headers)
    assert claim.status_code == 200
    claim_id = claim.json()["step"]["claim_id"]
    agent_api.runtime.record_step_result(
        task["task_id"], "volume", device["device_id"],
        success=True, verified=False, receipt={"status": "command accepted"},
    )

    payload = {
        "method": "screen.verify_text",
        "evidence": "Fresh observation confirms desktop volume is 40 percent",
        "observed_at": agent_api.runtime.get_task(task["task_id"])["updated_at"],
    }
    stale = client.post(
        f"/agent/tasks/{task['task_id']}/steps/volume/verify",
        headers=device_headers,
        json={**payload, "claim_id": "a" * 32},
    )
    assert stale.status_code == 422
    accepted = client.post(
        f"/agent/tasks/{task['task_id']}/steps/volume/verify",
        headers=device_headers,
        json={**payload, "claim_id": claim_id},
    )
    assert accepted.status_code == 200
    assert accepted.json()["task"]["steps"][0]["receipt"]["verification"]["claim_id"] == claim_id




def test_result_api_rejects_stale_claim_id_even_for_failure(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "result-claim-binding.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    browser = {
        "device_id": "browser-device-result-claim",
        "user_id": "account-result-claim",
        "platform": "browser",
        "capabilities": ["browser.search_products"],
        "public_key_pem": None,
    }
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: dict(browser))
    task = agent_api.runtime.create_task(
        goal="Search public listings",
        owner_user_id=browser["user_id"],
        origin_device_id=browser["device_id"],
        steps=[{
            "step_id": "search",
            "capability": "browser.search_products",
            "target_platform": "browser",
            "title": "Search public listings",
            "arguments": {"query": "test"},
        }],
    )
    claim = agent_api.runtime.claim_next_step(
        task["task_id"], browser["device_id"], "browser", {"browser.search_products"},
    )
    stale_claim_id = claim["claim_id"]
    current_claim_id = "c" * 32
    import sqlite3
    with sqlite3.connect(db_path) as db:
        db.execute(
            "UPDATE agent_steps SET claim_id = ? WHERE task_id = ? AND step_id = ?",
            (current_claim_id, task["task_id"], "search"),
        )
    url = f"/agent/tasks/{task['task_id']}/steps/search/result"
    headers = {"Authorization": "Bearer browser-device"}
    stale = client.post(url, headers=headers, json={
        "claim_id": stale_claim_id, "success": False, "verified": False,
        "receipt": {}, "error": "late failure",
    })
    assert stale.status_code == 409
    assert "active execution claim" in stale.json()["detail"]
    saved = agent_api.runtime.get_task(task["task_id"])
    assert saved["steps"][0]["state"] == "running"

    accepted = client.post(url, headers=headers, json={
        "claim_id": current_claim_id, "success": False, "verified": False,
        "receipt": {}, "error": "current worker failure",
    })
    assert accepted.status_code == 200
    assert accepted.json()["task"]["steps"][0]["state"] == "failed"


def test_result_api_requires_claim_id_for_all_results():
    request = agent_api.DeviceStepResultRequest
    with pytest.raises(Exception):
        request(success=False, verified=False)

def test_execution_result_and_skill_review_require_actual_booleans():
    with pytest.raises(Exception):
        agent_api.DeviceStepResultRequest(
            claim_id="a" * 32, success="false", verified=False,
        )
    with pytest.raises(Exception):
        agent_api.DeviceStepResultRequest(
            claim_id="a" * 32, success=True, verified=0,
        )
    with pytest.raises(Exception):
        agent_api.SkillProposalReviewRequest(approve="true")
    valid = agent_api.DeviceStepResultRequest(
        claim_id="a" * 32, success=False, verified=False,
    )
    assert valid.success is False and valid.verified is False
