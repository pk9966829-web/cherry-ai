from __future__ import annotations

import threading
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

    def clear_signing_key(self) -> None:
        self.signing_key = None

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

    def request(self, method, url, headers=None, json=None, timeout=None, allow_redirects=True):
    def request(self, method, url, headers=None, json=None, timeout=None):
        self.calls.append({
            "method": method,
            "url": url,
            "headers": headers or {},
            "json": json,
            "timeout": timeout,
            "allow_redirects": allow_redirects,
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
            "device_id": "a" * 32,
            "device_token": "d" * 43,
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

    assert device["device_id"] == "a" * 32
    assert credentials.token == "d" * 43
    assert credentials.device_id == "a" * 32
    assert device["device_id"] == "desktop-123"
    assert credentials.token == "device-secret"
    assert credentials.device_id == "desktop-123"
    assert credentials.signing_key
    assert session.calls[1]["json"]["public_key_pem"].startswith("-----BEGIN PUBLIC KEY-----")
    assert session.calls[0]["headers"]["Authorization"] == "Bearer admin-secret"
    assert "Authorization" not in session.calls[1]["headers"]
    assert session.calls[1]["json"]["pairing_code"] == "p" * 32
    assert session.calls[1]["json"]["capabilities"] == list(SUPPORTED_CAPABILITIES)



@pytest.mark.parametrize(
    "device_overrides",
    [
        pytest.param({"device_id": None}, id="missing-device-id"),
        pytest.param({"device_id": "desktop-123"}, id="non-uuid-device-id"),
        pytest.param({"device_id": "A" * 32}, id="uppercase-device-id"),
        pytest.param({"device_token": None}, id="missing-token"),
        pytest.param({"device_token": 123}, id="non-string-token"),
        pytest.param({"device_token": "short-token"}, id="short-token"),
        pytest.param({"device_token": "x" * 42 + "!"}, id="non-url-safe-token"),
        pytest.param({"platform": "android"}, id="wrong-platform"),
        pytest.param({"capabilities": list(SUPPORTED_CAPABILITIES) + [SUPPORTED_CAPABILITIES[0]]}, id="duplicate-capability"),
        pytest.param({"capabilities": list(SUPPORTED_CAPABILITIES) + ["device.unknown"]}, id="unexpected-capability"),
        pytest.param({"capabilities": list(SUPPORTED_CAPABILITIES)[1:]}, id="missing-capability"),
        pytest.param({"capabilities": "not-a-list"}, id="malformed-capability-list"),
    ],
)
def test_pairing_rejects_malformed_device_credentials_and_cleans_up(device_overrides):
    device = {
        "device_id": "a" * 32,
        "device_token": "d" * 43,
        "platform": "desktop",
        "capabilities": list(SUPPORTED_CAPABILITIES),
    }
    device.update(device_overrides)
    credentials = MemoryCredentials()
    session = FakeSession([
        FakeResponse(200, {"success": True, "pairing": {"pairing_code": "p" * 32}}),
        FakeResponse(200, {"success": True, "device": device}),
    ])
    executor = DesktopExecutor(
        base_url="http://127.0.0.1:8000",
        session=session,
        credential_store=credentials,
    )

    with pytest.raises(ApiError):
        executor.pair_device("admin-secret")

    assert credentials.token is None
    assert credentials.device_id is None
    assert credentials.signing_key is None
    assert executor.device_token is None
    assert executor.device_id is None


def test_pairing_rejects_missing_success_envelopes_before_saving_credentials():
    for response in (
        {"pairing": {"pairing_code": "p" * 32}},
        {"device": {
            "device_id": "a" * 32,
            "device_token": "d" * 43,
            "platform": "desktop",
            "capabilities": list(SUPPORTED_CAPABILITIES),
        }},
    ):
        credentials = MemoryCredentials()
        session = FakeSession([
            FakeResponse(200, {"success": True, "pairing": {"pairing_code": "p" * 32}}),
            FakeResponse(200, response),
        ])
        executor = DesktopExecutor(
            base_url="http://127.0.0.1:8000",
            session=session,
            credential_store=credentials,
        )
        with pytest.raises(ApiError):
            executor.pair_device("admin-secret")
        assert credentials.token is None
        assert credentials.device_id is None
        assert credentials.signing_key is None


def test_pairing_preflights_key_store_before_consuming_pairing_code():
    class IncompleteCredentials(MemoryCredentials):
        save_signing_key = None
    session = FakeSession([FakeResponse(200, {"success": True, "pairing": {"pairing_code": "p" * 32}})])
    executor = DesktopExecutor(base_url="http://127.0.0.1:8000", session=session, credential_store=IncompleteCredentials())
    with pytest.raises(ExecutorError, match="cannot securely persist"):
        executor.pair_device("admin-secret")
    assert session.calls == []


def test_pairing_stages_key_before_exchange_and_cleans_up_on_api_failure():
    credentials = MemoryCredentials()
    session = FakeSession([
        FakeResponse(200, {"success": True, "pairing": {"pairing_code": "p" * 32}}),
        FakeResponse(503, {"detail": "temporarily unavailable"}),
    ])
    executor = DesktopExecutor(base_url="http://127.0.0.1:8000", session=session, credential_store=credentials)
    with pytest.raises(ApiError):
        executor.pair_device("admin-secret")
    assert credentials.signing_key is None and credentials.token is None and credentials.device_id is None


def test_pairing_refuses_to_replace_existing_device_credentials():
    executor, session, _ = make_executor()
    with pytest.raises(ExecutorError, match="already has paired credentials"):
        executor.pair_device("admin-secret")
    assert session.calls == []


def test_successful_receipt_rejects_invalid_claim_context():
    executor, session, _ = make_executor()
    base = {"capability": "device.app.launch", "arguments": {"app": "notepad"}, "receipt_context": {"account_id": "account-1"}}
    for step in (
        {"step_id": "other", "attempt_count": 1, **base},
        {"step_id": "step-1", "attempt_count": True, **base},
        {"step_id": "step-1", "attempt_count": 1, **{**base, "receipt_context": {"account_id": " "}}},
        {"step_id": "step-1", "attempt_count": 1, **{**base, "arguments": ["bad"]}},
    ):
        with pytest.raises(ExecutorError, match="valid account"):
            executor.submit_result("task-1", "step-1", {"success": True, "verified": True}, step)
    assert session.calls == []


def test_private_key_loader_rejects_non_p256_and_malformed_keys():
    from desktop.executor import _load_p256_private_key
    non_p256 = ec.generate_private_key(ec.SECP384R1()).private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode("ascii")
    with pytest.raises(ExecutorError, match="P-256"):
        _load_p256_private_key(non_p256)
    with pytest.raises(ExecutorError, match="invalid"):
        _load_p256_private_key("not a PEM private key")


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
            "attempt_count": 1,
            "receipt_context": {"account_id": "account-1"},
        }}),
        FakeResponse(200, {"success": True, "task": {"task_id": "task-1", "steps": [{"step_id": "step-1", "state": "completed"}]}}),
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
    assert result_payload["claim_attempt"] == 1
    assert result_payload["receipt"]["version"] == 1
    assert result_payload["receipt"]["claim_attempt"] == 1
    assert result_payload["receipt"]["account_id"] == "account-1"
    assert result_payload["receipt"]["device_id"] == "device-123"
    assert result_payload["receipt"]["signature"]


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



