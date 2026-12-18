from __future__ import annotations

import sys
import time
import uuid
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import FastAPI
from fastapi.testclient import TestClient


def test_real_agent_api_pair_claim_and_result_contract(tmp_path, monkeypatch):
    """Exercise the real router and SQLite runtime without launching Windows apps."""
    repository_root = Path(__file__).resolve().parents[2]
    backend_path = str(repository_root / "backend")
    if backend_path not in sys.path:
        sys.path.insert(0, backend_path)

    database_path = tmp_path / "agent-api-test.sqlite3"
    monkeypatch.setenv("VOSI_AGENT_DB_PATH", str(tmp_path / "module-init.sqlite3"))
    identity_secret = "phase4-integration-identity-secret-32-bytes"
    monkeypatch.setenv("VOSI_IDENTITY_CHALLENGE_SECRET", identity_secret)
    import agent_api
    import identity_api
    from receipt_security import arguments_sha256, sign_receipt

    original_runtime = agent_api.runtime
    original_devices = agent_api.devices
    original_identity_store = identity_api.store
    original_identity_devices = identity_api.devices
    agent_api.runtime = agent_api.AgentRuntime(database_path)
    agent_api.devices = agent_api.DeviceRegistry(database_path)
    identity_api.store = identity_api.IdentityStore(database_path)
    identity_api.devices = agent_api.devices
    monkeypatch.setenv("VOSI_AGENT_TOKEN", "test-admin-token-with-sufficient-length")
    identity_email = "phase4-integration@example.test"
    identity_password = "correct-horse-battery-staple"
    _, verification_code = identity_api.store.create_account(
        identity_email, identity_password, identity_secret
    )
    identity_api.store.verify_email(identity_email, verification_code, identity_secret)

    app = FastAPI()
    app.include_router(agent_api.router)
    app.include_router(identity_api.router)

    try:
        with TestClient(app) as client:
            pairing_response = client.post(
                "/agent/devices/pairing",
                headers={"Authorization": "Bearer test-admin-token-with-sufficient-length"},
                json={"platform": "desktop", "label": "CHERRY AI CI desktop"},
            )
            assert pairing_response.status_code == 200
            pairing_code = pairing_response.json()["pairing"]["pairing_code"]
            private_key = ec.generate_private_key(ec.SECP256R1())
            private_key_pem = private_key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ).decode("ascii")
            public_key_pem = private_key.public_key().public_bytes(
                serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
            ).decode("ascii")

            complete_response = client.post(
                "/agent/devices/pair",
                json={
                    "pairing_code": pairing_code,
                    "capabilities": ["device.app.launch"],
                    "public_key_pem": public_key_pem,
                },
            )
            assert complete_response.status_code == 200
            device = complete_response.json()["device"]
            device_token = device["device_token"]
            device_headers = {"Authorization": f"Bearer {device_token}"}

            create_response = client.post(
                "/agent/tasks",
                headers={"Authorization": "Bearer test-admin-token-with-sufficient-length"},
                json={
                    "goal": "Open Notepad",
                    "steps": [{
                        "step_id": "step-notepad",
                        "title": "Launch Notepad",
                        "capability": "device.app.launch",
                        "target_platform": "desktop",
                        "arguments": {"app": "notepad"},
                    }],
                },
            )
            assert create_response.status_code == 200
            task_id = create_response.json()["task"]["task_id"]

            available_response = client.get(
                "/agent/tasks/available",
                headers=device_headers,
            )
            assert available_response.status_code == 200
            assert any(item["task_id"] == task_id for item in available_response.json()["tasks"])

            # The backend contract is task-level claim; step_id is not in this URL.
            claim_response = client.post(
                f"/agent/tasks/{task_id}/claim",
                headers=device_headers,
            )
            assert claim_response.status_code == 200
            claimed_step = claim_response.json()["step"]
            assert claimed_step["step_id"] == "step-notepad"
            assert claimed_step["arguments"] == {"app": "notepad"}
            assert claimed_step["receipt_context"] == {"account_id": ""}

            issued_at = int(time.time())
            receipt_payload = {
                "version": 1, "receipt_id": uuid.uuid4().hex,
                "account_id": claimed_step["receipt_context"]["account_id"],
                "device_id": device["device_id"], "task_id": task_id,
                "step_id": claimed_step["step_id"], "capability": claimed_step["capability"],
                "args_sha256": arguments_sha256(claimed_step["arguments"]),
                "success": True, "verified": True,
                "issued_at": issued_at, "expires_at": issued_at + 120,
                "evidence": {"verification": {"verified": True, "method": "integration-test"}},
            }
            signed_receipt = sign_receipt(receipt_payload, private_key_pem)

            result_response = client.post(
                f"/agent/tasks/{task_id}/steps/step-notepad/result",
                headers=device_headers,
                json={
                    "success": True,
                    "verified": True,
                    "receipt": signed_receipt,
                    "error": None,
                    "retryable": False,
                },
            )
            assert result_response.status_code == 200
            assert result_response.json()["task"]["state"] == "completed"

            # Reuse the consumed receipt ID on a different active task with a
            # fresh valid signature. The backend must reject the replay.
            second_task_response = client.post(
                "/agent/tasks",
                headers={"Authorization": "Bearer test-admin-token-with-sufficient-length"},
                json={
                    "goal": "Open Notepad again",
                    "steps": [{
                        "step_id": "step-notepad-2",
                        "title": "Launch Notepad again",
                        "capability": "device.app.launch",
                        "target_platform": "desktop",
                        "arguments": {"app": "notepad"},
                    }],
                },
            )
            assert second_task_response.status_code == 200
            second_task_id = second_task_response.json()["task"]["task_id"]
            second_claim = client.post(
                f"/agent/tasks/{second_task_id}/claim",
                headers=device_headers,
            )
            assert second_claim.status_code == 200
            second_step = second_claim.json()["step"]
            replay_payload = {
                **receipt_payload,
                "task_id": second_task_id,
                "step_id": second_step["step_id"],
                "issued_at": int(time.time()),
                "expires_at": int(time.time()) + 120,
            }
            replay_response = client.post(
                f"/agent/tasks/{second_task_id}/steps/{second_step['step_id']}/result",
                headers=device_headers,
                json={
                    "success": True,
                    "verified": True,
                    "receipt": sign_receipt(replay_payload, private_key_pem),
                    "error": None,
                    "retryable": False,
                },
            )
            assert replay_response.status_code == 422
            assert "already been consumed" in replay_response.json()["detail"]

            # Pair a phone as the originating device and a desktop as the
            # execution device. Both account-origin approval and the executor's
            # separate native Windows consent prompt are required.
            phone_pairing = client.post(
                "/agent/devices/pairing",
                headers={"Authorization": "Bearer test-admin-token-with-sufficient-length"},
                json={"platform": "android", "label": "CHERRY AI approval phone"},
            )
            assert phone_pairing.status_code == 200
            phone_complete = client.post(
                "/agent/devices/pair",
                json={
                    "pairing_code": phone_pairing.json()["pairing"]["pairing_code"],
                    "capabilities": ["agent.task.request"],
                },
            )
            assert phone_complete.status_code == 200
            phone_device = phone_complete.json()["device"]
            phone_headers = {"Authorization": f"Bearer {phone_device['device_token']}"}
            login_response = client.post("/identity/login", json={
                "email": identity_email,
                "password": identity_password,
            })
            assert login_response.status_code == 200
            account = login_response.json()["account"]
            account_headers = {
                "Authorization": f"Bearer {login_response.json()['access_token']}"
            }
            phone_link = client.post(
                f"/identity/devices/link?device_id={phone_device['device_id']}",
                headers={**account_headers, "X-VOSI-Device-Token": phone_device["device_token"]},
            )
            assert phone_link.status_code == 200

            keyboard_task_response = client.post(
                "/agent/tasks/request",
                headers=phone_headers,
                json={
                    "goal": "Save the current document",
                    "steps": [{
                        "step_id": "step-save",
                        "title": "Send CTRL+S to the focused app",
                        "capability": "device.keyboard.shortcut",
                        "target_platform": "desktop",
                        "arguments": {"shortcut": "CTRL+S"},
                    }],
                },
            )
            assert keyboard_task_response.status_code == 200
            keyboard_task = keyboard_task_response.json()["task"]
            assert keyboard_task["steps"][0]["state"] == "awaiting_approval"
            assert keyboard_task["steps"][0]["approval_required"] is True

            approvals_response = client.get(
                "/agent/tasks/pending-approvals",
                headers=phone_headers,
            )
            assert approvals_response.status_code == 200
            approval = next(
                item for item in approvals_response.json()["approvals"]
                if item["task_id"] == keyboard_task["task_id"]
            )
            # Approval digests are scoped to this exact task/step, not
            # merely reusable argument hashes.
            assert approval["confirmation_digest"] == agent_api._approval_digest(
                keyboard_task["task_id"], keyboard_task["steps"][0]
            )
            assert approval["confirmation_digest"] != agent_api._approval_digest(
                "different-task", keyboard_task["steps"][0]
            )
            wrong_approval = client.post(
                f"/agent/tasks/{keyboard_task['task_id']}/steps/step-save/approve-origin",
                headers=phone_headers,
                json={"confirmation_digest": "0" * 64},
            )
            assert wrong_approval.status_code == 409

            approved_response = client.post(
                f"/agent/tasks/{keyboard_task['task_id']}/steps/step-save/approve-origin",
                headers=phone_headers,
                json={"confirmation_digest": approval["confirmation_digest"]},
            )
            assert approved_response.status_code == 200
            assert approved_response.json()["task"]["steps"][0]["state"] == "ready"

            desktop_pairing = client.post(
                "/agent/devices/pairing",
                headers={"Authorization": "Bearer test-admin-token-with-sufficient-length"},
                json={"platform": "desktop", "label": "CHERRY AI keyboard executor"},
            )
            assert desktop_pairing.status_code == 200
            desktop_complete = client.post(
                "/agent/devices/pair",
                json={
                    "pairing_code": desktop_pairing.json()["pairing"]["pairing_code"],
                    "capabilities": ["device.app.launch", "device.keyboard.shortcut", "device.mouse.click", "device.mouse.scroll", "device.files.list", "device.files.preview", "device.files.create_text", "screen.observe", "screen.inspect_context"],
                },
            )
            assert desktop_complete.status_code == 200
            desktop_device = desktop_complete.json()["device"]
            desktop_headers = {"Authorization": f"Bearer {desktop_device['device_token']}"}
            desktop_link = client.post(
                f"/identity/devices/link?device_id={desktop_device['device_id']}",
                headers={**account_headers, "X-VOSI-Device-Token": desktop_device["device_token"]},
            )
            assert desktop_link.status_code == 200

            available_after_approval = client.get(
                "/agent/tasks/available",
                headers=desktop_headers,
            )
            assert any(
                item["task_id"] == keyboard_task["task_id"]
                and item["step_id"] == "step-save"
                for item in available_after_approval.json()["tasks"]
            )

            mouse_task_response = client.post(
                "/agent/tasks/request",
                headers=phone_headers,
                json={
                    "goal": "Click the requested control",
                    "steps": [
                    {
                        "step_id": "observe-screen",
                        "title": "Inspect the screen before clicking",
                        "capability": "screen.inspect_context",
                        "target_platform": "desktop",
                        "arguments": {},
                    },
                    {
                        "step_id": "step-click",
                        "title": "Click at the reviewed screen point",
                        "capability": "device.mouse.click",
                        "target_platform": "desktop",
                        "depends_on": ["observe-screen"],
                        "arguments": {
                            "x": 640, "y": 480, "button": "left",
                            "observation_session_id": "latest",
                            "window_identity": "latest",
                            "coordinate_space": "absolute_screen_pixels",
                        },
                    }],
                },
            )
            assert mouse_task_response.status_code == 200
            mouse_task = mouse_task_response.json()["task"]
            assert mouse_task["steps"][0]["state"] == "awaiting_approval"
            mouse_approvals = client.get("/agent/tasks/pending-approvals", headers=phone_headers)
            observation_approval = next(
                item for item in mouse_approvals.json()["approvals"]
                if item["task_id"] == mouse_task["task_id"] and item["step_id"] == "observe-screen"
            )
            observation_approved = client.post(
                f"/agent/tasks/{mouse_task['task_id']}/steps/observe-screen/approve-origin",
                headers=phone_headers,
                json={"confirmation_digest": observation_approval["confirmation_digest"]},
            )
            assert observation_approved.status_code == 200
            click_approval = next(
                item for item in mouse_approvals.json()["approvals"]
                if item["task_id"] == mouse_task["task_id"] and item["step_id"] == "step-click"
            )
            mouse_approved = client.post(
                f"/agent/tasks/{mouse_task['task_id']}/steps/step-click/approve-origin",
                headers=phone_headers,
                json={"confirmation_digest": click_approval["confirmation_digest"]},
            )
            assert mouse_approved.status_code == 200
            assert mouse_approved.json()["task"]["steps"][0]["state"] == "ready"
            mouse_available = client.get("/agent/tasks/available", headers=desktop_headers)
            assert any(
                item["task_id"] == mouse_task["task_id"] and item["step_id"] == "observe-screen"
                for item in mouse_available.json()["tasks"]
            )

            # The originating phone can also reject a pending mouse action;
            # rejection must prevent it from becoming available to desktop.
            rejected_mouse_response = client.post(
                "/agent/tasks/request",
                headers=phone_headers,
                json={
                    "goal": "Reject an untrusted click request",
                    "steps": [
                    {
                        "step_id": "observe-screen",
                        "title": "Inspect the screen before clicking",
                        "capability": "screen.inspect_context",
                        "target_platform": "desktop",
                        "arguments": {},
                    },
                    {
                        "step_id": "step-reject-click",
                        "title": "Potentially unsafe click",
                        "capability": "device.mouse.click",
                        "target_platform": "desktop",
                        "depends_on": ["observe-screen"],
                        "arguments": {
                            "x": 640, "y": 480, "button": "right",
                            "observation_session_id": "latest",
                            "window_identity": "latest",
                            "coordinate_space": "absolute_screen_pixels",
                        },
                    }],
                },
            )
            assert rejected_mouse_response.status_code == 200
            rejected_mouse_task = rejected_mouse_response.json()["task"]
            rejected_mouse = client.post(
                f"/agent/tasks/{rejected_mouse_task['task_id']}/steps/step-reject-click/reject-origin",
                headers=phone_headers,
            )
            assert rejected_mouse.status_code == 200
            assert rejected_mouse.json()["task"]["steps"][0]["state"] == "skipped"
            assert rejected_mouse.json()["task"]["state"] == "cancelled"
            rejected_mouse_available = client.get("/agent/tasks/available", headers=desktop_headers)
            assert not any(
                item["task_id"] == rejected_mouse_task["task_id"]
                for item in rejected_mouse_available.json()["tasks"]
            )

            # Known-folder listing is medium-risk and requires origin approval
            # plus a second native Windows confirmation at execution time.
            file_task_response = client.post(
                "/agent/tasks/request",
                headers=phone_headers,
                json={
                    "goal": "List my Documents folder",
                    "steps": [{
                        "step_id": "step-list-documents",
                        "title": "List approved Documents folder",
                        "capability": "device.files.list",
                        "target_platform": "desktop",
                        "arguments": {"root": "documents", "relative_path": "."},
                    }],
                },
            )
            assert file_task_response.status_code == 200
            file_task = file_task_response.json()["task"]
            assert file_task["steps"][0]["state"] == "awaiting_approval"
            file_approvals = client.get("/agent/tasks/pending-approvals", headers=phone_headers)
            file_approval = next(
                item for item in file_approvals.json()["approvals"]
                if item["task_id"] == file_task["task_id"]
            )
            file_approved = client.post(
                f"/agent/tasks/{file_task['task_id']}/steps/step-list-documents/approve-origin",
                headers=phone_headers,
                json={"confirmation_digest": file_approval["confirmation_digest"]},
            )
            assert file_approved.status_code == 200
            assert file_approved.json()["task"]["steps"][0]["state"] == "ready"
            file_available = client.get("/agent/tasks/available", headers=desktop_headers)
            assert any(item["task_id"] == file_task["task_id"] for item in file_available.json()["tasks"])

            preview_task_response = client.post(
                "/agent/tasks/request",
                headers=phone_headers,
                json={
                    "goal": "Preview my project notes",
                    "steps": [{
                        "step_id": "step-preview-notes",
                        "title": "Preview approved Markdown file",
                        "capability": "device.files.preview",
                        "target_platform": "desktop",
                        "arguments": {"root": "documents", "relative_path": "project-notes.md"},
                    }],
                },
            )
            assert preview_task_response.status_code == 200
            preview_task = preview_task_response.json()["task"]
            assert preview_task["steps"][0]["state"] == "awaiting_approval"
            preview_approvals = client.get("/agent/tasks/pending-approvals", headers=phone_headers)
            preview_approval = next(
                item for item in preview_approvals.json()["approvals"]
                if item["task_id"] == preview_task["task_id"]
            )
            preview_approved = client.post(
                f"/agent/tasks/{preview_task['task_id']}/steps/step-preview-notes/approve-origin",
                headers=phone_headers,
                json={"confirmation_digest": preview_approval["confirmation_digest"]},
            )
            assert preview_approved.status_code == 200
            preview_available = client.get("/agent/tasks/available", headers=desktop_headers)
            assert any(item["task_id"] == preview_task["task_id"] for item in preview_available.json()["tasks"])

            create_file_task_response = client.post(
                "/agent/tasks/request",
                headers=phone_headers,
                json={
                    "goal": "Create project notes",
                    "steps": [{
                        "step_id": "step-create-notes",
                        "title": "Create a new Markdown notes file",
                        "capability": "device.files.create_text",
                        "target_platform": "desktop",
                        "arguments": {
                            "root": "documents",
                            "relative_path": "CHERRY-notes.md",
                            "content": "# CHERRY AI notes\\nNext steps",
                        },
                    }],
                },
            )
            assert create_file_task_response.status_code == 200
            create_file_task = create_file_task_response.json()["task"]
            assert create_file_task["steps"][0]["state"] == "awaiting_approval"
            create_file_approvals = client.get("/agent/tasks/pending-approvals", headers=phone_headers)
            create_file_approval = next(
                item for item in create_file_approvals.json()["approvals"]
                if item["task_id"] == create_file_task["task_id"]
            )
            create_file_approved = client.post(
                f"/agent/tasks/{create_file_task['task_id']}/steps/step-create-notes/approve-origin",
                headers=phone_headers,
                json={"confirmation_digest": create_file_approval["confirmation_digest"]},
            )
            assert create_file_approved.status_code == 200
            create_file_available = client.get("/agent/tasks/available", headers=desktop_headers)
            assert any(item["task_id"] == create_file_task["task_id"] for item in create_file_available.json()["tasks"])

            invalid_create_file = client.post(
                "/agent/tasks/request",
                headers=phone_headers,
                json={
                    "goal": "Try to overwrite a hidden environment file",
                    "steps": [{
                        "step_id": "step-create-hidden",
                        "title": "Unsafe hidden file creation",
                        "capability": "device.files.create_text",
                        "target_platform": "desktop",
                        "arguments": {
                            "root": "documents",
                            "relative_path": ".env",
                            "content": "API_KEY=not-a-real-key",
                        },
                    }],
                },
            )
            assert invalid_create_file.status_code == 422

            invalid_preview = client.post(
                "/agent/tasks/request",
                headers=phone_headers,
                json={
                    "goal": "Preview an unsafe file",
                    "steps": [{
                        "step_id": "step-preview-unsafe",
                        "title": "Attempt to preview environment secrets",
                        "capability": "device.files.preview",
                        "target_platform": "desktop",
                        "arguments": {"root": "documents", "relative_path": ".env"},
                    }],
                },
            )
            assert invalid_preview.status_code == 422

            screen_task_response = client.post(
                "/agent/tasks/request",
                headers=phone_headers,
                json={
                    "goal": "Observe the foreground application",
                    "steps": [{
                        "step_id": "step-screen-observe",
                        "title": "Read visible accessible UI labels",
                        "capability": "screen.observe",
                        "target_platform": "desktop",
                        "arguments": {},
                    }],
                },
            )
            assert screen_task_response.status_code == 200
            screen_task = screen_task_response.json()["task"]
            assert screen_task["steps"][0]["state"] == "awaiting_approval"
            screen_approvals = client.get("/agent/tasks/pending-approvals", headers=phone_headers)
            screen_approval = next(
                item for item in screen_approvals.json()["approvals"]
                if item["task_id"] == screen_task["task_id"]
            )
            screen_approved = client.post(
                f"/agent/tasks/{screen_task['task_id']}/steps/step-screen-observe/approve-origin",
                headers=phone_headers,
                json={"confirmation_digest": screen_approval["confirmation_digest"]},
            )
            assert screen_approved.status_code == 200
            screen_available = client.get("/agent/tasks/available", headers=desktop_headers)
            assert any(item["task_id"] == screen_task["task_id"] for item in screen_available.json()["tasks"])

            # Natural-language task planning must authenticate the paired
            # phone and preserve its account owner on the durable task.
            import planner
            monkeypatch.setattr(
                planner, "_call_model",
                lambda _request: {
                    "plan": {
                        "goal": "Open Notepad",
                        "intent": "actionable",
                        "steps": [{
                            "step_id": "plan-notepad",
                            "capability": "device.app.launch",
                            "target_platform": "desktop",
                            "title": "Open Notepad",
                            "arguments": {"app": "notepad"},
                        }],
                    },
                    "decomposition": {
                        "goal": "Open Notepad",
                        "intent": "actionable",
                        "steps": [{
                            "step_id": "plan-notepad",
                            "title": "Open Notepad",
                            "capability": "device.app.launch",
                            "target_platform": "desktop",
                            "arguments": {"app": "notepad"},
                            "depends_on": [],
                            "expected_outcome": "Notepad opens on the paired desktop",
                        }],
                    },
                },
            )
            planned_response = client.post(
                "/agent/tasks/plan",
                headers=phone_headers,
                json={"request": "Open Notepad on my PC"},
            )
            assert planned_response.status_code == 200
            planned_task = planned_response.json()["task"]
            assert planned_task["origin_device_id"] == phone_complete.json()["device"]["device_id"]
            assert planned_task["owner_user_id"] == account["user_id"]
            planned_available = client.get("/agent/tasks/available", headers=desktop_headers)
            assert any(item["task_id"] == planned_task["task_id"] for item in planned_available.json()["tasks"])

            invalid_screen_args = client.post(
                "/agent/tasks/request",
                headers=phone_headers,
                json={
                    "goal": "Attempt screen capture with extra arguments",
                    "steps": [{
                        "step_id": "step-screen-invalid",
                        "title": "Invalid screen observation",
                        "capability": "screen.observe",
                        "target_platform": "desktop",
                        "arguments": {"monitor": 2},
                    }],
                },
            )
            assert invalid_screen_args.status_code == 422

            traversal_response = client.post(
                "/agent/tasks/request",
                headers=phone_headers,
                json={
                    "goal": "Try to list outside Documents",
                    "steps": [{
                        "step_id": "step-invalid-path",
                        "title": "Invalid folder traversal",
                        "capability": "device.files.list",
                        "target_platform": "desktop",
                        "arguments": {"root": "documents", "relative_path": "../Desktop"},
                    }],
                },
            )
            assert traversal_response.status_code == 422

    finally:
        agent_api.runtime = original_runtime
        agent_api.devices = original_devices
        identity_api.store = original_identity_store
        identity_api.devices = original_identity_devices
        if backend_path in sys.path:
            sys.path.remove(backend_path)
