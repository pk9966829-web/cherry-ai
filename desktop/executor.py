"""Permission-scoped Windows executor for CHERRY AI desktop tasks.

Run from the repository root:
    py -3.12 -m desktop.executor --pair
    py -3.12 -m desktop.executor

Only capabilities listed in SUPPORTED_CAPABILITIES are registered with the
backend. The executor never passes model-provided text to a shell.
"""
from __future__ import annotations

import argparse
import ctypes
import getpass
import logging
import os
import re
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psutil
import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

_REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(_REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPOSITORY_ROOT))

from backend.local_command import APP_ALIASES, route_local_command  # noqa: E402
from backend.receipt_security import arguments_sha256, sign_receipt  # noqa: E402

LOGGER = logging.getLogger("cherry_ai.desktop_executor")
CREDENTIAL_SERVICE = "CHERRY_AI_DESKTOP_EXECUTOR"
TOKEN_ACCOUNT = "device_token"
DEVICE_ID_ACCOUNT = "device_id"
SIGNING_KEY_ACCOUNT = "device_signing_private_key"


def _is_windows_platform() -> bool:
    return os.name == "nt"

# Keep this list limited to capabilities that this adapter can execute safely.
# Keyboard input is advertised only with fixed allow-lists, account-origin
# approval, a second native Windows consent prompt, and delivery-only receipts.
# Power actions, alarms, and demo-only timers remain intentionally unadvertised.
SUPPORTED_CAPABILITIES = (
    "device.app.launch",
    "device.browser.open_url",
    "device.volume.set",
    "device.volume.action",
    "device.keyboard.shortcut",
    "device.keyboard.type_text",
    "device.mouse.click",
    "device.mouse.scroll",
    "device.files.list",
    "device.files.preview",
    "device.files.create_text",
    "screen.observe",
    "screen.capture_ocr",
    "screen.inspect_elements",
    "screen.inspect_context",
    "screen.verify_text",
    "screen.verify_control",
    "screen.verify_change",
    "device.ui.click_element",
    "device.ui.click_named_element",
)

ALLOWED_SHORTCUTS = {
    "CTRL+A": (0x11, 0x41), "CTRL+C": (0x11, 0x43),
    "CTRL+V": (0x11, 0x56), "CTRL+X": (0x11, 0x58),
    "CTRL+Z": (0x11, 0x5A), "CTRL+Y": (0x11, 0x59),
    "CTRL+S": (0x11, 0x53), "CTRL+F": (0x11, 0x46),
    "CTRL+L": (0x11, 0x4C), "CTRL+W": (0x11, 0x57),
    "CTRL+SHIFT+T": (0x11, 0x10, 0x54),
    "ESC": (0x1B,), "TAB": (0x09,), "BACKSPACE": (0x08,),
}

SAFE_APP_ALIASES = {
    "chrome",
    "google chrome",
    "edge",
    "microsoft edge",
    "vscode",
    "visual studio code",
    "notepad",
    "calculator",
    "file explorer",
    "explorer",
    "task manager",
}
BROWSER_PROCESS_NAMES = {
    "chrome.exe",
    "msedge.exe",
    "firefox.exe",
    "brave.exe",
    "opera.exe",
}
RETRYABLE_CAPABILITIES = {"device.volume.set"}


class ExecutorError(RuntimeError):
    """Base error for executor configuration, API, and execution failures."""


class AuthenticationError(ExecutorError):
    """Raised when the backend rejects a stored device credential."""


class ApiError(ExecutorError):
    """Raised when the backend returns an unsuccessful HTTP response."""


class TransientApiError(ApiError):
    """Raised for retryable backend overload or temporary HTTP failures."""


class UnsupportedCapability(ExecutorError):
    """Raised when a task requests an operation not implemented by this adapter."""


class WindowsCredentialStore:
    """Store device credentials in Windows Credential Manager through keyring."""

    def __init__(self, keyring_module: Any | None = None, service_name: str = CREDENTIAL_SERVICE) -> None:
        if os.name != "nt":
            raise ExecutorError("The desktop credential store is supported on Windows only.")
        if keyring_module is None:
            try:
                import keyring as keyring_module  # type: ignore[no-redef]
            except ImportError as exc:
                raise ExecutorError(
                    "Missing keyring dependency. Install desktop/requirements.txt."
                ) from exc

        backend = keyring_module.get_keyring()
        backend_name = type(backend).__name__.lower()
        backend_module = type(backend).__module__.lower()
        if "winvault" not in backend_name and "windows" not in backend_module:
            raise ExecutorError(
                "Refusing to store the device token: keyring is not using the "
                "Windows Credential Manager backend."
            )
        if not isinstance(service_name, str) or not service_name.strip() or len(service_name) > 128:
            raise ExecutorError("Credential service name must contain 1 to 128 characters.")
        self.service_name = service_name.strip()
        self._keyring = keyring_module

    def load(self) -> tuple[str | None, str | None]:
        token = self._keyring.get_password(self.service_name, TOKEN_ACCOUNT)
        device_id = self._keyring.get_password(self.service_name, DEVICE_ID_ACCOUNT)
        if bool(token) != bool(device_id):
            self.clear()
            return None, None
        return token, device_id

    def load_signing_key(self) -> str | None:
        return self._keyring.get_password(self.service_name, SIGNING_KEY_ACCOUNT)

    def save_signing_key(self, private_key_pem: str) -> None:
        self._keyring.set_password(self.service_name, SIGNING_KEY_ACCOUNT, private_key_pem)
        if self._keyring.get_password(self.service_name, SIGNING_KEY_ACCOUNT) != private_key_pem:
            self.clear()
            raise ExecutorError("Windows Credential Manager did not verify the stored device signing key.")

    def save(self, token: str, device_id: str) -> None:
        if not token or not device_id:
            raise ExecutorError("The backend returned incomplete device credentials.")
        self._keyring.set_password(self.service_name, TOKEN_ACCOUNT, token)
        try:
            self._keyring.set_password(self.service_name, DEVICE_ID_ACCOUNT, device_id)
        except Exception:
            try:
                self._keyring.delete_password(self.service_name, TOKEN_ACCOUNT)
            except Exception:
                pass
            raise
        if self._keyring.get_password(self.service_name, TOKEN_ACCOUNT) != token:
            self.clear()
            raise ExecutorError("Windows Credential Manager did not verify the stored token.")

    def clear(self) -> None:
        for account in (TOKEN_ACCOUNT, DEVICE_ID_ACCOUNT, SIGNING_KEY_ACCOUNT):
            try:
                self._keyring.delete_password(self.service_name, account)
            except Exception:
                pass