def test_authenticated_desktop_requests_disable_http_redirects():
    executor, session, _ = make_executor([
        FakeResponse(200, {"success": True, "device": {"status": "online"}}),
    ])
    executor.heartbeat_once()
    assert session.calls[0]["allow_redirects"] is False


def test_authenticated_desktop_request_does_not_follow_redirect_response():
    executor, session, _ = make_executor([
        FakeResponse(302, {"detail": "redirect"})
    ])
    with pytest.raises(ApiError, match="HTTP 302"):
        executor.heartbeat_once()
    assert session.calls[0]["allow_redirects"] is False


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



def test_poll_uses_authoritative_claim_when_advertisement_is_stale(monkeypatch):
def test_poll_skips_claimed_step_when_advertisement_is_stale(monkeypatch):
    executor, session, _ = make_executor([
        FakeResponse(200, {"success": True, "tasks": [{
            "task_id": "task-1", "step_id": "step-advertised"
        }]}),
        FakeResponse(200, {"success": True, "step": {
            "step_id": "step-now-claimed",
            "claim_attempt": 1,
            "capability": "device.app.launch",
            "arguments": {"app": "notepad"},
            "target_platform": "desktop",
            "attempt_count": 1,
            "receipt_context": {"account_id": "account-1"},
        }}),
    ])
    called = False

    def forbidden(_step):
        nonlocal called
        called = True
        return {"success": True, "verified": True}

    monkeypatch.setattr(executor, "execute_step", forbidden)
    monkeypatch.setattr(executor, "submit_result", lambda *args, **kwargs: {"task": {"state": "running"}})

    assert executor.poll_once() == 1
    assert called is True
    # The executor uses the actual claim and does not abandon its lease.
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


