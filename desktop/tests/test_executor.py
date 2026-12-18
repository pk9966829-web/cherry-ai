from __future__ import annotations

from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from desktop.executor import (
    ApiError,
    AuthenticationError,
    DesktopExecutor,
    ExecutorError,
    SUPPORTED_CAPABILITIES,
    UnsupportedCapability,
)


class MemoryCredentials:
    def __init__(self) -> None:
        self.token = None
        self.device_id = None
        self.signing_key = None

    def load_signing_key(self):
        return self.signing_key

    def save_signing_key(self, private_key_pem: str) -> None:
        self.signing_key = private_key_pem

    def load(self):
        return self.token, self.device_id

    def save(self, token: str, device_id: str) -> None:
        self.token = token
        self.device_id = device_id

    def clear(self) -> None:
        self.token = None
        self.device_id = None
        self.signing_key = None


class FakeResponse:
    def __init__(self, status_code: int, payload: dict[str, Any]) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, responses: list[FakeResponse]) -> None:
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, headers=None, json=None, timeout=None):
        self.calls.append({
            "method": method,
            "url": url,
            "headers": headers or {},
            "json": json,
            "timeout": timeout,
        })
        if not self.responses:
            raise AssertionError("Unexpected HTTP request.")
        return self.responses.pop(0)


