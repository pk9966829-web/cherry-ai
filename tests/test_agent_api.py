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
from agent_runtime import AgentRuntime, AgentRuntimeError  # noqa: E402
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
        "step_id": claimed_step["step_id"], "capability": claimed_step["capability"],
        "claim_attempt": claimed_step["attempt_count"],
        "args_sha256": arguments_sha256(claimed_step["arguments"]),
        "success": True, "verified": True,
        "issued_at": issued_at, "expires_at": issued_at + 120,
        "evidence": {"confirmation": "Phone volume set to 70%."},
    }
    signed_receipt = sign_receipt(receipt_payload, private_key_pem)

    # An expired receipt that was never committed must not settle an active claim.
    expired_uncommitted_payload = {
        **receipt_payload,
        "receipt_id": uuid.uuid4().hex,
        "issued_at": issued_at - 301,
        "expires_at": issued_at - 181,
    }
    expired_uncommitted = client.post(
        f"/agent/tasks/{task_id}/steps/phone-volume/result",
        headers=headers,
        json={
            "success": True,
            "verified": True,
            "claim_attempt": claimed_step["attempt_count"],
            "receipt": sign_receipt(expired_uncommitted_payload, private_key_pem),
        },
    )
    assert expired_uncommitted.status_code == 422
    assert "expired" in expired_uncommitted.json()["detail"].lower()

    stale_replay = client.post(
        f"/agent/tasks/{task_id}/steps/phone-volume/result",
        headers=headers,
        json={
            "success": True,
            "verified": True,
            "claim_attempt": claimed_step["attempt_count"] + 1,
            "receipt": signed_receipt,
        },
    )
    assert stale_replay.status_code == 422
    result = client.post(
        f"/agent/tasks/{task_id}/steps/phone-volume/result",
        headers=headers,
        json={
            "success": True,
            "verified": True,
            "claim_attempt": claimed_step["attempt_count"],
            "receipt": signed_receipt,
        },
    )
    assert result.status_code == 200
    with agent_api.runtime._connect() as db:
        settled_step = db.execute(
            "SELECT state, claimed_by FROM agent_steps WHERE task_id = ? AND step_id = ?",
            (task_id, "phone-volume"),
        ).fetchone()
    assert settled_step["state"] == "completed"
    # The runtime clears claimed_by on completion; exact replay must still work.
    assert settled_step["claimed_by"] is None

    # The server may commit successfully but lose the response in transit.
    # Replaying the exact signed receipt must return an acknowledgement without
    # attempting a second runtime transition or consuming the receipt again.
    # Simulate a delayed worker restart after the original receipt's
    # five-minute freshness window. Only an exact committed replay may pass.
    import backend.receipt_security as receipt_security
    original_clock = receipt_security.time.time
    monkeypatch.setattr(receipt_security.time, "time", lambda: issued_at + 301)
    duplicate = client.post(
        f"/agent/tasks/{task_id}/steps/phone-volume/result",
        headers=headers,
        json={
            "success": True,
            "verified": True,
            "claim_attempt": claimed_step["attempt_count"],
            "receipt": signed_receipt,
        },
    )
    monkeypatch.setattr(receipt_security.time, "time", original_clock)
    assert duplicate.status_code == 200
    assert duplicate.json()["duplicate"] is True
    assert duplicate.json()["task"]["state"] == "completed"

    # A validly signed payload reusing the receipt ID but changing evidence is
    # not the same durable receipt and must not receive a replay acknowledgement.
    changed_payload = {**receipt_payload, "evidence": {"confirmation": "Different action"}}
    changed_same_id = sign_receipt(changed_payload, private_key_pem)
    forged_replay = client.post(
        f"/agent/tasks/{task_id}/steps/phone-volume/result",
        headers=headers,
        json={
            "success": True,
            "verified": True,
            "claim_attempt": claimed_step["attempt_count"],
            "receipt": changed_same_id,
        },
    )
    assert forged_replay.status_code == 409

    with agent_api.runtime._connect() as db:
        consumed_count = db.execute(
            "SELECT COUNT(*) AS count FROM consumed_execution_receipts WHERE receipt_id = ?",
            (signed_receipt["receipt_id"],),
        ).fetchone()["count"]
    assert consumed_count == 1

    # A different, correctly signed receipt for the same settled claim is not
    # an acknowledgement replay and must not be allowed to overwrite history.
    replacement_payload = {**receipt_payload, "receipt_id": uuid.uuid4().hex}
    replacement_receipt = sign_receipt(replacement_payload, private_key_pem)
    replacement = client.post(
        f"/agent/tasks/{task_id}/steps/phone-volume/result",
        headers=headers,
        json={
            "success": True,
            "verified": True,
            "claim_attempt": claimed_step["attempt_count"],
            "receipt": replacement_receipt,
        },
    )
    assert replacement.status_code == 409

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
    assert client.post(f"/agent/tasks/{task['task_id']}/claim", headers=device_headers).status_code == 200
    response = client.post(
        f"/agent/tasks/{task['task_id']}/steps/volume/result",
        headers=device_headers,
        json={"success": False, "verified": False, "claim_attempt": 1, "receipt": {"error_code": "device_busy"}, "error": "Temporary service error.", "retryable": True},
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


def test_terminal_step_result_invalidates_pending_specialist_work(monkeypatch):
    class RuntimeStub:
        def get_task(self, task_id):
            return {"task_id": task_id, "owner_user_id": "account-a", "steps": []}

        def record_step_result(self, *args, **kwargs):
            return {
                "task_id": "task-a", "owner_user_id": "account-a",
                "state": "failed", "steps": [],
            }

    monkeypatch.setattr(agent_api, "runtime", RuntimeStub())
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _auth: {
        "device_id": "desktop-a", "user_id": "account-a",
        "platform": "desktop", "capabilities": [],
    })
    invalidated = []
    monkeypatch.setattr(
        agent_api, "_invalidate_specialist_work",
        lambda task: invalidated.append((task["task_id"], task["state"])),
    )

    response = agent_api.record_agent_step_result(
        "task-a", "step-a",
        agent_api.DeviceStepResultRequest(success=False, verified=False, claim_attempt=1),
        "Bearer paired-device-token",
    )

    assert response["task"]["state"] == "failed"
    assert invalidated == [("task-a", "failed")]