def test_remote_task_cancellation_is_checked_by_desktop_executor(monkeypatch):
    executor, _, _ = make_executor()
    calls = []
    monkeypatch.setattr(executor, "_request", lambda method, path, **kwargs: (
        calls.append((method, path, kwargs.get("token")))
        or {"success": True, "state": "cancelled", "stop_requested": True}
    ))
    cancelled = threading.Event()
    watcher = threading.Thread(target=executor._watch_task_cancellation, args=("task-1", cancelled))
    watcher.start()
    watcher.join(timeout=1.5)
    assert not watcher.is_alive()
    assert cancelled.is_set()
    assert calls == [("GET", "/agent/tasks/task-1/execution-state", "device-secret")]


def test_cancelled_remote_task_blocks_the_next_keyboard_batch():
    executor, _, _ = make_executor()
    executor._active_action_cancel_event = threading.Event()
    executor._active_action_cancel_event.set()
    assert executor._action_stop_requested() is True



def test_mouse_capabilities_are_bounded_and_require_explicit_targets():
    executor, _, _ = make_executor()
    assert "device.mouse.click" in SUPPORTED_CAPABILITIES
    assert "device.mouse.scroll" in SUPPORTED_CAPABILITIES
    _, click = executor._build_command({
        "capability": "device.mouse.click",
        "arguments": {"x": 640, "y": 480, "button": "left"},
    })
    assert click == {"kind": "mouse_click", "x": 640, "y": 480, "button": "left"}
    _, scroll = executor._build_command({
        "capability": "device.mouse.scroll",
        "arguments": {"x": 640, "y": 480, "delta": -240},
    })
    assert scroll == {"kind": "mouse_scroll", "x": 640, "y": 480, "delta": -240}
    for arguments in (
        {"x": -1, "y": 2, "button": "left"},
        {"x": 2, "y": 2, "button": "middle"},
        {"x": 2, "y": 2, "button": "left", "double": True},
    ):
        with pytest.raises(UnsupportedCapability):
            executor._build_command({"capability": "device.mouse.click", "arguments": arguments})
    for delta in (0, 1, 1440, -1320, True):
        with pytest.raises(UnsupportedCapability):
            executor._build_command({
                "capability": "device.mouse.scroll",
                "arguments": {"x": 2, "y": 2, "delta": delta},
            })
    with pytest.raises(UnsupportedCapability):
        executor._build_command({
            "capability": "device.mouse.scroll",
            "arguments": {"x": 2, "y": 2, "delta": 120, "repeat": 2},
        })


def test_mouse_dispatch_rejects_non_windows_without_sending(monkeypatch):
    executor, _, _ = make_executor()
    monkeypatch.setattr("desktop.executor._is_windows_platform", lambda: False)
    with pytest.raises(UnsupportedCapability, match="only on Windows"):
        executor._dispatch_approved_mouse("click", 10, 10, "left")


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


def test_foreground_wait_is_bounded_and_observes_allowlisted_process(monkeypatch):
    executor, _, _ = make_executor()
    command, specification = executor._build_command({
        "capability": "device.app.wait_foreground",
        "arguments": {"app": "notepad", "timeout_seconds": 2},
    })
    assert command == "wait up to 2s for notepad"
    assert specification == {
        "kind": "process_wait", "process_name": "notepad.exe",
        "app": "notepad", "timeout_seconds": 2,
    }
    monkeypatch.setattr(executor, "_foreground_process_matches", lambda name: name == "notepad.exe")
    result = executor.execute_step({
        "capability": "device.app.wait_foreground",
        "arguments": {"app": "notepad", "timeout_seconds": 2},
    })
    assert result["success"] is True
    assert result["verified"] is True
    assert result["receipt"]["verification"]["method"] == "bounded_process_presence_wait"


