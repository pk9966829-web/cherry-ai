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
import ipaddress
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
from desktop.local_allowlist import ALLOWED_SHORTCUTS as _LA_SHORTCUTS, SAFE_APP_ALIASES as _LA_APPS  # noqa: E402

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
    "device.app.wait_foreground",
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

ALLOWED_SHORTCUTS = dict(_LA_SHORTCUTS)  # Phase D: shared allow-list from desktop.local_allowlist

SAFE_APP_ALIASES = frozenset(_LA_APPS)  # Phase D: shared allow-list from desktop.local_allowlist
BROWSER_PROCESS_NAMES = {
    "chrome.exe",
    "msedge.exe",
    "firefox.exe",
    "brave.exe",
    "opera.exe",
}
RETRYABLE_CAPABILITIES = {"device.volume.set"}


def validate_result_acknowledgement(response: Any, task_id: str, step_id: str) -> dict[str, Any]:
    """Accept a result only when the backend explicitly acknowledges this task and step."""
    if not isinstance(response, dict) or response.get("success") is not True:
        raise ApiError("Backend did not explicitly acknowledge the execution result.")
    task = response.get("task")
    if not isinstance(task, dict) or task.get("task_id") != task_id:
        raise ApiError("Backend result acknowledgement is missing the matching task.")
    steps = task.get("steps")
    if not isinstance(steps, list):
        raise ApiError("Backend result acknowledgement is missing the task step list.")
    matched = [item for item in steps if isinstance(item, dict) and item.get("step_id") == step_id]
    if len(matched) != 1:
        raise ApiError("Backend result acknowledgement does not identify exactly one submitted step.")
    state = matched[0].get("state")
    if not isinstance(state, str) or state not in {"pending", "awaiting_approval", "awaiting_verification", "ready", "running", "completed", "failed", "skipped"}:
        raise ApiError("Backend result acknowledgement contains an unknown step state.")
    if "duplicate" in response and type(response["duplicate"]) is not bool:
        raise ApiError("Backend result acknowledgement has an invalid duplicate marker.")
    return response

class ExecutorError(RuntimeError):
    """Base error for executor configuration, API, and execution failures."""


class AuthenticationError(ExecutorError):
    """Raised when the backend rejects a stored device credential."""


class ApiError(ExecutorError):
    """Raised when the backend returns an unsuccessful HTTP response."""


class UnsupportedCapability(ExecutorError):
    """Raised when a task requests an operation not implemented by this adapter."""


def _load_p256_private_key(private_key_pem: str):
    """Load only an unencrypted P-256 key suitable for device receipt signing."""
    if not isinstance(private_key_pem, str) or not 100 <= len(private_key_pem) <= 4096:
        raise ExecutorError("The stored device signing key is invalid or malformed.")
    try:
        key = serialization.load_pem_private_key(private_key_pem.encode("ascii"), password=None)
    except (ValueError, TypeError, UnicodeError) as exc:
        raise ExecutorError("The stored device signing key is invalid.") from exc
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ExecutorError("Only a P-256 device signing key is accepted.")
    return key