class DesktopExecutor:
    """Poll the CHERRY AI agent API and execute its allow-listed desktop steps."""

    def __init__(
        self,
        base_url: str | None = None,
        session: Any | None = None,
        credential_store: Any | None = None,
        poll_interval: float | None = None,
        heartbeat_interval: float | None = None,
        lease_heartbeat_interval: float | None = None,
        request_timeout: float = 15.0,
        verification_timeout: float = 4.0,
        stop_event: threading.Event | None = None,
    ) -> None:
        self.base_url = (base_url or os.getenv(
            "CHERRY_BACKEND_URL", "http://127.0.0.1:8000"
        )).strip().rstrip("/")
        self._validate_base_url(self.base_url)
        self.session = session or requests.Session()
        self.credentials = credential_store or WindowsCredentialStore()
        self.poll_interval = max(
            1.0, float(poll_interval or os.getenv("CHERRY_POLL_INTERVAL", "5"))
        )
        self.heartbeat_interval = max(
            10.0, float(heartbeat_interval or os.getenv("CHERRY_HEARTBEAT_INTERVAL", "60"))
        )
        self.lease_heartbeat_interval = max(
            1.0, float(lease_heartbeat_interval or min(self.heartbeat_interval, 60.0))
        )
        self._request_lock = threading.RLock()
        self.request_timeout = max(2.0, float(request_timeout))
        self.verification_timeout = max(0.5, float(verification_timeout))
        self.stop_event = stop_event or threading.Event()
        self._active_task_id: str | None = None
        self._screen_change_baselines: dict[str, dict[str, Any]] = {}
        from desktop.screen_observation_lifecycle import ScreenObservationSessionStore
        self._screen_observation_sessions = ScreenObservationSessionStore(ttl_seconds=30, max_sessions=8)
        self.device_token, self.device_id = self.credentials.load()
        self.signing_private_key_pem = (
            self.credentials.load_signing_key()
            if hasattr(self.credentials, "load_signing_key") else None
        )

    @staticmethod
    def _validate_base_url(value: str) -> None:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ExecutorError("CHERRY_BACKEND_URL must be a valid HTTP or HTTPS URL.")
        if parsed.scheme == "http" and parsed.hostname not in {
            "127.0.0.1", "::1", "localhost"
        }:
            raise ExecutorError("Use HTTPS for non-loopback backend connections.")

    def _request(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        admin_token: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        bearer = token or admin_token
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        try:
            with self._request_lock:
                response = self.session.request(
                    method,
                    f"{self.base_url}{path}",
                    headers=headers,
                    json=payload,
                    timeout=self.request_timeout,
                )
        except requests.RequestException:
            raise
        status = int(getattr(response, "status_code", 0))
        if status == 401:
            raise AuthenticationError(
                "The backend rejected the credential. The device may be revoked; "
                "revoke it administratively and pair it again."
            )
        if status in {408, 429} or 500 <= status <= 599:
            raise TransientApiError(f"{method} {path} returned temporary HTTP {status}.")
        if status < 200 or status >= 300:
            try:
                body = response.json()
                detail = body.get("detail") or body.get("message") or "Backend request failed."
            except Exception:
                detail = "Backend request failed."
            raise ApiError(f"{method} {path} returned HTTP {status}: {detail}")
        try:
            data = response.json()
        except Exception as exc:
            raise ApiError(f"{method} {path} did not return valid JSON.") from exc
        if not isinstance(data, dict):
            raise ApiError(f"{method} {path} returned an unexpected response.")
        if data.get("success") is False:
            raise ApiError(str(data.get("detail") or data.get("error") or "Backend rejected the request."))
        return data

    def pair_device(self, admin_token: str, label: str | None = None) -> dict[str, Any]:
        """Create a one-time pairing code, exchange it, and store only device credentials."""
        if not admin_token or not admin_token.strip():
            raise ExecutorError("An administrator token is required for initial pairing.")
        pairing_response = self._request(
            "POST",
            "/agent/devices/pairing",
            admin_token=admin_token.strip(),
            payload={
                "platform": "desktop",
                "label": (label or f"CHERRY AI Windows ({os.getenv('COMPUTERNAME', 'PC')})")[:80],
            },
        )
        pairing = pairing_response.get("pairing")
        code = pairing.get("pairing_code") if isinstance(pairing, dict) else None
        if not isinstance(code, str) or len(code) < 20:
            raise ApiError("The pairing endpoint did not return a valid short-lived pairing code.")

        # Generate the device key locally. The private key never leaves the
        # Windows Credential Manager; only its public half is registered.
        private_key = ec.generate_private_key(ec.SECP256R1())
        private_key_pem = private_key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode("ascii")
        public_key_pem = private_key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode("ascii")

        # The pairing code is the one-time bootstrap credential. The admin token
        # is deliberately not sent to the completion endpoint or stored anywhere.
        completed = self._request(
            "POST",
            "/agent/devices/pair",
            payload={
                "pairing_code": code,
                "capabilities": list(SUPPORTED_CAPABILITIES),
                "public_key_pem": public_key_pem,
            },
        )
        device = completed.get("device")
        if not isinstance(device, dict):
            raise ApiError("The pairing endpoint did not return a device object.")
        token = device.get("device_token")
        device_id = device.get("device_id")
        self.credentials.save(str(token or ""), str(device_id or ""))
        if not hasattr(self.credentials, "save_signing_key"):
            self.credentials.clear()
            raise ExecutorError("Credential store cannot securely persist the device signing key.")
        try:
            self.credentials.save_signing_key(private_key_pem)
        except Exception:
            self.credentials.clear()
            raise
        self.signing_private_key_pem = private_key_pem
        self.device_token = str(token)
        self.device_id = str(device_id)
        LOGGER.info("Desktop device paired; device credentials saved to Windows Credential Manager.")
        return {
            "device_id": self.device_id,
            "platform": device.get("platform"),
            "label": device.get("label"),
            "capabilities": device.get("capabilities", []),
        }

    def _require_device_credentials(self) -> tuple[str, str]:
        if not self.device_token or not self.device_id:
            raise ExecutorError("This computer is not paired. Run with --pair first.")
        return self.device_token, self.device_id

    def sync_capabilities_once(self) -> dict[str, Any]:
        """Refresh backend capability registration without requiring a destructive re-pair."""
        token, device_id = self._require_device_credentials()
        data = self._request(
            "PUT",
            f"/agent/devices/{device_id}/capabilities",
            token=token,
            payload={"capabilities": list(SUPPORTED_CAPABILITIES)},
        )
        device = data.get("device") or {}
        if device.get("device_id") != device_id or set(device.get("capabilities", [])) != set(SUPPORTED_CAPABILITIES):
            raise ApiError("Backend did not confirm the desktop capability refresh.")
        LOGGER.info("Paired desktop capabilities synchronized.")
        return device

    def heartbeat_once(self) -> dict[str, Any]:
        token, device_id = self._require_device_credentials()
        data = self._request(
            "POST", f"/agent/devices/{device_id}/heartbeat", token=token
        )
        device = data.get("device") or {}
        LOGGER.debug("Heartbeat acknowledged; status=%s", device.get("status", "unknown"))
        return device

    def list_available_tasks(self) -> list[dict[str, Any]]:
        token, _ = self._require_device_credentials()
        data = self._request("GET", "/agent/tasks/available", token=token)
        tasks = data.get("tasks", [])
        if not isinstance(tasks, list):
            raise ApiError("The available-tasks response did not contain a list.")
        return [item for item in tasks if isinstance(item, dict)]

    def claim_step(self, task_id: str) -> dict[str, Any] | None:
        token, _ = self._require_device_credentials()
        # The actual API claims the next step at task level; it does not accept
        # step_id in this route. The response contains the complete step object.
        data = self._request(
            "POST", f"/agent/tasks/{task_id}/claim", token=token
        )
        step = data.get("step")
        return step if isinstance(step, dict) else None

    def renew_step_lease(self, task_id: str, step_id: str) -> dict[str, Any]:
        token, _ = self._require_device_credentials()
        data = self._request(
            "POST",
            f"/agent/tasks/{task_id}/steps/{step_id}/lease",
            token=token,
        )
        lease = data.get("lease")
        if not isinstance(lease, dict) or lease.get("claimed_by") != self.device_id:
            raise ApiError("Backend did not confirm renewal for this desktop's execution claim.")
        return lease

    def _execute_with_lease_heartbeat(
        self, task_id: str, step: dict[str, Any]
    ) -> tuple[dict[str, Any], bool]:
        """Keep a live claim renewed while an OS action runs; never replay on lease loss."""
        step_id = step.get("step_id")
        if not isinstance(step_id, str) or not step_id:
            raise ApiError("Cannot heartbeat a task step without a valid step ID.")
        stop_heartbeat = threading.Event()
        lease_lost = threading.Event()

        def renew_loop() -> None:
            while not stop_heartbeat.wait(self.lease_heartbeat_interval):
                try:
                    self.renew_step_lease(task_id, step_id)
                except AuthenticationError:
                    LOGGER.exception("Desktop task lease authentication failed; execution claim is no longer trusted.")
                    lease_lost.set()
                    return
                except TransientApiError as exc:
                    # TransientApiError subclasses ApiError; catch it first so
                    # temporary 408/429/5xx responses retry without fencing the claim.
                    LOGGER.warning("Temporary backend response during lease renewal; retrying without replay: %s", exc)
                except ApiError as exc:
                    LOGGER.error("Desktop task lease renewal was rejected; refusing to report this action as verified: %s", exc)
                    lease_lost.set()
                    return
                except requests.RequestException as exc:
                    # A transient network failure is not proof that the lease
                    # expired; retry on the next interval. The backend remains
                    # authoritative and rejects late results if ownership changed.
                    LOGGER.warning("Task lease renewal network error; retrying without replay: %s", type(exc).__name__)

        heartbeat = threading.Thread(
            target=renew_loop, name="cherry-task-lease-heartbeat", daemon=True,
        )
        heartbeat.start()
        try:
            outcome = self.execute_step(step)
        finally:
            stop_heartbeat.set()
            heartbeat.join(timeout=min(self.request_timeout + 1.0, 5.0))
        return outcome, lease_lost.is_set()

    @staticmethod
    def _safe_url(value: Any) -> str:
        if not isinstance(value, str) or len(value) > 2048:
            raise UnsupportedCapability("A valid HTTPS URL is required.")
        value = value.strip()
        parsed = urlsplit(value)
        if (
            parsed.scheme.lower() != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or any(ord(char) < 32 for char in value)
        ):
            raise UnsupportedCapability("Only valid HTTPS URLs without embedded credentials are allowed.")
        return value

    @staticmethod
    def _volume_value(arguments: dict[str, Any]) -> int:
        raw = next(
            (arguments.get(key) for key in ("percent", "volume", "value", "level") if key in arguments),
            None,
        )
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise UnsupportedCapability("Volume steps require a numeric percent from 0 to 100.")
        value = int(raw)
        if value < 0 or value > 100 or value != raw:
            raise UnsupportedCapability("Volume must be a whole-number percentage from 0 to 100.")
        return value

    def _build_command(self, step: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        capability = step.get("capability")
        arguments = step.get("arguments") or {}
        if not isinstance(arguments, dict):
            raise UnsupportedCapability("Step arguments must be an object.")

        if capability == "device.app.launch":
            app = arguments.get("app")
            if not isinstance(app, str):
                raise UnsupportedCapability("Application launch requires an app alias.")
            app = app.strip().lower()
            if app not in SAFE_APP_ALIASES or app not in APP_ALIASES:
                raise UnsupportedCapability("This application is not in the desktop launch allow-list.")
            _, process_name = APP_ALIASES[app]
            return f"open {app}", {
                "kind": "process",
                "process_name": process_name,
                "app": app,
            }

        if capability == "device.browser.open_url":
            url = self._safe_url(arguments.get("url"))
            return f"open {url}", {"kind": "browser_url", "url": url}

        if capability == "device.volume.set":
            percent = self._volume_value(arguments)
            return f"set volume to {percent}%", {
                "kind": "volume_set",
                "percent": percent,
            }

        if capability == "device.keyboard.shortcut":
            shortcut = arguments.get("shortcut")
            if not isinstance(shortcut, str) or shortcut not in ALLOWED_SHORTCUTS:
                raise UnsupportedCapability("Shortcut is not on the fixed CHERRY AI allow-list.")
            return f"approved shortcut {shortcut}", {"kind": "keyboard_shortcut", "shortcut": shortcut}

        if capability == "device.keyboard.type_text":
            text_value = arguments.get("text")
            if not isinstance(text_value, str) or not 1 <= len(text_value) <= 500:
                raise UnsupportedCapability("Text input must contain 1–500 characters.")
            if len(text_value.encode("utf-16-le")) // 2 > 1000 or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in text_value):
                raise UnsupportedCapability("Text input contains unsupported control characters or exceeds the UTF-16 limit.")
            return "approved plain-text input", {"kind": "keyboard_text", "text": text_value}

        if capability == "device.volume.action":
            action = str(arguments.get("action") or "").strip().lower()
            commands = {
                "up": "volume up",
                "down": "volume down",
            }
            if action not in commands:
                raise UnsupportedCapability(
                    "This executor currently supports volume up/down only. "
                    "Mute-state readback is not available, so mute/unmute is not dispatched."
                )
            return commands[action], {"kind": "volume_action", "action": action}

        if capability == "screen.observe":
            if arguments not in ({}, None):
                raise UnsupportedCapability("Screen observation does not accept additional arguments.")
            return "approved foreground-window observation", {"kind": "screen_observe"}

        if capability == "screen.capture_ocr":
            if arguments not in ({}, None):
                raise UnsupportedCapability("Visual screen capture does not accept arguments.")
            return "approved active-window screenshot and local OCR", {"kind": "screen_capture_ocr"}

        if capability == "screen.inspect_elements":
            if arguments not in ({}, None):
                raise UnsupportedCapability("UI element inspection does not accept arguments.")
            return "approved Windows UI Automation element inspection", {"kind": "screen_inspect_elements"}

        if capability == "screen.inspect_context":
            if arguments not in ({}, None):
                raise UnsupportedCapability("Unified screen context inspection does not accept arguments.")
            return "approved unified OCR and UI Automation screen context", {"kind": "screen_inspect_context"}
        if capability == "screen.verify_text":
            expected = arguments.get("expected_text")
            confidence = arguments.get("minimum_confidence", 70)
            app_name = arguments.get("expected_application_name")
            if (set(arguments) - {"expected_text", "minimum_confidence", "expected_application_name"}
                    or not isinstance(expected, str) or not 1 <= len(expected.strip()) <= 200
                    or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in expected)
                    or isinstance(confidence, bool) or not isinstance(confidence, int) or not 35 <= confidence <= 95
                    or (app_name is not None and (not isinstance(app_name, str) or not 1 <= len(app_name.strip()) <= 128
                        or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in app_name)))):
                raise UnsupportedCapability("Screen text verification requires a bounded exact phrase, a confidence floor from 35 to 95, and an optional expected executable name.")
            return "approved fresh OCR verification of an exact expected screen phrase", {
                "kind": "screen_verify_text",
                "expected_text": expected.strip(),
                "minimum_confidence": confidence,
                "expected_application_name": app_name.strip() if isinstance(app_name, str) else None,
            }
        if capability == "screen.verify_change":
            threshold = arguments.get("minimum_change_score", 10)
            app_name = arguments.get("expected_application_name")
            if (set(arguments) - {"minimum_change_score", "expected_application_name"}
                    or isinstance(threshold, bool) or not isinstance(threshold, int) or not 5 <= threshold <= 100
                    or (app_name is not None and (not isinstance(app_name, str) or not 1 <= len(app_name.strip()) <= 128
                        or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in app_name)))):
                raise UnsupportedCapability("Screen change verification requires a threshold from 5 to 100 and an optional exact executable name.")
            return "approved fresh OCR/UI Automation fingerprint change verification", {
                "kind": "screen_verify_change",
                "minimum_change_score": threshold,
                "expected_application_name": app_name.strip() if isinstance(app_name, str) else None,
            }

        if capability == "screen.verify_control":
            expected = arguments.get("expected_name")
            control_type = arguments.get("control_type")
            app_name = arguments.get("expected_application_name")
            if (set(arguments) - {"expected_name", "control_type", "expected_application_name"}
                    or not isinstance(expected, str) or not 1 <= len(expected.strip()) <= 160
                    or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in expected)
                    or (control_type is not None and (not isinstance(control_type, str) or control_type not in {"Button", "Hyperlink", "MenuItem", "TabItem", "CheckBox", "RadioButton"}))
                    or (app_name is not None and (not isinstance(app_name, str) or not 1 <= len(app_name.strip()) <= 128
                        or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in app_name)))):
                raise UnsupportedCapability("UI control verification requires an exact bounded label, an optional supported control type, and an optional executable name.")
            return "approved exact accessible control presence verification", {
                "kind": "screen_verify_control",
                "expected_name": expected.strip(),
                "control_type": control_type,
                "expected_application_name": app_name.strip() if isinstance(app_name, str) else None,
            }

        if capability == "device.ui.click_named_element":
            name = arguments.get("name")
            control_type = arguments.get("control_type")
            if (set(arguments) not in ({"name"}, {"name", "control_type"})
                    or not isinstance(name, str) or not 1 <= len(name.strip()) <= 160
                    or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in name)
                    or (control_type is not None and control_type not in {"Button", "Hyperlink", "MenuItem", "TabItem", "CheckBox", "RadioButton"})):
                raise UnsupportedCapability("Named UI click requires an exact visible label and an optional supported control type.")
            from desktop.ui_automation import is_safe_click_label
            if not is_safe_click_label(name):
                raise UnsupportedCapability("This control label is blocked as a consequential action.")
            return f"approved exact UI control click ({name.strip()})", {"kind": "ui_click_named_element", "name": name.strip(), "control_type": control_type}

        if capability == "device.ui.click_element":
            element_id = arguments.get("element_id")
            if set(arguments) != {"element_id"} or not isinstance(element_id, str) or len(element_id) != 20 or any(char not in "0123456789abcdef" for char in element_id):
                raise UnsupportedCapability("A fresh 20-character UI element ID from screen inspection is required.")
            return f"approved precise UI element click ({element_id})", {"kind": "ui_click_element", "element_id": element_id}

        if capability == "device.files.create_text":
            root = arguments.get("root")
            relative_path = arguments.get("relative_path")
            content = arguments.get("content")
            if set(arguments) != {"root", "relative_path", "content"} or root not in {"desktop", "documents", "downloads"} or not isinstance(relative_path, str) or not 1 <= len(relative_path) <= 512:
                raise UnsupportedCapability("Choose a supported known folder and one short relative destination path.")
            from pathlib import PureWindowsPath
            candidate = PureWindowsPath(relative_path)
            blocked = ("secret", "password", "credential", "token", "private", "id_rsa", "apikey", "api_key")
            if candidate.is_absolute() or candidate.drive or ".." in candidate.parts or any(ch in relative_path for ch in '< >:"|?*'.replace(" ", "")) or any(ord(ch) < 32 for ch in relative_path) or candidate.suffix.casefold() not in {".txt", ".md"} or candidate.name.startswith(".") or any(part in candidate.name.casefold() for part in blocked):
                raise UnsupportedCapability("Only non-sensitive relative TXT or Markdown destinations can be created.")
            if not isinstance(content, str) or not 1 <= len(content) <= 4000 or chr(0) in content or any(ord(ch) < 32 and ord(ch) not in {9, 10, 13} for ch in content):
                raise UnsupportedCapability("New text file content must contain 1–4,000 characters without unsupported controls.")
            return f"approved create-only file {root}/{relative_path}", {
                "kind": "files_create_text", "root": root,
                "relative_path": relative_path, "content": content,
            }

        if capability == "device.files.preview":
            root = arguments.get("root")
            relative_path = arguments.get("relative_path")
            if set(arguments) != {"root", "relative_path"} or root not in {"desktop", "documents", "downloads"} or not isinstance(relative_path, str) or not 1 <= len(relative_path) <= 512:
                raise UnsupportedCapability("Choose a supported known folder and one short relative file path.")
            from pathlib import PureWindowsPath
            candidate = PureWindowsPath(relative_path)
            blocked = ("secret", "password", "credential", "token", "private", "id_rsa", "apikey", "api_key")
            if candidate.is_absolute() or candidate.drive or ".." in candidate.parts or any(ch in relative_path for ch in '< >:"|?*'.replace(" ", "")) or any(ord(ch) < 32 for ch in relative_path) or candidate.suffix.casefold() not in {".txt", ".md", ".csv", ".log"} or candidate.name.startswith(".") or any(part in candidate.name.casefold() for part in blocked):
                raise UnsupportedCapability("Only non-sensitive relative TXT, Markdown, CSV, or LOG files can be previewed.")
            return f"approved preview of {root}/{relative_path}", {
                "kind": "files_preview", "root": root, "relative_path": relative_path,
            }

        if capability == "device.files.list":
            root = arguments.get("root")
            relative_path = arguments.get("relative_path", ".")
            if root not in {"desktop", "documents", "downloads"} or not isinstance(relative_path, str) or len(relative_path) > 512:
                raise UnsupportedCapability("Choose a supported known folder and a short relative path.")
            from pathlib import PureWindowsPath
            candidate = PureWindowsPath(relative_path)
            if candidate.is_absolute() or candidate.drive or ".." in candidate.parts or any(ch in relative_path for ch in '< >:"|?*'.replace(" ", "")) or any(ord(ch) < 32 for ch in relative_path):
                raise UnsupportedCapability("Absolute paths and parent-folder traversal are not allowed.")
            return f"approved list of {root}/{relative_path}", {
                "kind": "files_list", "root": root, "relative_path": relative_path,
            }

        if capability in {"device.mouse.click", "device.mouse.scroll"}:
            x, y = arguments.get("x"), arguments.get("y")
            session_id = arguments.get("observation_session_id")
            window_identity = arguments.get("window_identity")
            allowed = {"x", "y", "observation_session_id", "window_identity", "coordinate_space"}
            if capability == "device.mouse.click":
                allowed.add("button")
            else:
                allowed.add("delta")
            if (set(arguments) - allowed or not {"x", "y", "observation_session_id", "window_identity", "coordinate_space"}.issubset(arguments)
                    or arguments.get("coordinate_space") != "absolute_screen_pixels"):
                raise UnsupportedCapability("Mouse actions require coordinates bound to a fresh task observation session and foreground window identity.")
            if (isinstance(x, bool) or not isinstance(x, int) or isinstance(y, bool) or not isinstance(y, int)
                    or not (0 <= x <= 32767 and 0 <= y <= 32767)
                    or not isinstance(session_id, str) or not isinstance(window_identity, str)):
                raise UnsupportedCapability("Mouse target coordinates or observation identity are invalid.")
            if session_id == "latest" and window_identity == "latest":
                if not self._active_task_id:
                    raise UnsupportedCapability("Latest observation can only be resolved inside an active task.")
                latest = self._screen_observation_sessions.latest(self._active_task_id)
                if not isinstance(latest, dict):
                    raise UnsupportedCapability("No fresh screen observation exists for this task; inspect the screen first.")
                session_id = latest["session_id"]
                foreground = latest.get("observation", {}).get("foreground_window", {})
                window_identity = foreground.get("window_identity")
            if (not re.fullmatch(r"[0-9a-f]{32}", session_id)
                    or not isinstance(window_identity, str) or not re.fullmatch(r"[0-9a-f]{24}", window_identity)):
                raise UnsupportedCapability("Mouse target coordinates or observation identity are invalid.")
            self._validate_mouse_observation(session_id, window_identity, x, y)
            if capability == "device.mouse.click":
                button = arguments.get("button", "left")
                if not isinstance(button, str) or button not in {"left", "right"}:
                    raise UnsupportedCapability("Only left and right mouse clicks are supported.")
                return f"approved grounded {button} click at ({x}, {y})", {
                    "kind": "mouse_click", "x": x, "y": y, "button": button,
                    "observation_session_id": session_id, "window_identity": window_identity,
                    "coordinate_space": "absolute_screen_pixels",
                }
            delta = arguments.get("delta")
            if isinstance(delta, bool) or not isinstance(delta, int) or delta == 0 or abs(delta) > 1200 or delta % 120:
                raise UnsupportedCapability("Scroll delta must be a non-zero multiple of 120 between -1200 and 1200.")
            return f"approved grounded scroll {delta} at ({x}, {y})", {
                "kind": "mouse_scroll", "x": x, "y": y, "delta": delta,
                "observation_session_id": session_id, "window_identity": window_identity,
                "coordinate_space": "absolute_screen_pixels",
            }

        raise UnsupportedCapability(f"Unsupported desktop capability: {capability!r}.")

    @staticmethod
    def _dispatch_approved_screen_observation() -> dict[str, Any]:
        """Read bounded accessible UI labels from the foreground window after consent."""
        if not _is_windows_platform():
            raise UnsupportedCapability("Screen observation is available only on Windows.")
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetWindowRect.restype = wintypes.BOOL
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
        user32.MessageBoxW.restype = ctypes.c_int

        self._validate_mouse_observation(observation_session_id, window_identity, x, y)
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            raise UnsupportedCapability("No foreground application is available.")
        title_buffer = ctypes.create_unicode_buffer(512)
        title_len = user32.GetWindowTextW(hwnd, title_buffer, len(title_buffer))
        title = title_buffer.value[:max(0, title_len)].strip()
        lowered = title.lower()
        if not title or "cherry ai" in lowered or "vosi" in lowered:
            raise UnsupportedCapability("Refusing to observe CHERRY AI or an unidentified window.")

        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            raise UnsupportedCapability("The foreground window bounds could not be read.")

        prompt = (
            f'CHERRY AI requests to read up to 30 visible UI labels from "{title}". '
            "Text-entry controls are excluded. The captured labels and coordinates "
            "will be sent to your CHERRY AI task service, retained in this task receipt, and redacted when task data is next accessed after one hour. "
            "Continue?"
        )
        if user32.MessageBoxW(hwnd, prompt, "Approve CHERRY AI screen observation",
                              0x00000004 | 0x00000030 | 0x00040000) != 6:
            raise UnsupportedCapability("Local Windows user declined screen observation.")
        if user32.GetForegroundWindow() != hwnd:
            raise UnsupportedCapability("Foreground app changed after approval; observation was cancelled.")

        controls: list[dict[str, Any]] = []
        enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def collect(child_hwnd, _lparam):
            if len(controls) >= 30:
                return False
            if not user32.IsWindowVisible(child_hwnd):
                return True
            class_buffer = ctypes.create_unicode_buffer(128)
            class_len = user32.GetClassNameW(child_hwnd, class_buffer, len(class_buffer))
            class_name = class_buffer.value[:max(0, class_len)]
            # Never read edit controls: they may contain passwords, messages,
            # search queries, or other user-entered private content.
            if not class_name or "edit" in class_name.casefold() or "password" in class_name.casefold():
                return True
            text_buffer = ctypes.create_unicode_buffer(512)
            text_len = user32.GetWindowTextW(child_hwnd, text_buffer, len(text_buffer))
            label = text_buffer.value[:max(0, text_len)].strip()
            if not label:
                return True
            child_rect = wintypes.RECT()
            if not user32.GetWindowRect(child_hwnd, ctypes.byref(child_rect)):
                return True
            controls.append({
                "class": class_name[:32],
                "text": label[:64],
                "bounds": {
                    "left": int(child_rect.left), "top": int(child_rect.top),
                    "right": int(child_rect.right), "bottom": int(child_rect.bottom),
                },
            })
            return len(controls) < 30

        callback = enum_proc_type(collect)
        user32.EnumChildWindows.argtypes = [wintypes.HWND, enum_proc_type, wintypes.LPARAM]
        user32.EnumChildWindows.restype = wintypes.BOOL
        user32.EnumChildWindows(hwnd, callback, 0)
        if user32.GetForegroundWindow() != hwnd:
            raise UnsupportedCapability("Foreground app changed during observation; captured UI text was discarded.")
        return {
            "success": True,
            "observation": {
                "window_title": title[:200],
                "window_bounds": {
                    "left": int(rect.left), "top": int(rect.top),
                    "right": int(rect.right), "bottom": int(rect.bottom),
                },
                "control_count": len(controls),
                "truncated": len(controls) >= 30,
                "controls": controls,
                "method": "windows_visible_child_control_text",
                "limitations": "This is accessible UI text only, not a screenshot or OCR. Editable controls are excluded; canvas-rendered or inaccessible content may be absent.",
            },
        }

    @staticmethod
    def _dispatch_approved_file_create(root: str, relative_path: str, content: str) -> dict[str, Any]:
        """Create one new text file after origin-device and native Windows approval."""
        if not _is_windows_platform():
            raise UnsupportedCapability("Known-folder file creation is available only on Windows.")
        from desktop.file_access import FileAccessError, create_known_text_file
        display_target = f"{root}/{relative_path}"
        preview = content[:200] + ("..." if len(content) > 200 else "")
        prompt = (
            f"CHERRY AI requests to create a new file at:\\n{display_target}"
            f"\\n\\nContent preview:\\n{preview}"
            "\\n\\nThis creates a new TXT/Markdown file only. Existing files will never be overwritten. Approved content is stored for task execution and redacted when task data is next accessed after one hour. Continue?"
        )
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
        user32.MessageBoxW.restype = ctypes.c_int
        if user32.MessageBoxW(None, prompt, "Approve CHERRY AI new text file",
                              0x00000004 | 0x00000030 | 0x00040000) != 6:
            raise UnsupportedCapability("Local Windows user declined new file creation.")
        try:
            result = create_known_text_file(root, relative_path, content)
        except FileAccessError as exc:
            raise UnsupportedCapability(str(exc)) from exc
        result["target"] = display_target
        result["method"] = "atomic_create_only_after_native_local_approval"
        return {"success": True, "created_file": result}

    @staticmethod
    def _dispatch_approved_file_preview(root: str, relative_path: str) -> dict[str, Any]:
        """Preview one bounded UTF-8 text file after two explicit approvals."""
        if not _is_windows_platform():
            raise UnsupportedCapability("File preview is available only on Windows.")
        from desktop.file_access import FileAccessError, preview_known_file, resolve_known_file
        try:
            target = resolve_known_file(root, relative_path)
        except FileAccessError as exc:
            raise UnsupportedCapability(str(exc)) from exc
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
        user32.MessageBoxW.restype = ctypes.c_int
        prompt = (
            f"CHERRY AI requests to preview up to 4,000 characters from:\\n{target}"
            "\\n\\nThe preview will be sent to your CHERRY AI task service, retained in this task receipt, and redacted when task data is next accessed after one hour. Continue?"
        )
        if user32.MessageBoxW(None, prompt, "Approve CHERRY AI file preview",
                              0x00000004 | 0x00000030 | 0x00040000) != 6:
            raise UnsupportedCapability("Local Windows user declined file preview.")
        try:
            preview = preview_known_file(root, relative_path)
        except FileAccessError as exc:
            raise UnsupportedCapability(str(exc)) from exc
        preview["target_file"] = str(target)
        preview["method"] = "bounded_utf8_file_preview_after_native_local_approval"
        return {"success": True, "preview": preview}

    @staticmethod
    def _dispatch_approved_file_list(root: str, relative_path: str) -> dict[str, Any]:
        """List one approved known folder after a native Windows confirmation."""
        if not _is_windows_platform():
            raise UnsupportedCapability("Known-folder access is available only on Windows.")
        from desktop.file_access import FileAccessError, list_known_folder, resolve_known_folder
        try:
            target = resolve_known_folder(root, relative_path)
        except FileAccessError as exc:
            raise UnsupportedCapability(str(exc)) from exc
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, ctypes.c_wchar_p, wintypes.UINT]
        user32.MessageBoxW.restype = ctypes.c_int
        display_path = str(target)
        prompt = (
            f"CHERRY AI requests permission to list names and basic metadata in:\\n{display_path}"
            "\\n\\nNo file contents will be opened or uploaded; folder names and metadata will be retained in this task receipt and redacted after one hour on the next task read. Continue?"
        )
        if user32.MessageBoxW(None, prompt, "Approve CHERRY AI folder listing",
                              0x00000004 | 0x00000030 | 0x00040000) != 6:
            raise UnsupportedCapability("Local Windows user declined folder listing.")
        try:
            listing = list_known_folder(root, relative_path)
        except FileAccessError as exc:
            raise UnsupportedCapability(str(exc)) from exc
        listing["target_folder"] = display_path
        listing["method"] = "known_folder_listing_after_native_local_approval"
        return {"success": True, "listing": listing}

    def _validate_mouse_observation(
        self, session_id: str, expected_window_identity: str, x: int, y: int
    ) -> dict[str, Any]:
        task_id = self._active_task_id
        if not task_id:
            raise UnsupportedCapability("Grounded mouse input must be part of an active task.")
        session = self._screen_observation_sessions.get(session_id, task_id=task_id)
        if not isinstance(session, dict):
            raise UnsupportedCapability("Mouse observation is missing, expired, or belongs to another task; inspect the screen again.")
        observation = session.get("observation", {})
        foreground = observation.get("foreground_window") if isinstance(observation, dict) else None
        if (not isinstance(foreground, dict) or foreground.get("window_identity") != expected_window_identity
                or foreground.get("coordinate_space") != "absolute_screen_pixels"):
            raise UnsupportedCapability("Mouse target does not match the foreground identity in its observation.")
        bounds = foreground.get("bounds")
        if (not isinstance(bounds, dict)
                or any(isinstance(bounds.get(key), bool) or not isinstance(bounds.get(key), int) for key in ("left", "top", "right", "bottom"))
                or not (bounds["left"] <= x < bounds["right"] and bounds["top"] <= y < bounds["bottom"])):
            raise UnsupportedCapability("Mouse coordinates must fall inside the observed foreground window bounds.")
        from desktop.screen_context import ScreenContextError, _read_foreground_window_metadata
        try:
            current = _read_foreground_window_metadata()
        except ScreenContextError as exc:
            raise UnsupportedCapability(f"Could not re-identify the current foreground window: {exc}") from exc
        if current.get("window_identity") != expected_window_identity:
            raise UnsupportedCapability("Foreground application changed after observation; inspect the new screen before acting.")
        current_bounds = current.get("bounds", {})
        if not (current_bounds.get("left", 1) <= x < current_bounds.get("right", 0)
                and current_bounds.get("top", 1) <= y < current_bounds.get("bottom", 0)):
            raise UnsupportedCapability("Foreground window moved after observation; inspect it again before acting.")
        return session

    def _dispatch_approved_mouse(
        self, kind: str, x: int, y: int, value: int | str,
        observation_session_id: str, window_identity: str,
    ) -> dict[str, Any]:
        """Dispatch one bounded mouse action after target-bound Windows consent."""
        if not _is_windows_platform():
            raise UnsupportedCapability("Approved mouse input is available only on Windows.")
        if not (0 <= x <= 32767 and 0 <= y <= 32767):
            raise UnsupportedCapability("Mouse coordinates are outside supported bounds.")
        if kind == "click" and value not in {"left", "right"}:
            raise UnsupportedCapability("Only left and right clicks are supported.")
        if kind == "scroll" and (isinstance(value, bool) or not isinstance(value, int) or value == 0 or abs(value) > 1200 or value % 120):
            raise UnsupportedCapability("Scroll must be a bounded multiple of 120.")
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetWindowRect.restype = wintypes.BOOL
        user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
        user32.SetCursorPos.restype = wintypes.BOOL
        user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
        user32.MessageBoxW.restype = ctypes.c_int
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            raise UnsupportedCapability("No foreground application is available.")
        title_buffer = ctypes.create_unicode_buffer(512)
        length = user32.GetWindowTextW(hwnd, title_buffer, len(title_buffer))
        title = title_buffer.value[:max(0, length)]
        if not title.strip() or "cherry ai" in title.lower() or "vosi" in title.lower():
            raise UnsupportedCapability("Refusing mouse input to CHERRY AI or an unidentified window.")
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)) or not (rect.left <= x < rect.right and rect.top <= y < rect.bottom):
            raise UnsupportedCapability("Mouse target must be inside the current foreground window.")
        action = f"{value} click at ({x}, {y})" if kind == "click" else f"scroll {value} at ({x}, {y})"
        caption = "Approve CHERRY AI mouse click" if kind == "click" else "Approve CHERRY AI mouse scroll"
        prompt = f'CHERRY AI requests {action} in "{title}". Review the target and continue?'
        if user32.MessageBoxW(hwnd, prompt, caption, 0x00000004 | 0x00000030 | 0x00040000) != 6:
            raise UnsupportedCapability("Local Windows user declined mouse input.")
        if user32.GetForegroundWindow() != hwnd:
            raise UnsupportedCapability("Foreground app changed after approval; no mouse input was sent.")
        self._validate_mouse_observation(observation_session_id, window_identity, x, y)
        approved_rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(approved_rect)) or not (
            approved_rect.left <= x < approved_rect.right
            and approved_rect.top <= y < approved_rect.bottom
        ):
            raise UnsupportedCapability("The target window moved after approval; the click/scroll was cancelled.")
        if not user32.SetCursorPos(x, y) or user32.GetForegroundWindow() != hwnd:
            raise UnsupportedCapability("Could not safely position the pointer in the approved target.")
        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                        ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_void_p)]

        class INPUTUNION(ctypes.Union):
            pad_count = 4 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
            _fields_ = [("mi", MOUSEINPUT), ("padding", ctypes.c_void_p * pad_count)]

        class INPUT(ctypes.Structure):
            _anonymous_ = ("u",)
            _fields_ = [("type", wintypes.DWORD), ("u", INPUTUNION)]

        user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        user32.SendInput.restype = wintypes.UINT
        if kind == "click":
            down, up = (0x0002, 0x0004) if value == "left" else (0x0008, 0x0010)
            events = [
                INPUT(type=0, u=INPUTUNION(mi=MOUSEINPUT(0, 0, 0, down, 0, None))),
                INPUT(type=0, u=INPUTUNION(mi=MOUSEINPUT(0, 0, 0, up, 0, None))),
            ]
        else:
            events = [INPUT(type=0, u=INPUTUNION(mi=MOUSEINPUT(
                0, 0, int(value) & 0xFFFFFFFF, 0x0800, 0, None
            )))]
        input_array = INPUT * len(events)
        final_rect = wintypes.RECT()
        if user32.GetForegroundWindow() != hwnd or not user32.GetWindowRect(hwnd, ctypes.byref(final_rect)) or not (
            final_rect.left <= x < final_rect.right
            and final_rect.top <= y < final_rect.bottom
        ):
            raise UnsupportedCapability("Foreground focus or target bounds changed before mouse dispatch.")
        sent = int(user32.SendInput(len(events), input_array(*events), ctypes.sizeof(INPUT)))
        if sent != len(events):
            # If Windows accepted a button-down but not its matching release,
            # make a best-effort release before reporting a partial dispatch.
            if kind == "click" and sent >= 1:
                release = INPUT(type=0, u=INPUTUNION(mi=MOUSEINPUT(0, 0, 0, up, 0, None)))
                release_array = INPUT * 1
                user32.SendInput(1, release_array(release), ctypes.sizeof(INPUT))
            raise ExecutorError(
                f"Windows accepted only {sent} of {len(events)} mouse input events; "
                "button-release cleanup was attempted where applicable."
            )
        return {"success": True, "accepted_events": sent, "target_window": title,
                "target": {"x": x, "y": y}, "method": "SendInput_after_native_local_approval",
                "application_outcome_verified": False}

    @staticmethod
    def _dispatch_approved_keyboard(kind: str, value: str) -> dict[str, Any]:
        """Dispatch bounded keyboard input only after a native Windows consent prompt."""
        if not _is_windows_platform():
            raise UnsupportedCapability("Approved keyboard input is available only on Windows.")
        if kind == "shortcut":
            if value not in ALLOWED_SHORTCUTS:
                raise UnsupportedCapability("Shortcut is not on the fixed CHERRY AI allow-list.")
            keys = ALLOWED_SHORTCUTS[value]
            text_value = None
        elif kind == "text":
            if not isinstance(value, str) or not 1 <= len(value) <= 500 or len(value.encode("utf-16-le")) // 2 > 1000:
                raise UnsupportedCapability("Text input must contain 1–500 characters and at most 1,000 UTF-16 units.")
            if any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in value):
                raise UnsupportedCapability("Text input cannot contain control characters, tabs, or line breaks.")
            keys = ()
            text_value = value
        else:
            raise UnsupportedCapability("Unknown keyboard operation.")

        from ctypes import wintypes

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                        ("dwExtraInfo", ctypes.c_void_p)]

        class INPUTUNION(ctypes.Union):
            pad_count = 4 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
            _fields_ = [("ki", KEYBDINPUT), ("padding", ctypes.c_void_p * pad_count)]

        class INPUT(ctypes.Structure):
            _anonymous_ = ("u",)
            _fields_ = [("type", wintypes.DWORD), ("u", INPUTUNION)]

        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
        user32.MessageBoxW.restype = ctypes.c_int
        user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        user32.SendInput.restype = wintypes.UINT
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            raise UnsupportedCapability("No foreground application is available.")
        title_buffer = ctypes.create_unicode_buffer(512)
        title_len = user32.GetWindowTextW(hwnd, title_buffer, len(title_buffer))
        title = title_buffer.value[:max(0, title_len)]
        lowered = title.strip().lower()
        if not lowered or "cherry ai" in lowered or "vosi" in lowered:
            raise UnsupportedCapability("Refusing keyboard input to CHERRY AI or an unidentified window.")
        if kind == "shortcut":
            prompt = f'CHERRY AI requests shortcut {value} in "{title}". This may change or close content. Continue?'
            caption = "Approve CHERRY AI keyboard shortcut"
        else:
            preview = text_value if len(text_value) <= 300 else text_value[:297] + "..."
            prompt = (f'CHERRY AI requests typing this plain text into "{title}":\n\n{preview}'
                      "\n\nNo Enter, Tab, or shortcuts will be sent. This text is retained in the task receipt and redacted when task data is next accessed after one hour. Continue?")
            caption = "Approve CHERRY AI text entry"
        decision = user32.MessageBoxW(hwnd, prompt, caption, 0x00000004 | 0x00000030 | 0x00040000)
        if decision != 6:
            raise UnsupportedCapability("Local Windows user declined keyboard input.")
        if not user32.SetForegroundWindow(hwnd) or user32.GetForegroundWindow() != hwnd:
            raise UnsupportedCapability("Could not safely restore the approved target window.")
        events = []

        def add(vk=0, scan=0, flags=0):
            events.append(INPUT(type=1, u=INPUTUNION(ki=KEYBDINPUT(vk, scan, flags, 0, None))))

        if kind == "shortcut":
            modifiers, key = keys[:-1], keys[-1]
            for vk in modifiers:
                add(vk=vk)
            add(vk=key)
            add(vk=key, flags=0x0002)
            for vk in reversed(modifiers):
                add(vk=vk, flags=0x0002)
        else:
            encoded = text_value.encode("utf-16-le")
            for index in range(0, len(encoded), 2):
                unit = int.from_bytes(encoded[index:index + 2], "little")
                add(scan=unit, flags=0x0004)
                add(scan=unit, flags=0x0004 | 0x0002)
        if user32.GetForegroundWindow() != hwnd:
            raise UnsupportedCapability("Foreground app changed after approval; no keyboard input was sent.")
        array_type = INPUT * len(events)
        sent = user32.SendInput(len(events), array_type(*events), ctypes.sizeof(INPUT))
        if sent != len(events):
            # Release any keys that may have been accepted before SendInput failed.
            cleanup = []
            if kind == "shortcut":
                for vk in reversed((list(keys[:-1]) + [keys[-1]])):
                    cleanup.append(INPUT(type=1, u=INPUTUNION(ki=KEYBDINPUT(vk, 0, 0x0002, 0, None))))
            else:
                for index in range(0, len(encoded), 2):
                    unit = int.from_bytes(encoded[index:index + 2], "little")
                    cleanup.append(INPUT(type=1, u=INPUTUNION(ki=KEYBDINPUT(0, unit, 0x0004 | 0x0002, 0, None))))
            if cleanup:
                cleanup_type = INPUT * len(cleanup)
                user32.SendInput(len(cleanup), cleanup_type(*cleanup), ctypes.sizeof(INPUT))
            raise ExecutorError(f"Windows accepted only {sent} of {len(events)} keyboard events; input may be incomplete and key-release cleanup was attempted.")
        return {"success": True, "accepted_events": int(sent), "target_window": title,
                "method": "SendInput_after_native_local_approval",
                "application_outcome_verified": False}

    @staticmethod
    def _read_windows_volume_percent() -> float | None:
        if os.name != "nt":
            return None
        try:
            packed = ctypes.c_uint()
            result = ctypes.windll.winmm.waveOutGetVolume(0, ctypes.byref(packed))
            if result != 0:
                return None
            left = packed.value & 0xFFFF
            right = (packed.value >> 16) & 0xFFFF
            return ((left + right) / 2) * 100.0 / 65535.0
        except Exception:
            return None

    @staticmethod
    def _process_exists(process_name: str | None, url: str | None = None) -> bool:
        if not process_name:
            return False
        for process in psutil.process_iter(attrs=["name", "exe", "cmdline"]):
            try:
                info = process.info
                names = {
                    str(info.get("name") or "").lower(),
                    Path(str(info.get("exe") or "")).name.lower(),
                }
                if process_name.lower() not in names:
                    continue
                if url:
                    command_line = " ".join(info.get("cmdline") or [])
                    host = urlsplit(url).hostname or ""
                    if url not in command_line and host not in command_line:
                        continue
                return True
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
                continue
        return False

    def _capture_declared_outcome_baseline(self, step: dict[str, Any]) -> None:
        """Capture same-window evidence before an action whose contract expects a change."""
        if not step.get("verification_required") or str(step.get("expected_outcome") or "").strip().casefold() != "change":
            return
        task_id = self._active_task_id
        if not task_id:
            raise UnsupportedCapability("A change-verification step must belong to an active task.")
        from desktop.screen_context import ScreenContextError, capture_screen_context
        from desktop.screen_verification import build_screen_change_baseline
        try:
            context = capture_screen_context()
            observation = context.get("observation", {})
            baseline = build_screen_change_baseline(observation)
            if baseline is None:
                raise UnsupportedCapability("A stable foreground OCR/UI Automation baseline is required before this action.")
            self._screen_change_baselines[task_id] = {
                "baseline": baseline,
                "captured_monotonic": time.monotonic(),
                "window_identity": (observation.get("foreground_window") or {}).get("window_identity"),
            }
        except ScreenContextError as exc:
            raise UnsupportedCapability(f"Could not capture a safe pre-action screen baseline: {exc}") from exc

    def _verify_declared_outcome(self, step: dict[str, Any]) -> dict[str, Any]:
        """Verify a declared text, control, or same-window change outcome after dispatch."""
        contract = str(step.get("expected_outcome") or "").strip()
        task_id = self._active_task_id
        from desktop.screen_context import ScreenContextError, capture_screen_context
        from desktop.screen_verification import (
            verify_expected_screen_text, verify_expected_control,
            verify_screen_context_change,
        )
        from desktop.ui_automation import UIAutomationError
        try:
            if contract.casefold() == "change":
                stored = self._screen_change_baselines.get(task_id or "")
                baseline = stored.get("baseline") if isinstance(stored, dict) else None
                if not isinstance(baseline, dict) or not stored or time.monotonic() - float(stored.get("captured_monotonic", 0)) > 120:
                    return {"verified": False, "method": "same_foreground_ocr_uia_fingerprint_change", "detail": "The pre-action baseline is missing or older than 120 seconds; action outcome remains unverified."}
                context = capture_screen_context()
                observation = context.get("observation", {})
                result = verify_screen_context_change(baseline, observation, minimum_change_score=10)
                result["observed_at"] = (
                    (observation.get("source_captured_at") or {}).get("ocr")
                    or (observation.get("source_captured_at") or {}).get("ui_automation")
                    or datetime.now(timezone.utc).isoformat()
                )
                result["observed_application_name"] = observation.get("application_name")
                return result

            prefix, separator, expected = contract.partition(":")
            if not separator or prefix not in {"text", "control"} or not expected.strip():
                raise UnsupportedCapability("Expected outcome must be text:<phrase>, control:<label>, or change.")
            if prefix == "text":
                context = capture_screen_context()
                observation = context.get("observation", {})
                result = verify_expected_screen_text(observation, expected.strip(), minimum_confidence=70)
                result["observed_at"] = (
                    (observation.get("source_captured_at") or {}).get("ocr")
                    or datetime.now(timezone.utc).isoformat()
                )
                result["observed_application_name"] = observation.get("application_name")
                return result

            from desktop.screen_context import _read_foreground_window_metadata
            from desktop.ui_automation import inspect_foreground_elements
            before = _read_foreground_window_metadata()
            observed = inspect_foreground_elements(before)
            after = _read_foreground_window_metadata()
            if before.get("window_identity") != after.get("window_identity"):
                return {"verified": False, "method": "windows_uia_exact_unique_visible_enabled_control", "detail": "Foreground application changed during post-action verification; result discarded."}
            observation = observed.get("observation", {})
            observation["application_name"] = after.get("application_name")
            result = verify_expected_control(observation, expected.strip())
            result["observed_at"] = datetime.now(timezone.utc).isoformat()
            result["observed_application_name"] = after.get("application_name")
            return result
        except (ScreenContextError, UIAutomationError, ValueError) as exc:
            return {"verified": False, "method": "fresh_screen_outcome_verification", "detail": f"Fresh outcome verification was unavailable: {str(exc)[:300]}", "observed_at": datetime.now(timezone.utc).isoformat()}

    def _verify_declared_outcome_with_retry(self, step: dict[str, Any]) -> dict[str, Any]:
        """Retry observation once, never repeat the native action, when evidence is transient."""
        from desktop.screen_verification import add_verification_guidance
        for attempt in range(1, 3):
            result = self._verify_declared_outcome(step)
            result["verification_attempts"] = attempt
            if result.get("verified") is True or attempt == 2:
                return add_verification_guidance(result)
            # A stop request interrupts the recovery observation before it starts.
            if self.stop_event.wait(0.45):
                result["detail"] = str(result.get("detail") or "")[:700] + " Verification retry was interrupted by the stop request."
                return add_verification_guidance(result)
        return {"verified": False, "method": "fresh_screen_outcome_verification", "detail": "Outcome verification did not complete."}

    def _verify(self, specification: dict[str, Any], before_volume: float | None = None, local_result: dict[str, Any] | None = None) -> dict[str, Any]:
        kind = specification.get("kind")
        deadline = time.monotonic() + self.verification_timeout
        if kind == "process":
            process_name = specification.get("process_name")
            if not process_name:
                return {
                    "verified": False,
                    "method": "process_presence",
                    "detail": "This alias opens a folder or shell URI and has no specific process name to verify.",
                }
            while time.monotonic() < deadline:
                if self._process_exists(process_name):
                    return {
                        "verified": True,
                        "method": "process_presence",
                        "process_name": process_name,
                    }
                self.stop_event.wait(0.2)
            return {
                "verified": False,
                "method": "process_presence",
                "process_name": process_name,
                "detail": "The expected application process was not detected after launch.",
            }

        if kind == "browser_url":
            while time.monotonic() < deadline:
                for process_name in BROWSER_PROCESS_NAMES:
                    if self._process_exists(process_name, specification["url"]):
                        return {
                            "verified": True,
                            "method": "browser_process_command_line",
                            "url_host": urlsplit(specification["url"]).hostname,
                        }
                self.stop_event.wait(0.2)
            return {
                "verified": False,
                "method": "browser_process_command_line",
                "url_host": urlsplit(specification["url"]).hostname,
                "detail": "The URL was handed to the default browser, but its resulting page could not be independently confirmed.",
            }

        if kind in {"keyboard_shortcut", "keyboard_text"}:
            return {
                "verified": True,
                "method": "windows_sendinput_delivery_acknowledgement",
                "detail": "Windows accepted all keyboard input events after local approval. This confirms input delivery only, not the target application's processing or saving.",
            }

        if kind in {"mouse_click", "mouse_scroll"}:
            return {
                "verified": True,
                "method": "windows_mouse_event_delivery_acknowledgement",
                "detail": "Windows accepted the mouse event after local approval. This confirms input delivery only, not the target application's response or resulting state.",
            }

        if kind == "screen_observe":
            return {
                "verified": True,
                "method": "windows_visible_child_control_enumeration",
                "detail": "Accessible UI labels were captured from the approved foreground window. This is not a screenshot or OCR and may omit canvas-rendered or inaccessible content.",
            }

        if kind == "screen_capture_ocr":
            return {
                "verified": True,
                "method": "foreground_window_local_ocr",
                "detail": "OCR text was extracted locally from the approved foreground window. The screenshot was discarded; OCR accuracy and application state are not independently verified.",
            }

        if kind == "screen_inspect_elements":
            return {
                "verified": True,
                "method": "windows_uia_control_enumeration",
                "detail": "Enabled actionable controls were enumerated from the approved foreground window. Controls may be missing when the application does not expose Windows UI Automation metadata.",
            }

        if kind == "screen_inspect_context":
            return {
                "verified": True,
                "method": "separate_local_ocr_and_uia_context_composition",
                "detail": "Available screen observations were collected and composed with source timestamps and coordinate provenance. This verifies observation collection only, not application state or subsequent actions.",
            }
        if kind in {"screen_verify_text", "screen_verify_control", "screen_verify_change"}:
            observed = local_result.get("verification") if isinstance(local_result, dict) else None
            if not isinstance(observed, dict) and isinstance(local_result, dict) and isinstance(local_result.get("method"), str) and isinstance(local_result.get("verified"), bool):
                observed = local_result
            if isinstance(observed, dict):
                return observed
            return {
                "verified": False,
                "method": "windows_uia_exact_unique_visible_enabled_control" if kind == "screen_verify_control" else "foreground_app_and_ocr_exact_token_phrase",
                "detail": "The screen verifier did not return a structured verification result.",
            }

        if kind == "ui_click_element":
            return {
                "verified": True,
                "method": "windows_uia_click_delivery",
                "detail": "The selected control was re-identified in the live UI tree and Windows accepted the click. The application's resulting state is not verified.",
            }

        if kind == "ui_click_named_element":
            return {
                "verified": True,
                "method": "windows_uia_exact_unique_label_click",
                "detail": "Windows delivered a click to the exact, unique, freshly re-identified accessible control. The application's resulting state is not verified.",
            }

        if kind == "files_create_text":
            try:
                import hashlib
                from desktop.file_access import resolve_known_file
                target = resolve_known_file(
                    specification["root"], specification["relative_path"]
                )
                observed = target.read_bytes()
                expected = hashlib.sha256(specification["content"].encode("utf-8")).hexdigest()
                actual = hashlib.sha256(observed).hexdigest()
                return {
                    "verified": actual == expected,
                    "method": "known_folder_new_file_sha256_readback",
                    "size_bytes": len(observed),
                    "detail": "The newly created file was read back and its SHA-256 hash was compared with the approved content." if actual == expected else "The created file did not match the approved content.",
                }
            except Exception as exc:
                return {
                    "verified": False,
                    "method": "known_folder_new_file_sha256_readback",
                    "detail": f"The new file could not be independently verified: {type(exc).__name__}.",
                }

        if kind == "files_preview":
            try:
                from desktop.file_access import preview_known_file
                observed = preview_known_file(
                    specification["root"], specification["relative_path"]
                )
                return {
                    "verified": True,
                    "method": "known_folder_utf8_preview_readback",
                    "preview_chars": observed["preview_chars"],
                    "detail": "The approved UTF-8 text preview was read successfully within the size and character limits.",
                }
            except Exception as exc:
                return {
                    "verified": False,
                    "method": "known_folder_utf8_preview_readback",
                    "detail": f"The file preview could not be independently repeated: {type(exc).__name__}.",
                }

        if kind == "files_list":
            try:
                from desktop.file_access import FileAccessError, list_known_folder
                observed = list_known_folder(
                    specification["root"], specification["relative_path"]
                )
                return {
                    "verified": True,
                    "method": "known_folder_directory_enumeration",
                    "root": observed["root"],
                    "relative_path": observed["relative_path"],
                    "entry_count": observed["entry_count"],
                    "detail": "Directory names and metadata were enumerated after origin-device and local Windows approval; file contents were not read.",
                }
            except Exception as exc:
                return {
                    "verified": False,
                    "method": "known_folder_directory_enumeration",
                    "detail": f"Directory listing could not be independently repeated: {type(exc).__name__}.",
                }

        if kind == "volume_set":
            observed = self._read_windows_volume_percent()
            expected = float(specification["percent"])
            verified = observed is not None and abs(observed - expected) <= 2.0
            return {
                "verified": verified,
                "method": "waveOutGetVolume_readback",
                "expected_percent": expected,
                "observed_percent": observed,
            }

        if kind == "volume_action":
            action = specification["action"]
            if action in {"mute", "unmute"}:
                return {
                    "verified": False,
                    "method": "not_available",
                    "detail": "The current command router toggles mute but does not expose a reliable mute-state readback.",
                }
            after = self._read_windows_volume_percent()
            if before_volume is None or after is None:
                verified = False
            elif action == "up":
                verified = after > before_volume
            else:
                verified = after < before_volume
            return {
                "verified": verified,
                "method": "waveOutGetVolume_delta",
                "before_percent": before_volume,
                "after_percent": after,
                "action": action,
            }

        return {
            "verified": False,
            "method": "not_available",
            "detail": "No independent verification is implemented for this action.",
        }

    def execute_step(self, step: dict[str, Any]) -> dict[str, Any]:
        capability = str(step.get("capability") or "")
        command = None
        specification: dict[str, Any] = {}
        before_volume = None
        try:
            command, specification = self._build_command(step)
            if specification.get("kind") == "volume_action":
                before_volume = self._read_windows_volume_percent()
            self._capture_declared_outcome_baseline(step)

            # Re-check at the final dispatch boundary as stop requests can
            # arrive after poll_once has claimed the task.
            if self.stop_event.is_set():
                message = "Executor stop was requested before the desktop action could be dispatched."
                return {
                    "success": False,
                    "verified": False,
                    "receipt": {
                        "capability": capability,
                        "command": command,
                        "verification": {"verified": False, "detail": message},
                    },
                    "error": message,
                    "retryable": False,
                }

            if specification.get("kind") == "keyboard_shortcut":
                local_result = self._dispatch_approved_keyboard("shortcut", specification["shortcut"])
            elif specification.get("kind") == "keyboard_text":
                local_result = self._dispatch_approved_keyboard("text", specification["text"])
            elif specification.get("kind") == "screen_observe":
                local_result = self._dispatch_approved_screen_observation()
            elif specification.get("kind") == "screen_capture_ocr":
                from desktop.screen_context import ScreenContextError, _read_foreground_window_metadata
                from desktop.screen_vision import ScreenVisionError, capture_foreground_ocr
                try:
                    # Supply trustworthy foreground identity to the privacy guard.
                    # The OCR adapter independently rechecks the foreground title
                    # and HWND after consent to prevent stale metadata from bypassing it.
                    foreground_metadata = _read_foreground_window_metadata()
                    local_result = capture_foreground_ocr(foreground_metadata)
                except (ScreenVisionError, ScreenContextError) as exc:
                    raise UnsupportedCapability(str(exc)) from exc
            elif specification.get("kind") == "screen_inspect_elements":
                from desktop.ui_automation import UIAutomationError, inspect_foreground_elements
                try:
                    local_result = inspect_foreground_elements()
                except UIAutomationError as exc:
                    raise UnsupportedCapability(str(exc)) from exc
            elif specification.get("kind") == "screen_inspect_context":
                from desktop.screen_context import ScreenContextError, capture_screen_context
                from desktop.screen_verification import build_screen_change_baseline
                try:
                    local_result = capture_screen_context()
                    task_id = self._active_task_id
                    observation = local_result.get("observation", {}) if isinstance(local_result, dict) else {}
                    if task_id and isinstance(local_result, dict):
                        lifecycle = self._screen_observation_sessions.begin(task_id, local_result)
                        observation["lifecycle"] = lifecycle
                    else:
                        observation["lifecycle"] = {
                            "state": "not_task_bound",
                            "storage": "ephemeral_process_memory",
                            "screenshot_retained": False,
                        }
                    baseline = build_screen_change_baseline(observation)
                    if task_id and baseline is not None:
                        self._screen_change_baselines[task_id] = {
                            "baseline": baseline,
                            "captured_monotonic": time.monotonic(),
                        }
                    elif task_id:
                        self._screen_change_baselines.pop(task_id, None)
                except ScreenContextError as exc:
                    raise UnsupportedCapability(str(exc)) from exc
            elif specification.get("kind") == "screen_verify_change":
                from desktop.screen_context import ScreenContextError, capture_screen_context
                from desktop.screen_verification import verify_screen_context_change
                try:
                    task_id = self._active_task_id
                    stored = self._screen_change_baselines.get(task_id or "")
                    baseline = None
                    if stored and time.monotonic() - float(stored.get("captured_monotonic", 0)) <= 3600:
                        baseline = stored.get("baseline")
                    elif task_id:
                        self._screen_change_baselines.pop(task_id, None)
                    context = capture_screen_context()
                    local_result = verify_screen_context_change(
                        baseline,
                        context.get("observation", {}),
                        minimum_change_score=specification["minimum_change_score"],
                        expected_application_name=specification["expected_application_name"],
                    )
                    local_result["success"] = bool(local_result.get("verified"))
                    local_result["observation_timestamp"] = context.get("observation", {}).get("source_captured_at", {}).get("ocr")
                except (ScreenContextError, ValueError) as exc:
                    raise UnsupportedCapability(str(exc)) from exc
            elif specification.get("kind") == "screen_verify_text":
                from desktop.screen_context import ScreenContextError, capture_screen_context
                from desktop.screen_verification import verify_expected_screen_text
                try:
                    context = capture_screen_context()
                    local_result = verify_expected_screen_text(
                        context.get("observation", {}),
                        specification["expected_text"],
                        minimum_confidence=specification["minimum_confidence"],
                        expected_application_name=specification["expected_application_name"],
                    )
                    local_result["success"] = bool(local_result.get("verified"))
                    local_result["observation_timestamp"] = context.get("observation", {}).get("source_captured_at", {}).get("ocr")
                except (ScreenContextError, ValueError) as exc:
                    raise UnsupportedCapability(str(exc)) from exc
            elif specification.get("kind") == "screen_verify_control":
                from desktop.screen_context import ScreenContextError, _read_foreground_window_metadata
                from desktop.ui_automation import UIAutomationError, inspect_foreground_elements
                from desktop.screen_verification import verify_expected_control
                try:
                    before = _read_foreground_window_metadata()
                    expected_app = specification["expected_application_name"]
                    if expected_app and before["application_name"].casefold() != expected_app.casefold():
                        local_result = {
                            "verified": False,
                            "method": "windows_uia_exact_unique_visible_enabled_control",
                            "detail": "The foreground executable did not match the expected application; UI controls were not inspected.",
                            "expected_application_name": expected_app,
                        }
                    else:
                        observed = inspect_foreground_elements(before)
                        after = _read_foreground_window_metadata()
                        if before["window_identity"] != after["window_identity"]:
                            raise ScreenContextError("Foreground application changed during UI control verification; results discarded.")
                        observation = observed.get("observation", {})
                        observation["application_name"] = after.get("application_name")
                        local_result = verify_expected_control(
                            observation,
                            specification["expected_name"],
                            control_type=specification["control_type"],
                            expected_application_name=expected_app,
                        )
                    local_result["success"] = bool(local_result.get("verified"))
                    local_result["observation_timestamp"] = datetime.now(timezone.utc).isoformat()
                except (ScreenContextError, UIAutomationError, ValueError) as exc:
                    raise UnsupportedCapability(str(exc)) from exc
            elif specification.get("kind") == "ui_click_element":
                from desktop.ui_automation import UIAutomationError, click_foreground_element
                try:
                    local_result = click_foreground_element(specification["element_id"])
                except UIAutomationError as exc:
                    raise UnsupportedCapability(str(exc)) from exc
            elif specification.get("kind") == "ui_click_named_element":
                from desktop.ui_automation import UIAutomationError, click_foreground_element_by_name
                try:
                    local_result = click_foreground_element_by_name(
                        specification["name"], specification["control_type"]
                    )
                except UIAutomationError as exc:
                    raise UnsupportedCapability(str(exc)) from exc
            elif specification.get("kind") == "files_create_text":
                local_result = self._dispatch_approved_file_create(
                    specification["root"], specification["relative_path"], specification["content"]
                )
            elif specification.get("kind") == "files_preview":
                local_result = self._dispatch_approved_file_preview(
                    specification["root"], specification["relative_path"]
                )
            elif specification.get("kind") == "files_list":
                local_result = self._dispatch_approved_file_list(
                    specification["root"], specification["relative_path"]
                )
            elif specification.get("kind") == "mouse_click":
                local_result = self._dispatch_approved_mouse(
                    "click", specification["x"], specification["y"], specification["button"],
                    specification["observation_session_id"], specification["window_identity"],
                )
            elif specification.get("kind") == "mouse_scroll":
                local_result = self._dispatch_approved_mouse(
                    "scroll", specification["x"], specification["y"], specification["delta"],
                    specification["observation_session_id"], specification["window_identity"],
                )
            else:
                local_result = route_local_command(command)
            if not isinstance(local_result, dict):
                raise UnsupportedCapability("The local command router rejected this operation.")
            success = bool(local_result.get("success")) and not bool(
                local_result.get("requires_confirmation")
            )
            if not success:
                error = str(local_result.get("understanding") or local_result.get("detail") or "The local command did not succeed.")
                return {
                    "success": False,
                    "verified": False,
                    "receipt": {
                        "capability": capability,
                        "command": command,
                        "local_result": local_result,
                        "verification": (local_result.get("verification") if isinstance(local_result.get("verification"), dict) else local_result if isinstance(local_result.get("method"), str) and isinstance(local_result.get("verified"), bool) else {"verified": False, "detail": error}),
                    },
                    "error": error,
                    "retryable": capability in RETRYABLE_CAPABILITIES,
                }

            if specification.get("kind") == "volume_action":
                self.stop_event.wait(0.3)
            verification = (
                self._verify_declared_outcome_with_retry(step)
                if step.get("verification_required")
                else self._verify(specification, before_volume, local_result)
            )
            verified = bool(verification.get("verified"))
            error = None if verified else str(
                verification.get("detail") or "The action ran, but its resulting state was not independently verified."
            )
            return {
                "success": True,
                "verified": verified,
                "receipt": {
                    "capability": capability,
                    "command": command,
                    "local_result": local_result,
                    "verification": verification,
                },
                "error": error,
                "retryable": bool(not verified and capability in RETRYABLE_CAPABILITIES),
            }
        except (UnsupportedCapability, ValueError, TypeError) as exc:
            message = str(exc)
            return {
                "success": False,
                "verified": False,
                "receipt": {
                    "capability": capability,
                    "command": command,
                    "verification": {"verified": False, "detail": message},
                },
                "error": message,
                "retryable": False,
            }
        except Exception as exc:
            LOGGER.exception("Desktop execution failed for capability %s", capability)
            message = f"Desktop execution failed: {type(exc).__name__}."
            return {
                "success": False,
                "verified": False,
                "receipt": {
                    "capability": capability,
                    "command": command,
                    "verification": {"verified": False, "detail": message},
                },
                "error": message,
                "retryable": False,
            }

    def submit_result(
        self, task_id: str, step_id: str, outcome: dict[str, Any],
        step: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        token, device_id = self._require_device_credentials()
        success = bool(outcome.get("success"))
        verified = bool(outcome.get("verified"))
        evidence = outcome.get("receipt") if isinstance(outcome.get("receipt"), dict) else {}
        receipt: dict[str, Any] = {}
        if success:
            if not step or not self.signing_private_key_pem:
                raise ExecutorError("A device signing key and claimed step context are required for verified completion.")
            issued_at = int(time.time())
            context = step.get("receipt_context") or {}
            receipt_payload = {
                "version": 1, "receipt_id": str(uuid.uuid4()),
                "account_id": str(context.get("account_id") or ""),
                "device_id": device_id, "task_id": task_id, "step_id": step_id,
                "capability": str(step.get("capability") or ""),
                "args_sha256": arguments_sha256(step.get("arguments") or {}),
                "success": True, "verified": verified,
                "issued_at": issued_at, "expires_at": issued_at + 120,
                "evidence": evidence,
            }
            receipt = sign_receipt(receipt_payload, self.signing_private_key_pem)
        payload = {
            "success": success,
            "verified": verified,
            "receipt": receipt if success else evidence,
            "error": outcome.get("error"),
            "retryable": bool(outcome.get("retryable")),
        }
        return self._request(
            "POST",
            f"/agent/tasks/{task_id}/steps/{step_id}/result",
            token=token,
            payload=payload,
        )

    def submit_step_verification(
        self, task_id: str, step_id: str, verification: dict[str, Any],
        expected_outcome: str,
    ) -> dict[str, Any]:
        """Complete the server's independent-verification state only with fresh local evidence."""
        token, _ = self._require_device_credentials()
        prefix = expected_outcome.partition(":")[0].strip().casefold()
        method = {
            "text": "screen.verify_text",
            "control": "screen.verify_control",
            "change": "screen.verify_change",
        }.get(prefix if prefix != "change" else "change")
        observed_at = verification.get("observed_at")
        detail = verification.get("detail")
        if (method is None or verification.get("verified") is not True
                or not isinstance(observed_at, str) or len(observed_at) < 20
                or not isinstance(detail, str) or not detail.strip()):
            raise ExecutorError("Fresh successful screen evidence is required to complete outcome verification.")
        evidence = detail.strip()
        metric = verification.get("minimum_observed_confidence")
        if isinstance(metric, (int, float)) and not isinstance(metric, bool):
            evidence += f" Minimum OCR confidence: {metric}."
        score = verification.get("change_score")
        if isinstance(score, (int, float)) and not isinstance(score, bool):
            evidence += f" Screen change score: {score}."
        payload = {
            "method": method,
            "evidence": evidence[:1000],
            "observed_at": observed_at,
        }
        return self._request(
            "POST",
            f"/agent/tasks/{task_id}/steps/{step_id}/verify",
            token=token,
            payload=payload,
        )

    def poll_once(self) -> int:
        tasks = self.list_available_tasks()
        processed = 0
        for advertised in tasks:
            if self.stop_event.is_set():
                break
            task_id = advertised.get("task_id")
            if not isinstance(task_id, str) or not task_id:
                LOGGER.warning("Ignoring an available-task item without a task ID.")
                continue
            step = self.claim_step(task_id)
            if not step:
                continue
            step_id = step.get("step_id")
            if not isinstance(step_id, str) or not step_id:
                LOGGER.error("Claim response for task %s did not contain a step ID.", task_id)
                continue

            # The available-task list is only a snapshot. Another worker or an
            # approval/cancellation transition may change the eligible step
            # before this device claims it. Never execute a different step from
            # the one this poll cycle advertised.
            advertised_step_id = advertised.get("step_id")
            if advertised_step_id and advertised_step_id != step_id:
                LOGGER.warning(
                    "Skipping stale task advertisement: task=%s advertised_step=%s claimed_step=%s",
                    task_id,
                    advertised_step_id,
                    step_id,
                )
                continue

            # A stop request may arrive while the network claim is in flight.
            # Do not begin a new OS action after shutdown has been requested;
            # the server-side claim lease will make the unstarted step eligible
            # again after its bounded lease expires.
            if self.stop_event.is_set():
                LOGGER.info("Stop requested after claiming task %s; leaving the unstarted claim to expire.", task_id)
                break

            self._active_task_id = task_id
            try:
                outcome, lease_lost = self._execute_with_lease_heartbeat(task_id, step)
            finally:
                self._active_task_id = None
            if lease_lost:
                # The external action may already have happened. Do not submit
                # a success receipt from a worker whose lease was rejected and
                # do not attempt the action again; owner review is required.
                LOGGER.error(
                    "Task action outcome is unknown after lease loss: task=%s step=%s; no automatic replay or success receipt.",
                    task_id, step_id,
                )
                processed += 1
                continue
            response = self.submit_result(task_id, step_id, outcome, step=step)
            if step.get("verification_required") and outcome.get("success") and outcome.get("verified"):
                receipt_evidence = outcome.get("receipt") if isinstance(outcome.get("receipt"), dict) else {}
                verification = receipt_evidence.get("verification") if isinstance(receipt_evidence, dict) else None
                if isinstance(verification, dict):
                    response = self.submit_step_verification(
                        task_id, step_id, verification, str(step.get("expected_outcome") or "")
                    )
            task_result = response.get("task") if isinstance(response, dict) else None
            if isinstance(task_result, dict) and task_result.get("state") in {"completed", "failed", "cancelled"}:
                self._screen_change_baselines.pop(task_id, None)
                self._screen_observation_sessions.clear_task(task_id)
            processed += 1
            LOGGER.info(
                "Task step processed: task=%s step=%s capability=%s success=%s verified=%s",
                task_id,
                step_id,
                step.get("capability"),
                outcome.get("success"),
                outcome.get("verified"),
            )
        return processed

    def run_forever(self) -> None:
        token, _ = self._require_device_credentials()
        del token
        last_heartbeat = 0.0
        LOGGER.info("CHERRY AI desktop executor started.")
        capabilities_synced = False
        while not self.stop_event.is_set():
            now = time.monotonic()
            try:
                if not capabilities_synced:
                    self.sync_capabilities_once()
                    capabilities_synced = True
                if now - last_heartbeat >= self.heartbeat_interval:
                    self.heartbeat_once()
                    last_heartbeat = now
                self.poll_once()
            except AuthenticationError:
                LOGGER.exception(
                    "Device authentication failed. Stopping; re-pair only after an administrator reviews device revocation."
                )
                self.stop_event.set()
                raise
            except (requests.RequestException, ApiError) as exc:
                LOGGER.warning("Backend request failed; will retry: %s", type(exc).__name__)
            self.stop_event.wait(self.poll_interval)
        LOGGER.info("CHERRY AI desktop executor stopped.")


def _configure_logging() -> None:
    logging.basicConfig(
        level=os.getenv("CHERRY_EXECUTOR_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def main(argv: list[str] | None = None) -> int:
    _configure_logging()
    parser = argparse.ArgumentParser(description="CHERRY AI Windows desktop executor")
    parser.add_argument("--pair", action="store_true", help="Pair this computer if it has no stored device credentials.")
    parser.add_argument("--once", action="store_true", help="Heartbeat and poll one time, then exit.")
    parser.add_argument("--base-url", default=None, help="Override CHERRY_BACKEND_URL.")
    args = parser.parse_args(argv)

    try:
        executor = DesktopExecutor(base_url=args.base_url)
        if not executor.device_token or not executor.device_id or not executor.signing_private_key_pem:
            if not args.pair:
                parser.error("This device needs secure pairing or signing-key enrollment. Run py -3.12 -m desktop.executor --pair.")
            admin_token = os.getenv("VOSI_AGENT_TOKEN") or getpass.getpass(
                "Admin token (used only to request a one-time pairing code): "
            )
            executor.pair_device(admin_token)
            # Do not leave an administrator token in this executor process environment.
            os.environ.pop("VOSI_AGENT_TOKEN", None)
            del admin_token
        if args.once:
            executor.sync_capabilities_once()
            executor.heartbeat_once()
            count = executor.poll_once()
            LOGGER.info("Single poll finished; processed %d task step(s).", count)
        else:
            executor.run_forever()
        return 0
    except KeyboardInterrupt:
        LOGGER.info("Shutdown requested.")
        return 0
    except (ExecutorError, requests.RequestException) as exc:
        LOGGER.error("%s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