def test_foreground_wait_rejects_unbounded_or_unapproved_apps():
    executor, _, _ = make_executor()
    for arguments in (
        {"app": "powershell", "timeout_seconds": 5},
        {"app": "notepad", "timeout_seconds": 0},
        {"app": "notepad", "timeout_seconds": 16},
        {"app": "notepad", "timeout_seconds": True},
        {"app": "notepad", "timeout_seconds": 5, "extra": True},
    ):
        with pytest.raises(UnsupportedCapability):
            executor._build_command({
                "capability": "device.app.wait_foreground",
                "arguments": arguments,
            })


@pytest.mark.parametrize("url", [
    "https://user:password@example.com",
    "https://api.example.com?token=secret",
    "https://api.example.com#fragment",
])
def test_backend_url_rejects_credentials_query_and_fragment(url):
    with pytest.raises(ExecutorError, match="credentials, a query, or a fragment"):
        DesktopExecutor(
            base_url=url,
            session=FakeSession([]),
            credential_store=MemoryCredentials(),
        )


def test_poll_clears_screen_observation_state_for_skipped_parent_task(monkeypatch):
    executor, _, _ = make_executor([
        FakeResponse(200, {"success": True, "tasks": [{
            "task_id": "task-skipped", "step_id": "step-1",
            "capability": "device.app.launch",
        }]}),
        FakeResponse(200, {"success": True, "step": {
            "step_id": "step-1", "capability": "device.app.launch",
            "arguments": {"app": "notepad"}, "target_platform": "desktop",
            "receipt_context": {"account_id": "account-1"},
        }}),
        FakeResponse(200, {"success": True, "task": {"state": "skipped"}}),
    ])
    cleared = []
    executor._screen_change_baselines["task-skipped"] = {"baseline": "test"}
    monkeypatch.setattr(executor, "execute_step", lambda step: {
        "success": False, "verified": False, "receipt": {"version": 1},
    })
    monkeypatch.setattr(executor, "submit_result", lambda *args, **kwargs: {
        "task": {"state": "skipped"},
    })
    monkeypatch.setattr(executor._screen_observation_sessions, "clear_task", cleared.append)

    assert executor.poll_once() == 1
    assert "task-skipped" not in executor._screen_change_baselines
    assert cleared == ["task-skipped"]

 
def test_poll_executes_authoritative_claim_when_available_snapshot_changes(monkeypatch):
    executor, session, _ = make_executor([
        FakeResponse(200, {"success": True, "tasks": [{
            "task_id": "task-1", "step_id": "stale-advertised-step",
            "capability": "device.app.launch",
        }]}),
        FakeResponse(200, {"success": True, "step": {
            "step_id": "actual-claimed-step",
            "capability": "device.app.launch",
            "arguments": {"app": "notepad"},
            "target_platform": "desktop",
            "attempt_count": 1,
            "receipt_context": {"account_id": "account-1"},
        }}),
        FakeResponse(200, {"success": True, "task": {"task_id": "task-1", "steps": [{"step_id": "actual-claimed-step", "state": "completed"}]}}),
    ])
    monkeypatch.setattr(
        "desktop.executor.route_local_command",
        lambda command: {"success": True, "understanding": "Opened Notepad."},
    )
    monkeypatch.setattr(
        executor, "_verify",
        lambda specification, before_volume=None, local_result=None: {
            "verified": True, "method": "test-process-check",
        },
    )
    assert executor.poll_once() == 1
    assert session.calls[-1]["url"].endswith(
        "/agent/tasks/task-1/steps/actual-claimed-step/result"
    )

 
def test_browser_executor_blocks_private_and_ambiguous_hosts():
    executor, _, _ = make_executor()
    accepted = executor._build_command({
        "capability": "device.browser.open_url",
        "arguments": {"url": "https://example.com/path"},
    })
    assert accepted[0] == "open https://example.com/path"
    blocked = (
        "https://localhost/admin",
        "https://printer.local/",
        "https://service.internal/",
        "https://127.0.0.1/",
        "https://10.0.0.1/",
        "https://192.168.1.10/",
        "https://169.254.1.2/",
        "https://0177.0.0.1/",
        "https://0x7f.0.0.1/",
        "https://example.123/",
        "https://user:pass@example.com/",
        "https://example.com\\n@attacker.test/",
    )
    for url in blocked:
        with pytest.raises(UnsupportedCapability):
            executor._build_command({
                "capability": "device.browser.open_url",
                "arguments": {"url": url},
            })