def make_executor(responses=None):
    credentials = MemoryCredentials()
    credentials.save("device-secret", "device-123")
    private_key = ec.generate_private_key(ec.SECP256R1())
    credentials.save_signing_key(private_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii"))
    session = FakeSession(responses or [])
    executor = DesktopExecutor(
        base_url="http://127.0.0.1:8000",
        session=session,
        credential_store=credentials,
        poll_interval=1,
        heartbeat_interval=10,
        verification_timeout=0.5,
    )
    return executor, session, credentials


def test_pairing_uses_admin_only_for_pairing_code_and_saves_device_token():
    credentials = MemoryCredentials()
    session = FakeSession([
        FakeResponse(200, {"success": True, "pairing": {"pairing_code": "p" * 32}}),
        FakeResponse(200, {"success": True, "device": {
            "device_id": "desktop-123",
            "device_token": "device-secret",
            "platform": "desktop",
            "capabilities": list(SUPPORTED_CAPABILITIES),
        }}),
    ])
    executor = DesktopExecutor(
        base_url="http://127.0.0.1:8000",
        session=session,
        credential_store=credentials,
    )

    device = executor.pair_device("admin-secret")

    assert device["device_id"] == "desktop-123"
    assert credentials.token == "device-secret"
    assert credentials.device_id == "desktop-123"
    assert credentials.signing_key
    assert session.calls[1]["json"]["public_key_pem"].startswith("-----BEGIN PUBLIC KEY-----")
    assert session.calls[0]["headers"]["Authorization"] == "Bearer admin-secret"
    assert "Authorization" not in session.calls[1]["headers"]
    assert session.calls[1]["json"]["pairing_code"] == "p" * 32
    assert session.calls[1]["json"]["capabilities"] == list(SUPPORTED_CAPABILITIES)


def test_available_claim_and_result_use_actual_backend_routes(monkeypatch):
    executor, session, _ = make_executor([
        FakeResponse(200, {"success": True, "tasks": [{
            "task_id": "task-1", "step_id": "step-1", "capability": "device.app.launch"
        }]}),
        FakeResponse(200, {"success": True, "step": {
            "step_id": "step-1",
            "capability": "device.app.launch",
            "arguments": {"app": "notepad"},
            "target_platform": "desktop",
            "receipt_context": {"account_id": "account-1"},
        }}),
        FakeResponse(200, {"success": True, "task": {"state": "completed"}}),
    ])
    monkeypatch.setattr(
        "desktop.executor.route_local_command",
        lambda command: {"success": True, "understanding": "Opened Notepad."},
    )
    monkeypatch.setattr(
        executor, "_verify",
        lambda specification, before_volume=None, local_result=None: {"verified": True, "method": "test-process-check"},
    )

    processed = executor.poll_once()

    assert processed == 1
    assert [call["url"].replace("http://127.0.0.1:8000", "") for call in session.calls] == [
        "/agent/tasks/available",
        "/agent/tasks/task-1/claim",
        "/agent/tasks/task-1/steps/step-1/result",
    ]
    result_payload = session.calls[2]["json"]
    assert result_payload["success"] is True
    assert result_payload["verified"] is True
    assert result_payload["receipt"]["version"] == 1
    assert result_payload["receipt"]["account_id"] == "account-1"
    assert result_payload["receipt"]["device_id"] == "device-123"
    assert result_payload["receipt"]["signature"]


def test_long_running_desktop_action_renews_its_claim(monkeypatch):
    executor, session, _ = make_executor([
        FakeResponse(200, {"success": True, "lease": {
            "task_id": "task-long", "step_id": "step-long", "claimed_by": "device-123",
        }}),
    ])
    executor.lease_heartbeat_interval = 0.01
    called = []

    def execute(_step):
        import time
        time.sleep(0.04)
        return {"success": True, "verified": True}

    monkeypatch.setattr(executor, "execute_step", execute)
    outcome, lease_lost = executor._execute_with_lease_heartbeat(
        "task-long", {"step_id": "step-long", "capability": "device.app.launch"},
    )
    assert outcome["success"] is True
    assert lease_lost is False
    assert len(session.calls) >= 1
    assert session.calls[0]["url"].endswith(
        "/agent/tasks/task-long/steps/step-long/lease"
    )


def test_temporary_backend_failure_retries_desktop_lease_renewal(monkeypatch):
    executor, session, _ = make_executor([
        FakeResponse(503, {"detail": "temporarily unavailable"}),
        FakeResponse(200, {"success": True, "lease": {
            "task_id": "task-long", "step_id": "step-long", "claimed_by": "device-123",
        }}),
    ])
    executor.lease_heartbeat_interval = 0.01

    def execute(_step):
        import time
        time.sleep(0.05)
        return {"success": True, "verified": True}

    monkeypatch.setattr(executor, "execute_step", execute)
    outcome, lease_lost = executor._execute_with_lease_heartbeat(
        "task-long", {"step_id": "step-long", "capability": "device.app.launch"},
    )
    assert outcome["success"] is True
    assert lease_lost is False
    assert len(session.calls) >= 2


def test_rejected_lease_prevents_desktop_success_receipt(monkeypatch):
    from desktop.executor import ApiError
    executor, session, _ = make_executor([
        FakeResponse(409, {"detail": "claim expired"}),
    ])
    executor.lease_heartbeat_interval = 0.01
    import time

    def execute(_step):
        time.sleep(0.04)
        return {"success": True, "verified": True}

    monkeypatch.setattr(executor, "execute_step", execute)
    outcome, lease_lost = executor._execute_with_lease_heartbeat(
        "task-long", {"step_id": "step-long", "capability": "device.app.launch"},
    )
    assert outcome["success"] is True
    assert lease_lost is True
    assert len(session.calls) == 1


def test_poll_does_not_submit_success_after_worker_lease_is_lost(monkeypatch):
    executor, session, _ = make_executor([
        FakeResponse(200, {"success": True, "tasks": [{
            "task_id": "task-long", "step_id": "step-long", "capability": "device.app.launch",
        }]}),
        FakeResponse(200, {"success": True, "step": {
            "step_id": "step-long", "capability": "device.app.launch",
            "arguments": {"app": "notepad"}, "target_platform": "desktop",
        }}),
    ])
    monkeypatch.setattr(
        executor, "_execute_with_lease_heartbeat",
        lambda _task_id, _step: ({"success": True, "verified": True}, True),
    )
    assert executor.poll_once() == 1
    paths = [call["url"].replace("http://127.0.0.1:8000", "") for call in session.calls]
    assert paths == ["/agent/tasks/available", "/agent/tasks/task-long/claim"]
    assert not any(path.endswith("/result") for path in paths)


def test_claim_endpoint_does_not_include_step_id_in_path():
    executor, session, _ = make_executor([
        FakeResponse(200, {"success": True, "step": None}),
    ])

    assert executor.claim_step("task-2") is None
    assert session.calls[0]["url"].endswith("/agent/tasks/task-2/claim")


def test_unknown_capability_is_rejected_without_local_execution(monkeypatch):
    executor, _, _ = make_executor()
    called = False

    def forbidden(_command):
        nonlocal called
        called = True
        return {"success": True}

    monkeypatch.setattr("desktop.executor.route_local_command", forbidden)
    outcome = executor.execute_step({
        "capability": "device.pc.shutdown",
        "arguments": {},
    })

    assert called is False
    assert outcome["success"] is False
    assert outcome["verified"] is False
    assert "Unsupported desktop capability" in outcome["error"]


def test_app_launch_requires_fixed_alias():
    executor, _, _ = make_executor()
    command, verification = executor._build_command({
        "capability": "device.app.launch",
        "arguments": {"app": "notepad"},
    })
    assert command == "open notepad"
    assert verification["process_name"] == "notepad.exe"

    with pytest.raises(UnsupportedCapability):
        executor._build_command({
            "capability": "device.app.launch",
            "arguments": {"app": "powershell"},
        })


def test_browser_requires_https_and_no_embedded_credentials():
    executor, _, _ = make_executor()
    command, _ = executor._build_command({
        "capability": "device.browser.open_url",
        "arguments": {"url": "https://example.com/path"},
    })
    assert command == "open https://example.com/path"

    for url in ("http://example.com", "https://user:pass@example.com", "not-a-url"):
        with pytest.raises(UnsupportedCapability):
            executor._build_command({
                "capability": "device.browser.open_url",
                "arguments": {"url": url},
            })


def test_volume_set_is_bounded_and_mapped_to_existing_router():
    executor, _, _ = make_executor()
    command, spec = executor._build_command({
        "capability": "device.volume.set",
        "arguments": {"percent": 35},
    })
    assert command == "set volume to 35%"
    assert spec["percent"] == 35

    with pytest.raises(UnsupportedCapability):
        executor._build_command({
            "capability": "device.volume.set",
            "arguments": {"percent": 101},
        })


def test_browser_dispatch_is_not_claimed_verified_without_browser_evidence(monkeypatch):
    executor, _, _ = make_executor()
    monkeypatch.setattr(
        "desktop.executor.route_local_command",
        lambda command: {"success": True, "understanding": command},
    )
    monkeypatch.setattr(executor, "_process_exists", lambda process_name, url=None: False)

    outcome = executor.execute_step({
        "capability": "device.browser.open_url",
        "arguments": {"url": "https://example.com"},
    })

    assert outcome["success"] is True
    assert outcome["verified"] is False
    assert "could not be independently confirmed" in outcome["error"]


def test_401_is_a_fatal_device_authentication_error():
    executor, _, _ = make_executor([
        FakeResponse(401, {"detail": "Invalid or revoked device token."}),
    ])
    with pytest.raises(AuthenticationError):
        executor.heartbeat_once()


def test_device_token_is_used_for_heartbeat_not_admin_token():
    executor, session, _ = make_executor([
        FakeResponse(200, {"success": True, "device": {"status": "online"}}),
    ])

    device = executor.heartbeat_once()

    assert device["status"] == "online"
    assert session.calls[0]["headers"]["Authorization"] == "Bearer device-secret"
    assert "admin" not in session.calls[0]["headers"]["Authorization"].lower()



def test_volume_action_rejects_mute_without_dispatch(monkeypatch):
    executor, _, _ = make_executor()
    called = False

    def forbidden(_command):
        nonlocal called
        called = True
        return {"success": True}

    monkeypatch.setattr("desktop.executor.route_local_command", forbidden)
    outcome = executor.execute_step({
        "capability": "device.volume.action",
        "arguments": {"action": "mute"},
    })

    assert called is False
    assert outcome["success"] is False
    assert outcome["verified"] is False
    assert "mute/unmute is not dispatched" in outcome["error"]


def test_remote_http_backend_url_is_rejected():
    with pytest.raises(ExecutorError):
        DesktopExecutor(
            base_url="http://api.example.com",
            session=FakeSession([]),
            credential_store=MemoryCredentials(),
        )


def test_browser_and_power_capabilities_are_not_over_advertised():
    assert "device.app.launch" in SUPPORTED_CAPABILITIES
    assert "device.browser.open_url" in SUPPORTED_CAPABILITIES
    assert "device.keyboard.shortcut" in SUPPORTED_CAPABILITIES
    assert "device.keyboard.type_text" in SUPPORTED_CAPABILITIES
    assert "device.mouse.click" in SUPPORTED_CAPABILITIES
    assert "device.mouse.scroll" in SUPPORTED_CAPABILITIES
    assert "device.files.list" in SUPPORTED_CAPABILITIES
    assert "device.files.preview" in SUPPORTED_CAPABILITIES
    assert "device.files.create_text" in SUPPORTED_CAPABILITIES
    assert "screen.observe" in SUPPORTED_CAPABILITIES
    assert "device.pc.shutdown" not in SUPPORTED_CAPABILITIES
    assert "device.timer.create" not in SUPPORTED_CAPABILITIES



def test_poll_skips_claimed_step_when_advertisement_is_stale(monkeypatch):
    executor, session, _ = make_executor([
        FakeResponse(200, {"success": True, "tasks": [{
            "task_id": "task-1", "step_id": "step-advertised"
        }]}),
        FakeResponse(200, {"success": True, "step": {
            "step_id": "step-now-claimed",
            "capability": "device.app.launch",
            "arguments": {"app": "notepad"},
            "target_platform": "desktop",
        }}),
    ])
    called = False

    def forbidden(_step):
        nonlocal called
        called = True
        return {"success": True, "verified": True}

    monkeypatch.setattr(executor, "execute_step", forbidden)

    assert executor.poll_once() == 0
    assert called is False
    # The executor must not submit a receipt for a different step.
    assert len(session.calls) == 2


def test_poll_does_not_start_action_if_stop_arrives_during_claim(monkeypatch):
    executor, session, _ = make_executor([
        FakeResponse(200, {"success": True, "tasks": [{
            "task_id": "task-1", "step_id": "step-1"
        }]}),
        FakeResponse(200, {"success": True, "step": {
            "step_id": "step-1",
            "capability": "device.app.launch",
            "arguments": {"app": "notepad"},
            "target_platform": "desktop",
        }}),
    ])
    called = False

    def stop_during_claim(task_id):
        executor.stop_event.set()
        return {
            "step_id": "step-1",
            "capability": "device.app.launch",
            "arguments": {"app": "notepad"},
            "target_platform": "desktop",
        }

    def forbidden(_step):
        nonlocal called
        called = True
        return {"success": True, "verified": True}

    monkeypatch.setattr(executor, "claim_step", stop_during_claim)
    monkeypatch.setattr(executor, "execute_step", forbidden)

    assert executor.poll_once() == 0
    assert called is False
    # Only the available-task request is sent because claim_step is stubbed.
    assert len(session.calls) == 1



def test_execute_step_never_dispatches_after_stop_request(monkeypatch):
    executor, _, _ = make_executor()
    executor.stop_event.set()
    called = False

    def forbidden(_command):
        nonlocal called
        called = True
        return {"success": True}

    monkeypatch.setattr("desktop.executor.route_local_command", forbidden)

    outcome = executor.execute_step({
        "capability": "device.app.launch",
        "arguments": {"app": "notepad"},
    })

    assert called is False
    assert outcome["success"] is False
    assert outcome["verified"] is False
    assert "stop was requested" in outcome["error"]



def test_keyboard_capabilities_are_advertised_only_with_bounded_contract():
    assert "device.keyboard.shortcut" in SUPPORTED_CAPABILITIES
    assert "device.keyboard.type_text" in SUPPORTED_CAPABILITIES
    executor, _, _ = make_executor()
    command, spec = executor._build_command({
        "capability": "device.keyboard.shortcut",
        "arguments": {"shortcut": "CTRL+SHIFT+T"},
    })
    assert command == "approved shortcut CTRL+SHIFT+T"
    assert spec["kind"] == "keyboard_shortcut"

    with pytest.raises(UnsupportedCapability):
        executor._build_command({
            "capability": "device.keyboard.shortcut",
            "arguments": {"shortcut": "ALT+F4"},
        })


def test_keyboard_text_rejects_control_characters_and_oversized_input():
    executor, _, _ = make_executor()
    with pytest.raises(UnsupportedCapability):
        executor._build_command({
            "capability": "device.keyboard.type_text",
            "arguments": {"text": "hello\nworld"},
        })
    with pytest.raises(UnsupportedCapability):
        executor._build_command({
            "capability": "device.keyboard.type_text",
            "arguments": {"text": "x" * 501},
        })
    with pytest.raises(UnsupportedCapability):
        executor._build_command({
            "capability": "device.keyboard.type_text",
            "arguments": {"text": "😀" * 501},
        })


def test_keyboard_execution_uses_local_approval_bridge_not_command_router(monkeypatch):
    executor, _, _ = make_executor()
    called = []
    monkeypatch.setattr(
        executor, "_dispatch_approved_keyboard",
        lambda kind, value: called.append((kind, value)) or {
            "success": True,
            "accepted_events": 4,
            "target_window": "Notepad",
            "method": "test-native-approval",
        },
    )
    monkeypatch.setattr(
        "desktop.executor.route_local_command",
        lambda _command: pytest.fail("Keyboard input must not pass through the command router."),
    )

    outcome = executor.execute_step({
        "capability": "device.keyboard.shortcut",
        "arguments": {"shortcut": "CTRL+S"},
    })

    assert called == [("shortcut", "CTRL+S")]
    assert outcome["success"] is True
    assert outcome["verified"] is True
    assert outcome["receipt"]["verification"]["method"] == "windows_sendinput_delivery_acknowledgement"
    assert "not the target application's processing or saving" in outcome["receipt"]["verification"]["detail"]


def test_keyboard_native_dispatch_rejects_non_windows_without_sending(monkeypatch):
    executor, _, _ = make_executor()
    monkeypatch.setattr("desktop.executor._is_windows_platform", lambda: False)
    with pytest.raises(UnsupportedCapability, match="only on Windows"):
        executor._dispatch_approved_keyboard("shortcut", "CTRL+S")



def test_mouse_capabilities_require_fresh_task_observation_binding(monkeypatch):
    executor, _, _ = make_executor()
    executor._active_task_id = "task-1"
    monkeypatch.setattr(executor, "_validate_mouse_observation", lambda *args: {"session_id": args[0]})
    session_id = "a" * 32
    window_identity = "b" * 24
    assert "device.mouse.click" in SUPPORTED_CAPABILITIES
    assert "device.mouse.scroll" in SUPPORTED_CAPABILITIES
    _, click = executor._build_command({
        "capability": "device.mouse.click",
        "arguments": {"x": 640, "y": 480, "button": "left", "observation_session_id": session_id, "window_identity": window_identity, "coordinate_space": "absolute_screen_pixels"},
    })
    assert click == {"kind": "mouse_click", "x": 640, "y": 480, "button": "left", "observation_session_id": session_id, "window_identity": window_identity, "coordinate_space": "absolute_screen_pixels"}
    _, scroll = executor._build_command({
        "capability": "device.mouse.scroll",
        "arguments": {"x": 640, "y": 480, "delta": -240, "observation_session_id": session_id, "window_identity": window_identity, "coordinate_space": "absolute_screen_pixels"},
    })
    assert scroll == {"kind": "mouse_scroll", "x": 640, "y": 480, "delta": -240, "observation_session_id": session_id, "window_identity": window_identity, "coordinate_space": "absolute_screen_pixels"}
    for arguments in (
        {"x": 640, "y": 480, "button": "left"},
        {"x": -1, "y": 2, "button": "left", "observation_session_id": session_id, "window_identity": window_identity, "coordinate_space": "absolute_screen_pixels"},
        {"x": 2, "y": 2, "button": "middle", "observation_session_id": session_id, "window_identity": window_identity, "coordinate_space": "absolute_screen_pixels"},
        {"x": 2, "y": 2, "button": "left", "double": True, "observation_session_id": session_id, "window_identity": window_identity, "coordinate_space": "absolute_screen_pixels"},
    ):
        with pytest.raises(UnsupportedCapability):
            executor._build_command({"capability": "device.mouse.click", "arguments": arguments})
    for delta in (0, 1, 1440, -1320, True):
        with pytest.raises(UnsupportedCapability):
            executor._build_command({
                "capability": "device.mouse.scroll",
                "arguments": {"x": 2, "y": 2, "delta": delta, "observation_session_id": session_id, "window_identity": window_identity, "coordinate_space": "absolute_screen_pixels"},
            })
    with pytest.raises(UnsupportedCapability):
        executor._build_command({
            "capability": "device.mouse.scroll",
            "arguments": {"x": 2, "y": 2, "delta": 120, "repeat": 2, "observation_session_id": session_id, "window_identity": window_identity, "coordinate_space": "absolute_screen_pixels"},
        })


def test_mouse_dispatch_rejects_non_windows_without_sending(monkeypatch):
    executor, _, _ = make_executor()
    monkeypatch.setattr("desktop.executor._is_windows_platform", lambda: False)
    with pytest.raises(UnsupportedCapability, match="only on Windows"):
        executor._dispatch_approved_mouse("click", 10, 10, "left", "a" * 32, "b" * 24)


def test_screen_observation_is_advertised_and_has_no_arguments():
    executor, _, _ = make_executor()
    assert "screen.observe" in SUPPORTED_CAPABILITIES
    _, spec = executor._build_command({
        "capability": "screen.observe",
        "arguments": {},
    })
    assert spec == {"kind": "screen_observe"}
    with pytest.raises(UnsupportedCapability):
        executor._build_command({
            "capability": "screen.observe",
            "arguments": {"window": "some other app"},
        })


def test_screen_observation_dispatch_requires_windows(monkeypatch):
    executor, _, _ = make_executor()
    monkeypatch.setattr("desktop.executor._is_windows_platform", lambda: False)
    with pytest.raises(UnsupportedCapability, match="only on Windows"):
        executor._dispatch_approved_screen_observation()


def test_screen_observation_receipt_contains_bounded_accessible_ui_only(monkeypatch):
    executor, _, _ = make_executor()
    monkeypatch.setattr(
        executor, "_dispatch_approved_screen_observation",
        lambda: {"success": True, "observation": {
            "window_title": "Notepad", "control_count": 1,
            "controls": [{"class": "Button", "text": "Save"}],
        }},
    )
    monkeypatch.setattr(
        executor, "_verify",
        lambda specification, before_volume=None, local_result=None: {
            "verified": True, "method": "test-accessible-ui",
        },
    )
    outcome = executor.execute_step({
        "capability": "screen.observe",
        "arguments": {},
    })
    assert outcome["success"] is True
    assert outcome["verified"] is True
    assert outcome["receipt"]["local_result"]["observation"]["controls"][0]["text"] == "Save"


def test_create_text_file_requires_known_root_relative_txt_or_markdown():
    executor, _, _ = make_executor()
    assert "device.files.create_text" in SUPPORTED_CAPABILITIES
    _, spec = executor._build_command({
        "capability": "device.files.create_text",
        "arguments": {
            "root": "documents", "relative_path": "notes.md",
            "content": "# Notes",
        },
    })
    assert spec == {
        "kind": "files_create_text", "root": "documents",
        "relative_path": "notes.md", "content": "# Notes",
    }
    for arguments in (
        {"root": "documents", "relative_path": "../notes.md", "content": "x"},
        {"root": "documents", "relative_path": "C:notes.md", "content": "x"},
        {"root": "documents", "relative_path": "api_token.md", "content": "x"},
        {"root": "documents", "relative_path": "notes.pdf", "content": "x"},
        {"root": "documents", "relative_path": "notes.md", "content": "x" * 4001},
        {"root": "documents", "relative_path": "notes.md", "content": "x", "overwrite": True},
    ):
        with pytest.raises(UnsupportedCapability):
            executor._build_command({"capability": "device.files.create_text", "arguments": arguments})


def test_create_text_file_dispatch_requires_windows(monkeypatch):
    executor, _, _ = make_executor()
    monkeypatch.setattr("desktop.executor._is_windows_platform", lambda: False)
    with pytest.raises(UnsupportedCapability, match="only on Windows"):
        executor._dispatch_approved_file_create("documents", "notes.md", "hello")


def test_create_text_file_uses_approval_bridge_and_hash_receipt(monkeypatch):
    executor, _, _ = make_executor()
    monkeypatch.setattr(
        executor, "_dispatch_approved_file_create",
        lambda root, relative_path, content: {
            "success": True,
            "created_file": {"target": f"{root}/{relative_path}", "sha256": "a" * 64},
        },
    )
    monkeypatch.setattr(
        executor, "_verify",
        lambda specification, before_volume=None, local_result=None: {
            "verified": True, "method": "test-created-file-hash",
        },
    )
    monkeypatch.setattr(
        "desktop.executor.route_local_command",
        lambda _command: pytest.fail("File creation must not pass through the command router."),
    )
    outcome = executor.execute_step({
        "capability": "device.files.create_text",
        "arguments": {"root": "documents", "relative_path": "notes.md", "content": "hello"},
    })
    assert outcome["success"] is True
    assert outcome["verified"] is True
    assert outcome["receipt"]["local_result"]["created_file"]["sha256"] == "a" * 64


def test_file_preview_requires_supported_relative_text_file():
    executor, _, _ = make_executor()
    assert "device.files.preview" in SUPPORTED_CAPABILITIES
    _, spec = executor._build_command({
        "capability": "device.files.preview",
        "arguments": {"root": "documents", "relative_path": "notes.md"},
    })
    assert spec == {"kind": "files_preview", "root": "documents", "relative_path": "notes.md"}
    for arguments in (
        {"root": "documents", "relative_path": "../notes.md"},
        {"root": "documents", "relative_path": "C:notes.md"},
        {"root": "documents", "relative_path": "notes:stream.md"},
        {"root": "documents", "relative_path": ".env"},
        {"root": "documents", "relative_path": "api_token.txt"},
        {"root": "documents", "relative_path": "image.png"},
    ):
        with pytest.raises(UnsupportedCapability):
            executor._build_command({"capability": "device.files.preview", "arguments": arguments})


def test_file_preview_dispatch_requires_windows(monkeypatch):
    executor, _, _ = make_executor()
    monkeypatch.setattr("desktop.executor._is_windows_platform", lambda: False)
    with pytest.raises(UnsupportedCapability, match="only on Windows"):
        executor._dispatch_approved_file_preview("documents", "notes.txt")


def test_file_preview_uses_local_approval_and_returns_bounded_preview(monkeypatch):
    executor, _, _ = make_executor()
    monkeypatch.setattr(
        executor, "_dispatch_approved_file_preview",
        lambda root, relative_path: {"success": True, "preview": {
            "root": root, "relative_path": relative_path,
            "preview": "safe text", "preview_chars": 9,
        }},
    )
    monkeypatch.setattr(
        executor, "_verify",
        lambda specification, before_volume=None, local_result=None: {
            "verified": True, "method": "test-preview-readback",
        },
    )
    outcome = executor.execute_step({
        "capability": "device.files.preview",
        "arguments": {"root": "documents", "relative_path": "notes.md"},
    })
    assert outcome["success"] is True
    assert outcome["verified"] is True
    assert outcome["receipt"]["local_result"]["preview"]["preview"] == "safe text"


def test_file_listing_requires_a_known_root_and_relative_path():
    executor, _, _ = make_executor()
    assert "device.files.list" in SUPPORTED_CAPABILITIES
    _, spec = executor._build_command({
        "capability": "device.files.list",
        "arguments": {"root": "documents", "relative_path": "Projects"},
    })
    assert spec == {"kind": "files_list", "root": "documents", "relative_path": "Projects"}
    for arguments in (
        {"root": "system", "relative_path": "."},
        {"root": "documents", "relative_path": "../Desktop"},
        {"root": "documents", "relative_path": "C:\\\\Windows"},
    ):
        with pytest.raises(UnsupportedCapability):
            executor._build_command({"capability": "device.files.list", "arguments": arguments})


def test_file_listing_dispatch_requires_windows(monkeypatch):
    executor, _, _ = make_executor()
    monkeypatch.setattr("desktop.executor._is_windows_platform", lambda: False)
    with pytest.raises(UnsupportedCapability, match="only on Windows"):
        executor._dispatch_approved_file_list("documents", ".")


def test_file_listing_uses_approval_bridge_and_returns_metadata_only(monkeypatch):
    executor, _, _ = make_executor()
    monkeypatch.setattr(
        executor, "_dispatch_approved_file_list",
        lambda root, relative_path: {
            "success": True,
            "listing": {
                "root": root, "relative_path": relative_path,
                "entries": [{"name": "notes.txt", "kind": "file", "size_bytes": 12}],
            },
        },
    )
    monkeypatch.setattr(
        executor, "_verify",
        lambda specification, before_volume=None, local_result=None: {
            "verified": True, "method": "test-directory-enumeration",
        },
    )
    monkeypatch.setattr(
        "desktop.executor.route_local_command",
        lambda _command: pytest.fail("File listing must not pass through the command router."),
    )

    outcome = executor.execute_step({
        "capability": "device.files.list",
        "arguments": {"root": "documents", "relative_path": "."},
    })

    assert outcome["success"] is True
    assert outcome["verified"] is True
    assert outcome["receipt"]["local_result"]["listing"]["entries"][0]["name"] == "notes.txt"


def test_file_listing_verification_reports_metadata_only(monkeypatch):
    executor, _, _ = make_executor()
    monkeypatch.setattr(
        "desktop.file_access.list_known_folder",
        lambda *_args: (_ for _ in ()).throw(OSError("unavailable")),
    )
    result = executor._verify({
        "kind": "files_list",
        "root": "documents",
        "relative_path": ".",
    })
    assert result["verified"] is False
    assert result["method"] == "known_folder_directory_enumeration"


def test_mouse_receipt_reports_delivery_only_not_application_outcome():
    executor, _, _ = make_executor()
    receipt = executor._verify({"kind": "mouse_click", "x": 10, "y": 10, "button": "left"})
    assert receipt["verified"] is True
    assert receipt["method"] == "windows_mouse_event_delivery_acknowledgement"
    assert "not the target application's response" in receipt["detail"]


def test_visual_screen_capture_ocr_is_registered_and_has_no_model_supplied_arguments():
    executor, _, _ = make_executor()
    assert "screen.capture_ocr" in SUPPORTED_CAPABILITIES
    command, specification = executor._build_command({
        "capability": "screen.capture_ocr",
        "arguments": {},
    })
    assert "local OCR" in command
    assert specification == {"kind": "screen_capture_ocr"}
    with pytest.raises(UnsupportedCapability):
        executor._build_command({
            "capability": "screen.capture_ocr",
            "arguments": {"window_title": "another app"},
        })


def test_ui_automation_capabilities_require_fresh_opaque_element_ids():
    executor, _, _ = make_executor()
    assert "screen.inspect_elements" in SUPPORTED_CAPABILITIES
    assert "device.ui.click_element" in SUPPORTED_CAPABILITIES

    command, specification = executor._build_command({
        "capability": "screen.inspect_elements",
        "arguments": {},
    })
    assert "UI Automation" in command
    assert specification == {"kind": "screen_inspect_elements"}

    element_id = "a" * 20
    command, specification = executor._build_command({
        "capability": "device.ui.click_element",
        "arguments": {"element_id": element_id},
    })
    assert element_id in command
    assert specification == {"kind": "ui_click_element", "element_id": element_id}

    for invalid in ["", "A" * 20, "a" * 19, "a" * 21, "g" * 20]:
        with pytest.raises(UnsupportedCapability):
            executor._build_command({
                "capability": "device.ui.click_element",
                "arguments": {"element_id": invalid},
            })


def test_capability_sync_refreshes_existing_paired_device_without_repair():
    executor, session, _ = make_executor([
        FakeResponse(200, {"success": True, "device": {
            "device_id": "device-123",
            "platform": "desktop",
            "capabilities": list(SUPPORTED_CAPABILITIES),
        }}),
    ])
    result = executor.sync_capabilities_once()
    assert result["device_id"] == "device-123"
    assert set(result["capabilities"]) == set(SUPPORTED_CAPABILITIES)
    assert session.calls[0]["method"] == "PUT"
    assert session.calls[0]["url"].endswith("/agent/devices/device-123/capabilities")
    assert session.calls[0]["json"] == {"capabilities": list(SUPPORTED_CAPABILITIES)}
    assert session.calls[0]["headers"]["Authorization"] == "Bearer device-secret"


def test_capability_sync_rejects_backend_mismatch():
    executor, _, _ = make_executor([
        FakeResponse(200, {"success": True, "device": {
            "device_id": "device-123", "platform": "desktop", "capabilities": ["screen.observe"],
        }}),
    ])
    with pytest.raises(ApiError, match="did not confirm"):
        executor.sync_capabilities_once()

def test_verified_desktop_step_submits_fresh_screen_evidence_after_execution(monkeypatch):
    executor, session, _ = make_executor([
        FakeResponse(200, {"success": True, "tasks": [{"task_id": "task-verify", "step_id": "step-verify"}]}),
        FakeResponse(200, {"success": True, "step": {
            "step_id": "step-verify",
            "capability": "device.ui.click_named_element",
            "arguments": {"name": "Open menu", "control_type": "Button"},
            "target_platform": "desktop",
            "verification_required": True,
            "expected_outcome": "text:Settings",
            "receipt_context": {"account_id": "account-1"},
        }}),
        FakeResponse(200, {"success": True, "task": {"state": "awaiting_verification"}}),
        FakeResponse(200, {"success": True, "task": {"state": "completed"}}),
    ])
    monkeypatch.setattr(executor, "execute_step", lambda step: {
        "success": True,
        "verified": True,
        "receipt": {"verification": {
            "verified": True,
            "method": "foreground_app_and_ocr_exact_token_phrase",
            "detail": "The expected phrase was found in fresh foreground OCR.",
            "observed_at": "2026-12-18T12:00:00+00:00",
            "minimum_observed_confidence": 91,
        }},
    })

    assert executor.poll_once() == 1
    assert session.calls[2]["url"].endswith("/agent/tasks/task-verify/steps/step-verify/result")
    assert session.calls[3]["url"].endswith("/agent/tasks/task-verify/steps/step-verify/verify")
    assert session.calls[3]["json"]["method"] == "screen.verify_text"
    assert session.calls[3]["json"]["observed_at"] == "2026-12-18T12:00:00+00:00"
    assert "fresh foreground OCR" in session.calls[3]["json"]["evidence"]
    assert "Settings" not in session.calls[3]["json"]["evidence"]


def test_verification_required_step_stays_pending_verification_when_evidence_fails(monkeypatch):
    executor, session, _ = make_executor([
        FakeResponse(200, {"success": True, "tasks": [{"task_id": "task-verify", "step_id": "step-verify"}]}),
        FakeResponse(200, {"success": True, "step": {
            "step_id": "step-verify",
            "capability": "device.ui.click_named_element",
            "arguments": {"name": "Open menu", "control_type": "Button"},
            "target_platform": "desktop",
            "verification_required": True,
            "expected_outcome": "text:Settings",
            "receipt_context": {"account_id": "account-1"},
        }}),
        FakeResponse(200, {"success": True, "task": {"state": "awaiting_verification"}}),
    ])
    monkeypatch.setattr(executor, "execute_step", lambda step: {
        "success": True,
        "verified": False,
        "receipt": {"verification": {
            "verified": False,
            "method": "foreground_app_and_ocr_exact_token_phrase",
            "detail": "The expected phrase was not found.",
        }},
        "error": "Expected outcome was not independently verified.",
    })

    assert executor.poll_once() == 1
    assert len(session.calls) == 3
    assert session.calls[2]["url"].endswith("/result")

def test_mouse_observation_validation_rejects_stale_wrong_task_and_out_of_bounds(monkeypatch):
    executor, _, _ = make_executor()
    executor._active_task_id = "task-1"
    session_id = "a" * 32
    window_identity = "b" * 24
    observation = {"foreground_window": {
        "window_identity": window_identity,
        "coordinate_space": "absolute_screen_pixels",
        "bounds": {"left": 100, "top": 100, "right": 900, "bottom": 700},
    }}

    class Store:
        def get(self, requested_id, *, task_id=None):
            if requested_id != session_id or task_id != "task-1":
                return None
            return {"observation": observation}

    executor._screen_observation_sessions = Store()
    monkeypatch.setattr(
        "desktop.screen_context._read_foreground_window_metadata",
        lambda: {"window_identity": window_identity, "bounds": {"left": 100, "top": 100, "right": 900, "bottom": 700}},
    )
    assert executor._validate_mouse_observation(session_id, window_identity, 200, 200)["observation"] == observation

    with pytest.raises(UnsupportedCapability, match="missing, expired, or belongs to another task"):
        executor._validate_mouse_observation("c" * 32, window_identity, 200, 200)
    with pytest.raises(UnsupportedCapability, match="inside the observed foreground"):
        executor._validate_mouse_observation(session_id, window_identity, 99, 200)

    monkeypatch.setattr(
        "desktop.screen_context._read_foreground_window_metadata",
        lambda: {"window_identity": "d" * 24, "bounds": {"left": 100, "top": 100, "right": 900, "bottom": 700}},
    )
    with pytest.raises(UnsupportedCapability, match="Foreground application changed"):
        executor._validate_mouse_observation(session_id, window_identity, 200, 200)

def test_mouse_action_resolves_latest_observation_from_prior_task_step(monkeypatch):
    executor, _, _ = make_executor()
    executor._active_task_id = "task-1"
    session_id = "a" * 32
    window_identity = "b" * 24
    observation = {"foreground_window": {
        "window_identity": window_identity,
        "coordinate_space": "absolute_screen_pixels",
        "bounds": {"left": 0, "top": 0, "right": 1200, "bottom": 800},
    }}

    class Store:
        def latest(self, task_id):
            assert task_id == "task-1"
            return {"session_id": session_id, "observation": observation}

        def get(self, requested_id, *, task_id=None):
            if requested_id == session_id and task_id == "task-1":
                return {"session_id": session_id, "observation": observation}
            return None

    executor._screen_observation_sessions = Store()
    monkeypatch.setattr(
        "desktop.screen_context._read_foreground_window_metadata",
        lambda: {"window_identity": window_identity, "bounds": {"left": 0, "top": 0, "right": 1200, "bottom": 800}},
    )
    _, spec = executor._build_command({
        "capability": "device.mouse.click",
        "arguments": {"x": 500, "y": 400, "button": "left", "observation_session_id": "latest", "window_identity": "latest", "coordinate_space": "absolute_screen_pixels"},
    })
    assert spec["observation_session_id"] == session_id
    assert spec["window_identity"] == window_identity

def test_declared_text_outcome_uses_fresh_ocr_after_action(monkeypatch):
    executor, _, _ = make_executor()
    executor._active_task_id = "task-text"
    captured = "2026-12-18T12:00:00+00:00"
    monkeypatch.setattr(
        "desktop.screen_context.capture_screen_context",
        lambda: {"observation": {
            "application_name": "notepad.exe",
            "text_regions": [{"text": "Untitled - Notepad", "confidence": 96}],
            "source_captured_at": {"ocr": captured},
        }},
    )
    result = executor._verify_declared_outcome({
        "verification_required": True,
        "expected_outcome": "text:Untitled Notepad",
    })
    assert result["verified"] is True
    assert result["method"] == "foreground_app_and_ocr_exact_token_phrase"
    assert result["observed_at"] == captured


def test_declared_control_outcome_rechecks_foreground_identity(monkeypatch):
    executor, _, _ = make_executor()
    executor._active_task_id = "task-control"
    foreground = {
        "application_name": "notepad.exe",
        "window_identity": "a" * 24,
    }
    monkeypatch.setattr("desktop.screen_context._read_foreground_window_metadata", lambda: dict(foreground))
    monkeypatch.setattr(
        "desktop.ui_automation.inspect_foreground_elements",
        lambda before: {"observation": {"elements": [
            {"name": "Save", "control_type": "Button", "visible": True, "enabled": True},
        ], "truncated": False}},
    )
    result = executor._verify_declared_outcome({
        "verification_required": True,
        "expected_outcome": "control:Save",
    })
    assert result["verified"] is True
    assert result["method"] == "windows_uia_exact_unique_visible_enabled_control"

    identities = iter([
        {"application_name": "notepad.exe", "window_identity": "a" * 24},
        {"application_name": "notepad.exe", "window_identity": "c" * 24},
    ])
    monkeypatch.setattr(
        "desktop.screen_context._read_foreground_window_metadata",
        lambda: next(identities),
    )
    changed = executor._verify_declared_outcome({
        "verification_required": True,
        "expected_outcome": "control:Save",
    })
    assert changed["verified"] is False
    assert "changed during post-action verification" in changed["detail"]


def test_change_outcome_requires_a_fresh_pre_action_baseline(monkeypatch):
    executor, _, _ = make_executor()
    executor._active_task_id = "task-change"
    monkeypatch.setattr(
        "desktop.screen_context.capture_screen_context",
        lambda: {"observation": {"foreground_window": {"window_identity": "a" * 24}}},
    )
    monkeypatch.setattr("desktop.screen_verification.build_screen_change_baseline", lambda observation: None)
    with pytest.raises(UnsupportedCapability, match="stable foreground"):
        executor._capture_declared_outcome_baseline({
            "verification_required": True,
            "expected_outcome": "change",
        })

def test_outcome_recovery_reobserves_once_without_repeating_native_action(monkeypatch):
    executor, _, _ = make_executor()
    attempts = iter([
        {"verified": False, "method": "fresh_screen", "detail": "First observation was inconclusive."},
        {"verified": True, "method": "fresh_screen", "detail": "Second fresh observation confirmed the result."},
    ])
    calls = []
    monkeypatch.setattr(executor, "_verify_declared_outcome", lambda step: (calls.append(step) or next(attempts)))
    result = executor._verify_declared_outcome_with_retry({"expected_outcome": "text:Ready"})
    assert result["verified"] is True
    assert result["verification_attempts"] == 2
    assert len(calls) == 2


def test_outcome_recovery_stops_before_retry_when_cancelled(monkeypatch):
    executor, _, _ = make_executor()
    calls = []
    monkeypatch.setattr(
        executor, "_verify_declared_outcome",
        lambda step: (calls.append(step) or {"verified": False, "detail": "No matching evidence yet."}),
    )
    monkeypatch.setattr(executor.stop_event, "wait", lambda seconds: True)
    result = executor._verify_declared_outcome_with_retry({"expected_outcome": "text:Ready"})
    assert result["verified"] is False
    assert result["verification_attempts"] == 1
    assert len(calls) == 1
    assert "interrupted" in result["detail"]