def test_final_step_verification_invalidates_pending_specialist_work(monkeypatch):
    from datetime import datetime, timezone

    class RuntimeStub:
        def get_task(self, task_id):
            return {"task_id": task_id, "owner_user_id": "account-a", "steps": []}

        def record_step_verification(self, *args):
            return {
                "task_id": "task-a", "owner_user_id": "account-a",
                "state": "completed", "steps": [],
            }

    monkeypatch.setattr(agent_api, "runtime", RuntimeStub())
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _auth: {
        "device_id": "desktop-a", "user_id": "account-a",
        "platform": "desktop", "capabilities": ["screen.verify_text"],
    })
    invalidated = []
    monkeypatch.setattr(
        agent_api, "_invalidate_specialist_work",
        lambda task: invalidated.append((task["task_id"], task["state"])),
    )

    response = agent_api.verify_agent_step_outcome(
        "task-a", "step-a",
        agent_api.StepOutcomeVerificationRequest(
            method="screen.verify_text",
            evidence="The expected confirmation text is visible.",
            observed_at=datetime.now(timezone.utc).isoformat(),
        ),
        "Bearer paired-device-token",
    )

    assert response["task"]["state"] == "completed"
    assert invalidated == [("task-a", "completed")]


def test_skipped_parent_task_invalidates_pending_specialist_work(monkeypatch):
    calls = []
    monkeypatch.setattr(
        agent_api.specialist_work_orders,
        "cancel_pending_for_task",
        lambda task_id, *, account_id: calls.append((task_id, account_id)) or 2,
    )

    cancelled = agent_api._invalidate_specialist_work({
        "task_id": "task-skipped",
        "owner_user_id": "account-a",
        "state": "skipped",
    })

    assert cancelled == 2
    assert calls == [("task-skipped", "account-a")]


def test_nonterminal_parent_task_does_not_invalidate_specialist_work(monkeypatch):
    calls = []
    monkeypatch.setattr(
        agent_api.specialist_work_orders,
        "cancel_pending_for_task",
        lambda *args, **kwargs: calls.append((args, kwargs)) or 0,
    )

    cancelled = agent_api._invalidate_specialist_work({
        "task_id": "task-running",
        "owner_user_id": "account-a",
        "state": "running",
    })

    assert cancelled == 0
    assert calls == []


def test_specialist_dispatch_rejects_skipped_parent_before_provider_setup(monkeypatch):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")

    class RuntimeStub:
        def get_task(self, task_id):
            return {
                "task_id": task_id,
                "owner_user_id": "account-a",
                "state": "skipped",
                "steps": [],
            }

    monkeypatch.setattr(agent_api, "runtime", RuntimeStub())

    def provider_must_not_be_resolved(**kwargs):
        raise AssertionError("provider setup must not run for terminal parent tasks")

    monkeypatch.setattr(agent_api, "configured_specialist_runner", provider_must_not_be_resolved)
    response = make_client().post(
        "/agent/tasks/task-skipped/specialist-dispatch",
        headers={"Authorization": "Bearer admin-secret"},
        json={"max_concurrency": 1},
    )

    assert response.status_code == 409
    assert "Terminal tasks" in response.json()["detail"]