def test_browser_process_evidence_requires_exact_destination_argument(monkeypatch):
    class FakeProcess:
        def __init__(self, command_line):
            self.info = {
                "name": "chrome.exe",
                "exe": r"C:\\Program Files\\Chrome\\chrome.exe",
                "cmdline": ["chrome.exe", command_line],
            }

    monkeypatch.setattr(
        "desktop.executor.psutil.process_iter",
        lambda attrs: [FakeProcess("https://example.com.evil.test/")],
    )
    assert DesktopExecutor._process_exists("chrome.exe", "https://example.com/") is False

    monkeypatch.setattr(
        "desktop.executor.psutil.process_iter",
        lambda attrs: [FakeProcess("https://example.com/")],
    )
    assert DesktopExecutor._process_exists("chrome.exe", "https://example.com/") is True




def test_desktop_claim_renewal_uses_authenticated_attempt_fenced_route():
    executor, session, _ = make_executor([
        FakeResponse(200, {"success": True, "claim": {
            "task_id": "task-1", "step_id": "step-1",
            "claim_attempt": 3, "lease_seconds": 300,
        }}),
    ])
    result = executor._renew_claim_once("task-1", "step-1", 3)
    assert result["success"] is True
    call = session.calls[0]
    assert call["method"] == "POST"
    assert call["url"].endswith("/agent/tasks/task-1/steps/step-1/renew")
    assert call["json"] == {"claim_attempt": 3}
    assert call["headers"]["Authorization"] == "Bearer device-secret"
    assert call["allow_redirects"] is False


def test_desktop_execution_claim_heartbeat_fails_closed_if_renewal_is_lost(monkeypatch):
    executor, _, _ = make_executor()
    calls = {"renew": 0}

    def lose_renewal(*_args):
        calls["renew"] += 1
        raise ApiError("claim was replaced")

    executor._renew_claim_once = lose_renewal
    monkeypatch.setattr(DesktopExecutor, "execute_step", lambda self, _step: {
        "success": True, "verified": True, "receipt": {"confirmation": "local action"},
    })
    import desktop.executor as desktop_module

    class ImmediateThread:
        def __init__(self, target, **_kwargs):
            self.target = target
        def start(self):
            self.target()
        def join(self, timeout=None):
            return None

    monkeypatch.setattr(desktop_module.threading, "Thread", ImmediateThread)
    monkeypatch.setattr(desktop_module.threading.Event, "wait", lambda self, _timeout: False)
    outcome = executor._execute_with_claim_heartbeat(
        "task-1", {"step_id": "step-1", "attempt_count": 1},
    )
    assert calls["renew"] == 1
    assert outcome["success"] is False
    assert outcome["verified"] is False
    assert outcome["retryable"] is False
    assert outcome["receipt"]["claim_renewal_lost"] is True



def test_claim_heartbeat_timeout_fails_closed_when_renewal_thread_is_still_alive(monkeypatch):
    executor, _, _ = make_executor()
    monkeypatch.setattr(
        executor, "execute_step",
        lambda _step: {"success": True, "verified": True, "retryable": False, "receipt": {"confirmation": "done"}},
    )

    import desktop.executor as desktop_module

    class StuckThread:
        def __init__(self, target, **_kwargs):
            self.target = target
        def start(self):
            # Simulate a renewal request that remains blocked past the join timeout.
            return None
        def join(self, timeout=None):
            return None
        def is_alive(self):
            return True

    monkeypatch.setattr(desktop_module.threading, "Thread", StuckThread)
    outcome = executor._execute_with_claim_heartbeat(
        "task-1", {"step_id": "step-1", "attempt_count": 1},
    )

    assert outcome["success"] is False
    assert outcome["verified"] is False
    assert outcome["retryable"] is False
    assert outcome["receipt"]["claim_renewal_lost"] is True
    assert "uncertain" in outcome["error"]


@pytest.mark.parametrize("task_id,step", [
    ("task-1", {"attempt_count": 1}),
    ("task-1", {"step_id": "step-1", "attempt_count": True}),
    ("task-1", {"step_id": "step-1", "attempt_count": 0}),
    ("", {"step_id": "step-1", "attempt_count": 1}),
])
def test_invalid_claim_context_never_bypasses_desktop_heartbeat(monkeypatch, task_id, step):
    executor, _, _ = make_executor()
    called = {"execute": False}

    def should_not_execute(_step):
        called["execute"] = True
        raise AssertionError("An invalid claim must never start a desktop action.")

    monkeypatch.setattr(executor, "execute_step", should_not_execute)
    outcome = executor._execute_with_claim_heartbeat(task_id, step)

    assert called["execute"] is False
    assert outcome["success"] is False
    assert outcome["verified"] is False
    assert outcome["retryable"] is False
    assert outcome["receipt"]["claim_context_invalid"] is True



def _result_ack(task_id="task-1", step_id="step-1", state="completed"):
    return {
        "success": True,
        "task": {
            "task_id": task_id,
            "steps": [{"step_id": step_id, "state": state}],
        },
    }


def test_result_acknowledgement_accepts_exact_task_and_step_binding():
    from desktop.executor import validate_result_acknowledgement

    response = _result_ack()
    assert validate_result_acknowledgement(response, "task-1", "step-1") is response


@pytest.mark.parametrize("response", [None, [], {"success": False}, {"success": 1}, {}])
def test_result_acknowledgement_requires_explicit_success_object(response):
    from desktop.executor import validate_result_acknowledgement

    with pytest.raises(ApiError, match="explicitly acknowledge"):
        validate_result_acknowledgement(response, "task-1", "step-1")


def test_result_acknowledgement_rejects_task_id_mismatch():
    from desktop.executor import validate_result_acknowledgement

    with pytest.raises(ApiError, match="matching task"):
        validate_result_acknowledgement(_result_ack(task_id="task-other"), "task-1", "step-1")


@pytest.mark.parametrize("steps", [[], [{"step_id": "step-other", "state": "completed"}],
                                    [{"step_id": "step-1", "state": "completed"},
                                     {"step_id": "step-1", "state": "completed"}]])
def test_result_acknowledgement_requires_exactly_one_matching_step(steps):
    from desktop.executor import validate_result_acknowledgement

    response = {"success": True, "task": {"task_id": "task-1", "steps": steps}}
    with pytest.raises(ApiError, match="exactly one submitted step"):
        validate_result_acknowledgement(response, "task-1", "step-1")


def test_result_acknowledgement_requires_step_list():
    from desktop.executor import validate_result_acknowledgement

    response = {"success": True, "task": {"task_id": "task-1"}}
    with pytest.raises(ApiError, match="missing the task step list"):
        validate_result_acknowledgement(response, "task-1", "step-1")

def test_result_acknowledgement_rejects_unknown_step_state():
    from desktop.executor import validate_result_acknowledgement

    with pytest.raises(ApiError, match="unknown step state"):
        validate_result_acknowledgement(_result_ack(state="finished-ish"), "task-1", "step-1")


@pytest.mark.parametrize("duplicate", [None, 0, 1, "true", []])
def test_result_acknowledgement_duplicate_marker_must_be_boolean_when_present(duplicate):
    from desktop.executor import validate_result_acknowledgement

    response = _result_ack()
    response["duplicate"] = duplicate
    with pytest.raises(ApiError, match="duplicate marker"):
        validate_result_acknowledgement(response, "task-1", "step-1")


@pytest.mark.parametrize("outcome", [
    {"success": 1, "verified": True},
    {"success": True, "verified": 1},
    {"success": "false", "verified": False},
    {"success": False, "verified": None},
])
def test_submit_result_rejects_coerced_execution_flags_before_network(outcome):
    executor, session, _ = make_executor()
    with pytest.raises(ExecutorError, match="explicit booleans"):
        executor.submit_result("task-1", "step-1", outcome, step={
            "attempt_count": 1, "step_id": "step-1",
        })
    assert session.calls == []


@pytest.mark.parametrize("state", ["pending", "awaiting_approval", "awaiting_verification", "ready", "running", "completed", "failed", "skipped"])
def test_result_acknowledgement_accepts_backend_step_state_contract(state):
    from desktop.executor import validate_result_acknowledgement

    assert validate_result_acknowledgement(_result_ack(state=state), "task-1", "step-1")["success"] is True


@pytest.mark.parametrize("state", [None, [], {}, 1, "cancelled", "unknown"])
def test_result_acknowledgement_rejects_noncanonical_step_state(state):
    from desktop.executor import validate_result_acknowledgement

    with pytest.raises(ApiError, match="unknown step state"):
        validate_result_acknowledgement(_result_ack(state=state), "task-1", "step-1")