def test_device_heartbeat_rechecks_revocation_inside_atomic_update(tmp_path, monkeypatch):
    registry = DeviceRegistry(tmp_path / "device-heartbeat-race.sqlite3")
    pairing = registry.create_pairing("android", "CHERRY phone")
    paired = registry.complete_pairing(pairing["pairing_code"], ["device.volume.set"])

    # Simulate a token authenticated just before a concurrent revoke wins.
    monkeypatch.setattr(registry, "authenticate", lambda token: {
        "device_id": paired["device_id"], "platform": "android",
    })
    registry.revoke_device(paired["device_id"])

    with pytest.raises(AgentRuntimeError, match="not found or revoked"):
        registry.heartbeat(paired["device_id"], paired["device_token"])


def test_capability_refresh_cannot_resurrect_a_concurrently_revoked_device(tmp_path, monkeypatch):
    registry = DeviceRegistry(tmp_path / "device-capability-race.sqlite3")
    pairing = registry.create_pairing("android", "CHERRY phone")
    paired = registry.complete_pairing(pairing["pairing_code"], ["device.volume.set"])

    # Authentication can finish immediately before another request revokes the device.
    monkeypatch.setattr(registry, "authenticate", lambda token: {
        "device_id": paired["device_id"], "platform": "android",
    })
    registry.revoke_device(paired["device_id"])

    with pytest.raises(Exception, match="not found or revoked"):
        registry.update_capabilities(
            paired["device_id"], paired["device_token"], ["device.volume.set"]
        )


def test_skipped_task_with_revoked_origin_is_not_cancelled_again_on_device_claim(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "skipped-origin-revoked.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    task = agent_api.runtime.create_task(
        goal="Set phone volume",
        steps=[{
            "step_id": "volume", "capability": "device.volume.set",
            "target_platform": "android", "title": "Set volume",
            "arguments": {"volume": 40},
        }],
        origin_device_id="origin-phone",
        owner_user_id="account-a",
    )
    with sqlite3.connect(db_path) as db:
        db.execute("UPDATE agent_tasks SET state = 'skipped' WHERE task_id = ?", (task["task_id"],))

    monkeypatch.setattr(agent_api, "_authorize_device", lambda authorization: {
        "device_id": "worker-phone", "platform": "android",
        "capabilities": ["device.volume.set"], "user_id": "account-a",
    })
    monkeypatch.setattr(agent_api.devices, "list_devices", lambda user_id=None: [{
        "device_id": "origin-phone", "status": "revoked", "user_id": "account-a",
    }])

    response = make_client().post(
        f"/agent/tasks/{task['task_id']}/claim",
        headers={"Authorization": "Bearer worker-token"},
    )
    assert response.status_code == 200
    assert response.json()["step"] is None
    assert agent_api.runtime.get_task(task["task_id"])["state"] == "skipped"


def test_paired_device_can_renew_only_its_active_execution_claim(monkeypatch, tmp_path):
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "admin-secret")
    db_path = tmp_path / "claim-renewal.sqlite3"
    agent_api.devices = DeviceRegistry(db_path)
    agent_api.runtime = AgentRuntime(db_path)
    client = make_client()
    admin = {"Authorization": "Bearer admin-secret"}
    pairing = client.post(
        "/agent/devices/pairing", headers=admin,
        json={"platform": "android", "label": "CHERRY phone"},
    ).json()["pairing"]
    device = client.post(
        "/agent/devices/pair",
        json={"pairing_code": pairing["pairing_code"], "capabilities": ["device.volume.set"]},
    ).json()["device"]
    headers = {"Authorization": f"Bearer {device['device_token']}"}
    task = agent_api.runtime.create_task("Set phone volume", [{
        "step_id": "volume", "capability": "device.volume.set",
        "target_platform": "android", "title": "Set volume",
        "arguments": {"volume": 40},
    }])
    claimed = client.post(f"/agent/tasks/{task['task_id']}/claim", headers=headers)
    assert claimed.status_code == 200
    attempt = claimed.json()["step"]["attempt_count"]
    renewed = client.post(
        f"/agent/tasks/{task['task_id']}/steps/volume/renew",
        headers=headers, json={"claim_attempt": attempt},
    )
    assert renewed.status_code == 200
    assert renewed.json()["claim"]["claim_attempt"] == attempt
    stale = client.post(
        f"/agent/tasks/{task['task_id']}/steps/volume/renew",
        headers=headers, json={"claim_attempt": attempt + 1},
    )
    assert stale.status_code == 422


def test_device_step_result_request_rejects_coerced_boolean_and_attempt_types():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        agent_api.DeviceStepResultRequest(
            success="false", verified=False, claim_attempt=1,
        )
    with pytest.raises(ValidationError):
        agent_api.DeviceStepResultRequest(
            success=True, verified=False, claim_attempt=True,
        )
    with pytest.raises(ValidationError):
        agent_api.DeviceStepResultRequest(
            success=True, verified=0, claim_attempt=1,
        )


def test_device_claim_renew_request_rejects_boolean_attempt_generation():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        agent_api.DeviceClaimRenewRequest(claim_attempt=True)
