"""Authenticated HTTP surface for VOSI agent planning and paired-device management."""
import hashlib
import hmac
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from agent_runtime import AgentRuntime, AgentRuntimeError
from device_registry import DeviceRegistry
from receipt_security import ReceiptVerificationError, arguments_sha256, verify_receipt
from execution_limits import claim_slot
from task_presentation import task_presentation

router = APIRouter(prefix="/agent", tags=["VOSI Agent"])

_BLOCKED_UI_CLICK_LABEL = re.compile(
    r"\b(delete|remove|purchase|buy|pay|payment|checkout|place\s+order|submit|send|transfer|publish|post|confirm|"
    r"share|invite|grant|revoke|sign\s*out|log\s*out|shutdown|restart|format|"
    r"reset|install|uninstall|close\s+account|cancel\s+subscription)\b",
    re.IGNORECASE,
)

_database_path = Path(os.getenv("VOSI_AGENT_DB_PATH", str(Path(__file__).with_name("vosi_agent.db"))))
runtime = AgentRuntime(_database_path)
devices = DeviceRegistry(_database_path)


def _bearer(authorization: str | None) -> str | None:
    scheme, separator, supplied = (authorization or "").partition(" ")
    return supplied.strip() if separator and scheme.lower() == "bearer" else None


def _authorize(authorization: str | None) -> None:
    expected = os.getenv("VOSI_AGENT_TOKEN", "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="VOSI agent API is disabled until VOSI_AGENT_TOKEN is configured.")
    supplied = _bearer(authorization)
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Invalid VOSI agent token.")


def _authorize_device(authorization: str | None) -> dict[str, Any]:
    try:
        return devices.authenticate(_bearer(authorization))
    except AgentRuntimeError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


def _runtime_call(callback, *args, **kwargs):
    try:
        return callback(*args, **kwargs)
    except AgentRuntimeError as exc:
        message = str(exc)
        status = 404 if message in {"Task not found.", "Step not found.", "Device not found."} else 422
        raise HTTPException(status_code=status, detail=message) from exc


class AgentTaskCreateRequest(BaseModel):
    goal: str = Field(min_length=1, max_length=2000)
    steps: list[dict[str, Any]] = Field(min_length=1, max_length=30)
    origin_device_id: str | None = Field(default=None, max_length=100)
    idempotency_key: str | None = Field(default=None, max_length=128)
    expires_at: str | None = None
    scheduled_at: str | None = Field(default=None, max_length=64)


class DevicePairingRequest(BaseModel):
    platform: str
    label: str = Field(min_length=1, max_length=80)


class DevicePairCompleteRequest(BaseModel):
    pairing_code: str = Field(min_length=20, max_length=128)
    capabilities: list[str] = Field(default_factory=list, max_length=50)
    public_key_pem: str | None = Field(default=None, min_length=100, max_length=4096)


class DeviceCapabilitiesUpdateRequest(BaseModel):
    capabilities: list[str] = Field(default_factory=list, max_length=50)


class DeviceStepResultRequest(BaseModel):
    success: bool
    verified: bool
    receipt: dict[str, Any] = Field(default_factory=dict)
    error: str | None = Field(default=None, max_length=2000)
    # Executors may request one bounded retry only for server-allowlisted,
    # idempotent low-risk capabilities. False remains the safe default.
    retryable: bool = False


class DeviceTaskRequest(BaseModel):
    goal: str = Field(min_length=1, max_length=2000)
    steps: list[dict[str, Any]] = Field(min_length=1, max_length=10)
    idempotency_key: str | None = Field(default=None, max_length=128)
    scheduled_at: str | None = Field(default=None, max_length=64)


class StepOutcomeVerificationRequest(BaseModel):
    method: str = Field(min_length=1, max_length=64)
    evidence: str = Field(min_length=1, max_length=1000)
    observed_at: str = Field(min_length=20, max_length=64)


class StepApprovalRequest(BaseModel):
    confirmation_digest: str = Field(min_length=64, max_length=64)


class TaskScheduleRequest(BaseModel):
    scheduled_at: str = Field(min_length=20, max_length=64)


@router.get("/capabilities")
def get_agent_capabilities(authorization: str | None = Header(default=None)):
    _authorize(authorization)
    return {"success": True, "capabilities": runtime.list_capabilities()}


@router.post("/tasks")
def create_agent_task(
    request: AgentTaskCreateRequest,
    authorization: str | None = Header(default=None),
):
    _authorize(authorization)
    if any(
        isinstance(step, dict) and step.get("target_platform") == "browser"
        for step in request.steps
    ):
        raise HTTPException(
            status_code=403,
            detail="Browser tasks must be created by an account-linked paired origin device.",
        )
    task = _runtime_call(
        runtime.create_task,
        goal=request.goal,
        steps=request.steps,
        origin_device_id=request.origin_device_id,
        idempotency_key=request.idempotency_key,
        expires_at=request.expires_at,
        scheduled_at=request.scheduled_at,
    )
    return {"success": True, "task": task}
@router.post("/tasks/plan")
def plan_nl_task(request_body: dict, authorization: str | None = Header(default=None)):
    """Create a task from a natural‑language request.
    Expected JSON payload: {"request": "Open Chrome and then Notepad"}
    """
    device = _authorize_device(authorization)
    if "agent.task.request" not in device.get("capabilities", []):
        raise HTTPException(status_code=403, detail="This paired device is not allowed to create executable tasks.")
    request = request_body.get("request")
    if not isinstance(request, str) or not request.strip():
        raise HTTPException(status_code=422, detail="Missing or empty 'request' field.")
    paired_devices = devices.list_devices(user_id=device.get("user_id")) if device.get("user_id") else []
    if os.getenv("VOSI_MULTI_TENANT", "").strip().lower() not in {"1", "true", "yes"}:
        paired_devices = [item for item in paired_devices if item.get("platform") != "browser"]
    from planner import plan_from_nl
    result = plan_from_nl(
        request, runtime, paired_devices,
        origin_device_id=device.get("device_id"),
        user_id=device.get("user_id"),
    )
    if result.error:
        raise HTTPException(status_code=422, detail=result.error)
    # ``result.task`` is the durable task dict expected by the client API
    return {"success": True, "task": result.task}


@router.get("/tasks")
def list_agent_tasks(
    limit: int = 20,
    authorization: str | None = Header(default=None),
):
    _authorize(authorization)
    return {"success": True, "tasks": runtime.list_tasks(limit)}


# Keep this fixed route before /tasks/{task_id}; device clients see only work
# that matches their server-registered platform and granted capabilities.
@router.get("/tasks/available")
def list_available_device_tasks(authorization: str | None = Header(default=None)):
    device = _authorize_device(authorization)
    available = []
    for task in runtime.list_tasks(100, user_id=device.get("user_id") or ""):
        if task["state"] in {"completed", "failed", "cancelled"}:
            continue
        if task.get("scheduled_at") and task["scheduled_at"] > datetime.now(timezone.utc).isoformat():
            continue
        # A device may hold only one live claim per task; separate paired devices
        # can still execute independent branches concurrently.
        if any(
            step["state"] == "running"
            and step.get("claimed_by") == device.get("device_id")
            and not runtime.is_claim_stale(step)
            for step in task["steps"]
        ):
            continue
        # Offer only steps whose declared predecessors have successful execution receipts.
        # Independent steps may be scheduled on different paired devices without waiting
        # for unrelated work, while dependent steps remain blocked until their receipts land.
        matching = next((
            step for step in task["steps"]
            if (
                step["state"] in {"pending", "ready", "awaiting_approval", "running"}
                and step["target_platform"] == device["platform"]
                and step["capability"] in device["capabilities"]
                and (
                    step["state"] in {"pending", "ready"}
                    or (
                        runtime.is_claim_stale(step)
                        and step["capability"] in {"device.volume.set", "browser.search_products"}
                        and step.get("attempt_count", 0) < step.get("max_attempts", 1)
                    )
                )
                and (not step["approval_required"] or step["state"] == "ready")
                and all(
                    next((
                        predecessor for predecessor in task["steps"]
                        if predecessor["step_id"] == dependency
                        and predecessor["state"] == "completed"
                        and isinstance(predecessor.get("receipt"), dict)
                        and predecessor["receipt"].get("execution_success") is True
                    ), None) is not None
                    for dependency in step.get("depends_on", [])
                )
            )
        ), None)
        if matching:
            available.append({
                "task_id": task["task_id"],
                "goal": task["goal"],
                "step_id": matching["step_id"],
                "title": matching["title"],
                "capability": matching["capability"],
            })
    return {"success": True, "tasks": available}


@router.post("/tasks/request")
def request_agent_task(
    request: DeviceTaskRequest,
    authorization: str | None = Header(default=None),
):
    device = _authorize_device(authorization)
    if "agent.task.request" not in device["capabilities"]:
        raise HTTPException(status_code=403, detail="This paired device is not allowed to request VOSI tasks.")
    # Device-originated requests are restricted to explicitly supported capabilities.
    # The only external commerce action admitted here is the high-risk order submit step,
    # which remains blocked until the origin device approves its exact checkout digest.
    for step in request.steps:
        capability = step.get("capability") if isinstance(step, dict) else None
        target_platform = step.get("target_platform") if isinstance(step, dict) else None
        if not isinstance(capability, str) or not isinstance(target_platform, str):
            raise HTTPException(status_code=403, detail="Each task step must specify a supported capability and target platform.")
        if target_platform == "browser" and not device.get("user_id"):
            raise HTTPException(status_code=403, detail="Browser research tasks require an account-linked paired origin device.")
        metadata = runtime.list_capabilities()
        details = next((item for item in metadata if item["name"] == capability), None)
        supported_targets = {
            "browser": {"browser.search_products"},
            "desktop": {
                "device.alarm.create", "device.volume.action", "device.timer.create", "device.app.launch", "device.app.wait_foreground", "device.explorer.open_known_folder", "device.browser.open_url",
                "device.bluetooth.settings.open", "device.wifi.settings.open",
                "device.pc.shutdown", "device.pc.restart", "device.keyboard.type_text", "device.keyboard.shortcut", "device.mouse.click", "device.mouse.scroll", "device.files.list", "device.files.preview", "device.files.create_text", "screen.observe", "screen.capture_ocr", "screen.inspect_elements", "screen.inspect_context", "screen.verify_text", "screen.verify_control", "screen.verify_change", "device.ui.click_element", "device.ui.click_named_element",
            },
            "android": {"device.alarm.create", "device.volume.set"},
        }
        if capability not in supported_targets.get(target_platform, set()):
            raise HTTPException(status_code=403, detail="This phone command is not supported by an installed executor on that target device.")
        if capability == "browser.search_products" and os.getenv("VOSI_MULTI_TENANT", "").strip().lower() not in {"1", "true", "yes"}:
            raise HTTPException(status_code=503, detail="Browser research tasks require multi-tenant account-scoped cloud-worker authentication.")
        arguments = step.get("arguments") if isinstance(step, dict) else None
        if target_platform == "desktop" and capability == "device.explorer.open_known_folder":
            if not isinstance(arguments, dict) or arguments.get("folder") not in {"desktop", "documents", "downloads", "pictures", "music", "videos"}:
                raise HTTPException(status_code=422, detail="Explorer folder must be one of the fixed Windows user folders.")
        if target_platform == "desktop" and capability == "device.app.wait_foreground":
            allowed_apps = {"calculator", "notepad", "file-explorer"}
            if not isinstance(arguments, dict) or arguments.get("app") not in allowed_apps or type(arguments.get("timeout_seconds")) is not int or not (1 <= arguments["timeout_seconds"] <= 15):
                raise HTTPException(status_code=422, detail="Foreground wait requires an allow-listed app and a timeout of 1–15 seconds.")
        if target_platform == "desktop" and capability == "device.keyboard.shortcut":
            shortcut_value = arguments.get("shortcut") if isinstance(arguments, dict) else None
            allowed_shortcuts = {"CTRL+A", "CTRL+C", "CTRL+V", "CTRL+X", "CTRL+Z", "CTRL+Y", "CTRL+S", "CTRL+F", "CTRL+L", "CTRL+W", "CTRL+SHIFT+T", "ESC", "TAB", "BACKSPACE"}
            if shortcut_value not in allowed_shortcuts:
                raise HTTPException(status_code=422, detail="Shortcut is not in the fixed desktop allow-list.")
        if target_platform == "desktop" and capability == "device.keyboard.type_text":
            text_value = arguments.get("text") if isinstance(arguments, dict) else None
            if not isinstance(text_value, str) or not 1 <= len(text_value) <= 500 or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in text_value):
                raise HTTPException(status_code=422, detail="Text input must be 1–500 plain-text characters with no control characters.")
        if capability in {"device.pc.shutdown", "device.pc.restart"}:
            if not details or details["risk"] != "high" or not details["requires_approval"]:
                raise HTTPException(status_code=403, detail="This Windows action must remain approval-gated.")
        elif capability == "screen.observe":
            if target_platform != "desktop" or not details or details["risk"] != "medium" or not details["requires_approval"]:
                raise HTTPException(status_code=403, detail="Screen observation must remain medium-risk, desktop-only, and approval-gated.")
            if arguments not in (None, {}):
                raise HTTPException(status_code=422, detail="Screen observation does not accept arguments.")
        elif capability == "screen.capture_ocr":
            if target_platform != "desktop" or not details or details["risk"] != "medium" or not details["requires_approval"]:
                raise HTTPException(status_code=403, detail="Visual screen capture must remain medium-risk, desktop-only, and approval-gated.")
            if arguments not in (None, {}):
                raise HTTPException(status_code=422, detail="Visual screen capture does not accept arguments.")
        elif capability == "screen.inspect_elements":
            if target_platform != "desktop" or not details or details["risk"] != "medium" or not details["requires_approval"]:
                raise HTTPException(status_code=403, detail="UI inspection must remain medium-risk, desktop-only, and approval-gated.")
            if arguments not in (None, {}):
                raise HTTPException(status_code=422, detail="UI inspection does not accept arguments.")
        elif capability == "device.ui.click_element":
            if target_platform != "desktop" or not details or details["risk"] != "high" or not details["requires_approval"]:
                raise HTTPException(status_code=403, detail="Generic UI clicks must remain high-risk, desktop-only, and approval-gated.")
            element_id = arguments.get("element_id") if isinstance(arguments, dict) else None
            if not isinstance(arguments, dict) or set(arguments) != {"element_id"} or not isinstance(element_id, str) or len(element_id) != 20 or any(char not in "0123456789abcdef" for char in element_id):
                raise HTTPException(status_code=422, detail="UI click requires a fresh 20-character element ID from screen inspection.")
        elif capability == "screen.inspect_context":
            if target_platform != "desktop" or not details or details["risk"] != "medium" or not details["requires_approval"]:
                raise HTTPException(status_code=403, detail="Unified screen inspection must remain medium-risk, desktop-only, and approval-gated.")
            if arguments not in (None, {}):
                raise HTTPException(status_code=422, detail="Unified screen inspection does not accept arguments.")
        elif capability == "screen.verify_text":
            expected = arguments.get("expected_text") if isinstance(arguments, dict) else None
            confidence = arguments.get("minimum_confidence", 70) if isinstance(arguments, dict) else 70
            app_name = arguments.get("expected_application_name") if isinstance(arguments, dict) else None
            if target_platform != "desktop" or not details or details["risk"] != "medium" or not details["requires_approval"]:
                raise HTTPException(status_code=403, detail="Screen text verification must remain medium-risk, desktop-only, and approval-gated.")
            if (not isinstance(arguments, dict) or set(arguments) - {"expected_text", "minimum_confidence", "expected_application_name"}
                    or not isinstance(expected, str) or not 1 <= len(expected.strip()) <= 200
                    or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in expected)
                    or isinstance(confidence, bool) or not isinstance(confidence, int) or not 35 <= confidence <= 95
                    or (app_name is not None and (not isinstance(app_name, str) or not 1 <= len(app_name.strip()) <= 128
                        or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in app_name)))):
                raise HTTPException(status_code=422, detail="Screen text verification requires a bounded exact phrase, confidence from 35 to 95, and an optional executable name.")
        elif capability == "screen.verify_control":
            expected = arguments.get("expected_name") if isinstance(arguments, dict) else None
            control_type = arguments.get("control_type") if isinstance(arguments, dict) else None
            app_name = arguments.get("expected_application_name") if isinstance(arguments, dict) else None
            allowed_control_types = {"Button", "Hyperlink", "MenuItem", "TabItem", "CheckBox", "RadioButton"}
            if target_platform != "desktop" or not details or details["risk"] != "medium" or not details["requires_approval"]:
                raise HTTPException(status_code=403, detail="UI control verification must remain medium-risk, desktop-only, and approval-gated.")
            if (not isinstance(arguments, dict) or set(arguments) - {"expected_name", "control_type", "expected_application_name"}
                    or not isinstance(expected, str) or not 1 <= len(expected.strip()) <= 160
                    or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in expected)
                    or (control_type is not None and (not isinstance(control_type, str) or control_type not in allowed_control_types))
                    or (app_name is not None and (not isinstance(app_name, str) or not 1 <= len(app_name.strip()) <= 128
                        or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in app_name)))):
                raise HTTPException(status_code=422, detail="UI control verification requires an exact label and optional supported control type and executable name.")
        elif capability == "screen.verify_change":
            threshold = arguments.get("minimum_change_score", 10) if isinstance(arguments, dict) else 10
            app_name = arguments.get("expected_application_name") if isinstance(arguments, dict) else None
            if target_platform != "desktop" or not details or details["risk"] != "medium" or not details["requires_approval"]:
                raise HTTPException(status_code=403, detail="Screen change verification must remain medium-risk, desktop-only, and approval-gated.")
            if (not isinstance(arguments, dict) or set(arguments) - {"minimum_change_score", "expected_application_name"}
                    or isinstance(threshold, bool) or not isinstance(threshold, int) or not 5 <= threshold <= 100
                    or (app_name is not None and (not isinstance(app_name, str) or not 1 <= len(app_name.strip()) <= 128
                        or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in app_name)))):
                raise HTTPException(status_code=422, detail="Screen change verification requires a threshold from 5 to 100 and an optional executable name.")
        elif capability == "device.ui.click_named_element":
            name = arguments.get("name") if isinstance(arguments, dict) else None
            control_type = arguments.get("control_type") if isinstance(arguments, dict) else None
            allowed_control_types = {"Button", "Hyperlink", "MenuItem", "TabItem", "CheckBox", "RadioButton"}
            if target_platform != "desktop" or not details or details["risk"] != "high" or not details["requires_approval"]:
                raise HTTPException(status_code=403, detail="Named UI clicks must remain high-risk, desktop-only, and approval-gated.")
            if (not isinstance(arguments, dict) or set(arguments) not in ({"name"}, {"name", "control_type"})
                    or not isinstance(name, str) or not 1 <= len(name.strip()) <= 160
                    or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in name)
                    or (control_type is not None and control_type not in allowed_control_types)):
                raise HTTPException(status_code=422, detail="Named UI click requires an exact bounded label and an optional supported control type.")
            if _BLOCKED_UI_CLICK_LABEL.search(name):
                raise HTTPException(status_code=403, detail="This UI control label is blocked as a consequential action.")
        elif capability == "device.files.create_text":
            if target_platform != "desktop" or not details or details["risk"] != "medium" or not details["requires_approval"]:
                raise HTTPException(status_code=403, detail="File creation must remain medium-risk, desktop-only, and approval-gated.")
            if not isinstance(arguments, dict) or set(arguments) != {"root", "relative_path", "content"}:
                raise HTTPException(status_code=422, detail="File creation requires exactly root, relative_path, and content.")
            root = arguments.get("root")
            relative_path = arguments.get("relative_path")
            content = arguments.get("content")
            if root not in {"desktop", "documents", "downloads"} or not isinstance(relative_path, str) or not 1 <= len(relative_path) <= 512:
                raise HTTPException(status_code=422, detail="Choose a supported known folder and one short relative file path.")
            if not isinstance(content, str) or not 1 <= len(content) <= 4000 or chr(0) in content or any(ord(ch) < 32 and ord(ch) not in {9, 10, 13} for ch in content):
                raise HTTPException(status_code=422, detail="New text file content must contain 1–4,000 characters without unsupported control characters.")
            from pathlib import PureWindowsPath
            candidate = PureWindowsPath(relative_path)
            blocked = ("secret", "password", "credential", "token", "private", "id_rsa", "apikey", "api_key")
            if candidate.is_absolute() or candidate.drive or ".." in candidate.parts or any(ch in relative_path for ch in '< >:"|?*'.replace(" ", "")) or any(ord(ch) < 32 for ch in relative_path) or candidate.suffix.casefold() not in {".txt", ".md"} or candidate.name.startswith(".") or any(part in candidate.name.casefold() for part in blocked):
                raise HTTPException(status_code=422, detail="Only non-sensitive relative TXT or Markdown destinations can be created.")
        elif capability == "device.files.preview":
            if target_platform != "desktop" or not details or details["risk"] != "medium" or not details["requires_approval"]:
                raise HTTPException(status_code=403, detail="File preview must remain medium-risk, desktop-only, and approval-gated.")
            if not isinstance(arguments, dict) or set(arguments) != {"root", "relative_path"}:
                raise HTTPException(status_code=422, detail="File preview requires exactly root and relative_path.")
            root = arguments.get("root")
            relative_path = arguments.get("relative_path")
            if root not in {"desktop", "documents", "downloads"} or not isinstance(relative_path, str) or not 1 <= len(relative_path) <= 512:
                raise HTTPException(status_code=422, detail="Choose a supported known folder and one short relative file path.")
            from pathlib import PureWindowsPath
            candidate = PureWindowsPath(relative_path)
            blocked = ("secret", "password", "credential", "token", "private", "id_rsa", "apikey", "api_key")
            if candidate.is_absolute() or candidate.drive or ".." in candidate.parts or any(ch in relative_path for ch in '< >:"|?*'.replace(" ", "")) or any(ord(ch) < 32 for ch in relative_path) or candidate.suffix.casefold() not in {".txt", ".md", ".csv", ".log"} or candidate.name.startswith(".") or any(part in candidate.name.casefold() for part in blocked):
                raise HTTPException(status_code=422, detail="This file path or file type is not allowed for preview.")
        elif capability == "device.files.list":
            if target_platform != "desktop" or not details or details["risk"] != "medium" or not details["requires_approval"]:
                raise HTTPException(status_code=403, detail="File listing must remain medium-risk, desktop-only, and approval-gated.")
            if not isinstance(arguments, dict) or set(arguments) - {"root", "relative_path"}:
                raise HTTPException(status_code=422, detail="File listing accepts only root and relative_path.")
            root = arguments.get("root")
            relative_path = arguments.get("relative_path", ".")
            if root not in {"desktop", "documents", "downloads"} or not isinstance(relative_path, str) or len(relative_path) > 512:
                raise HTTPException(status_code=422, detail="Choose a supported known folder and a short relative path.")
            from pathlib import PureWindowsPath
            candidate = PureWindowsPath(relative_path)
            if candidate.is_absolute() or candidate.drive or ".." in candidate.parts or any(ch in relative_path for ch in '< >:"|?*'.replace(" ", "")) or any(ord(ch) < 32 for ch in relative_path):
                raise HTTPException(status_code=422, detail="Absolute paths and parent-folder traversal are not allowed.")
        elif capability in {"device.mouse.click", "device.mouse.scroll"}:
            if target_platform != "desktop" or not details or details["risk"] != "medium" or not details["requires_approval"]:
                raise HTTPException(status_code=403, detail="Mouse actions must remain medium-risk, desktop-only, and approval-gated.")
            if not isinstance(arguments, dict):
                raise HTTPException(status_code=422, detail="Mouse actions require structured arguments.")
            x, y = arguments.get("x"), arguments.get("y")
            required = {"x", "y", "observation_session_id", "window_identity", "coordinate_space"}
            allowed = required | ({"button"} if capability == "device.mouse.click" else {"delta"})
            session_id = arguments.get("observation_session_id")
            window_identity = arguments.get("window_identity")
            if (set(arguments) - allowed or not required.issubset(arguments)
                    or isinstance(x, bool) or not isinstance(x, int) or isinstance(y, bool) or not isinstance(y, int)
                    or not (0 <= x <= 32767 and 0 <= y <= 32767)
                    or arguments.get("coordinate_space") != "absolute_screen_pixels"
                    or not isinstance(session_id, str) or not isinstance(window_identity, str)
                    or not (
                        (session_id == "latest" and window_identity == "latest")
                        or (re.fullmatch(r"[0-9a-f]{32}", session_id) and re.fullmatch(r"[0-9a-f]{24}", window_identity))
                    )):
                raise HTTPException(status_code=422, detail="Mouse actions require bounded coordinates and a valid fresh observation session/window identity.")
            if capability == "device.mouse.click" and arguments.get("button", "left") not in {"left", "right"}:
                raise HTTPException(status_code=422, detail="Only left and right mouse clicks are supported.")
            if capability == "device.mouse.scroll":
                delta = arguments.get("delta")
                if isinstance(delta, bool) or not isinstance(delta, int) or delta == 0 or abs(delta) > 1200 or delta % 120:
                    raise HTTPException(status_code=422, detail="Scroll delta must be a non-zero multiple of 120 between -1200 and 1200.")
        elif capability in {"device.keyboard.shortcut", "device.keyboard.type_text"}:
            if target_platform != "desktop" or not details or details["risk"] != "medium" or not details["requires_approval"]:
                raise HTTPException(status_code=403, detail="Keyboard actions must remain medium-risk, desktop-only, and approval-gated.")
        elif capability in {"device.files.list", "device.files.preview", "device.files.create_text", "screen.observe", "screen.capture_ocr", "screen.inspect_elements", "screen.inspect_context", "screen.verify_text", "screen.verify_control", "screen.verify_change", "device.ui.click_element", "device.ui.click_named_element"}:
            # These capabilities have already passed their dedicated
            # desktop-only, argument-bound, approval-required checks above.
            pass
        elif not details or details["risk"] != "low" or details["requires_approval"]:
            raise HTTPException(status_code=403, detail="Phone requests are limited to supported low-risk actions or explicitly approval-gated actions.")
    task = _runtime_call(
        runtime.create_task,
        goal=request.goal,
        steps=request.steps,
        origin_device_id=device["device_id"],
        owner_user_id=device.get("user_id"),
        idempotency_key=request.idempotency_key,
        scheduled_at=request.scheduled_at,
    )
    return {"success": True, "task": task}


@router.get("/tasks/updates")
def get_origin_device_task_updates(authorization: str | None = Header(default=None)):
    device = _authorize_device(authorization)
    tasks = runtime.list_tasks(100, user_id=device.get("user_id") or "")
    updates = []
    for task in tasks:
        if device.get("user_id"):
            if task.get("owner_user_id") != device["user_id"]:
                continue
        elif task.get("origin_device_id") != device["device_id"]:
            continue
        display_step = task.get("current_step") or (
            task.get("next_step") if task.get("waiting_for_verification") else None
        )
        updates.append({
            "task_id": task["task_id"],
            "origin_device_id": task.get("origin_device_id"),
            "goal": task["goal"],
            "state": task["state"],
            "updated_at": task["updated_at"],
            "error": task["error"],
            "progress": task.get("progress"),
            "current_step": (
                {key: display_step.get(key) for key in ("step_id", "title", "capability", "state")}
                if display_step else None
            ),
            "next_step": (
                {key: task["next_step"].get(key) for key in ("step_id", "title", "capability", "state")}
                if task.get("next_step") else None
            ),
            "waiting_for_approval": task.get("waiting_for_approval", False),
            "waiting_for_verification": task.get("waiting_for_verification", False),
            "can_owner_confirm": (
                task.get("owner_user_id") == device.get("user_id")
                if task.get("owner_user_id")
                else task.get("origin_device_id") == device.get("device_id")
            ),
            "can_cancel_origin": (
                task.get("origin_device_id") == device.get("device_id")
                and task.get("owner_user_id") == device.get("user_id")
                and task.get("state") not in {"completed", "failed", "cancelled"}
            ),
            **task_presentation(task),
            "steps": [{
                "step_id": step["step_id"],
                "title": step["title"],
                "capability": step["capability"],
                "state": step["state"],
                "receipt": step["receipt"],
                "expected_outcome": step.get("expected_outcome"),
                "verification_required": step.get("verification_required", False),
                "error": step["error"],
            } for step in task["steps"]],
        })
    return {"success": True, "updates": updates}


def _approval_digest(task_id: str, step: dict[str, Any]) -> str:
    """Bind a one-time human confirmation to the exact task step and payload."""
    approval_scope = {
        "task_id": task_id,
        "step_id": step.get("step_id"),
        "capability": step.get("capability"),
        "target_platform": step.get("target_platform"),
        "arguments": step.get("arguments") or {},
    }
    canonical = json.dumps(approval_scope, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@router.get("/tasks/pending-approvals")
def list_origin_task_approvals(authorization: str | None = Header(default=None)):
    device = _authorize_device(authorization)
    approvals = []
    now = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()
    for task in runtime.list_tasks(100, user_id=device.get("user_id") or ""):
        if task.get("origin_device_id") != device["device_id"]:
            continue
        if task.get("scheduled_at") and task["scheduled_at"] > now:
            continue
        if task.get("expires_at") and task["expires_at"] <= now:
            continue
        for index, step in enumerate(task["steps"]):
            if step["state"] != "awaiting_approval":
                continue
            if any(previous["state"] != "completed" for previous in task["steps"][:index]):
                continue
            approvals.append({
                "task_id": task["task_id"], "goal": task["goal"],
                "step_id": step["step_id"], "title": step["title"],
                "capability": step["capability"], "arguments": step["arguments"],
                "confirmation_digest": _approval_digest(task["task_id"], step),
            })
    return {"success": True, "approvals": approvals}


@router.post("/tasks/{task_id}/steps/{step_id}/approve-origin")
def approve_origin_task_step(
    task_id: str, step_id: str, request: StepApprovalRequest,
    authorization: str | None = Header(default=None),
):
    device = _authorize_device(authorization)
    task = _runtime_call(runtime.get_task, task_id)
    if task.get("owner_user_id") != device.get("user_id") or task.get("origin_device_id") != device["device_id"]:
        raise HTTPException(status_code=403, detail="Only the originating device in this account can approve the task.")
    expires_at = task.get("expires_at")
    if expires_at:
        try:
            deadline = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=timezone.utc)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail="Task expiry is invalid; create a new task.") from exc
        if deadline <= datetime.now(timezone.utc):
            raise HTTPException(status_code=409, detail="This task has expired. Create a new request before approving.")
    step = next((item for item in task["steps"] if item["step_id"] == step_id), None)
    if not step or not step["approval_required"] or step["state"] != "awaiting_approval":
        raise HTTPException(status_code=409, detail="This step is not awaiting approval.")
    if step["capability"] not in {
        "device.keyboard.shortcut", "device.keyboard.type_text",
        "device.mouse.click", "device.mouse.scroll", "device.files.list", "device.files.preview",
        "device.files.create_text", "screen.observe", "screen.capture_ocr", "screen.inspect_elements",
        "screen.inspect_context", "screen.verify_text", "screen.verify_control", "screen.verify_change",
        "device.ui.click_element", "device.ui.click_named_element",
    }:
        raise HTTPException(status_code=403, detail="This approval route does not support the requested capability.")
    if any(previous["state"] != "completed" for previous in task["steps"][:step["position"]]):
        raise HTTPException(status_code=409, detail="Complete the preceding task steps before approving this action.")
    if not hmac.compare_digest(_approval_digest(task_id, step), request.confirmation_digest):
        raise HTTPException(status_code=409, detail="Action details changed. Review the updated request and approve again.")
    return {"success": True, "task": _runtime_call(runtime.approve_step, task_id, step_id)}


@router.post("/tasks/{task_id}/steps/{step_id}/reject-origin")
def reject_origin_task_step(task_id: str, step_id: str, authorization: str | None = Header(default=None)):
    device = _authorize_device(authorization)
    task = _runtime_call(runtime.get_task, task_id)
    if task.get("owner_user_id") != device.get("user_id") or task.get("origin_device_id") != device["device_id"]:
        raise HTTPException(status_code=403, detail="Only the originating device in this account can reject the task.")
    step = next((item for item in task["steps"] if item["step_id"] == step_id), None)
    if not step or step["capability"] not in {
        "device.keyboard.shortcut", "device.keyboard.type_text",
        "device.mouse.click", "device.mouse.scroll", "device.files.list", "device.files.preview",
        "device.files.create_text", "screen.observe", "screen.capture_ocr", "screen.inspect_elements",
        "screen.inspect_context", "screen.verify_text", "screen.verify_control", "screen.verify_change",
        "device.ui.click_element", "device.ui.click_named_element",
    } or step["state"] != "awaiting_approval":
        raise HTTPException(status_code=409, detail="This action is not awaiting your approval.")
    return {"success": True, "task": _runtime_call(runtime.reject_step, task_id, step_id)}


@router.get("/tasks/approvals")
def list_desktop_task_approvals(authorization: str | None = Header(default=None)):
    device = _authorize_device(authorization)
    if device["platform"] != "desktop":
        raise HTTPException(status_code=403, detail="Only a paired desktop can receive Windows confirmation requests.")
    approvals = []
    for task in runtime.list_tasks(100, user_id=device.get("user_id") or ""):
        for step in task["steps"]:
            if step["target_platform"] == "desktop" and step["state"] == "awaiting_approval" and step["capability"] in {"device.pc.shutdown", "device.pc.restart"} and step["capability"] in device["capabilities"]:
                approvals.append({"task_id": task["task_id"], "goal": task["goal"], "step_id": step["step_id"], "title": step["title"], "capability": step["capability"]})
    return {"success": True, "approvals": approvals}


@router.post("/tasks/{task_id}/steps/{step_id}/approve-device")
def approve_desktop_task_step(task_id: str, step_id: str, authorization: str | None = Header(default=None)):
    device = _authorize_device(authorization)
    if device["platform"] != "desktop":
        raise HTTPException(status_code=403, detail="Only a paired desktop can approve a Windows power action.")
    task = _runtime_call(runtime.get_task, task_id)
    if task.get("owner_user_id") != device.get("user_id"):
        raise HTTPException(status_code=403, detail="This task belongs to another VOSI account.")
    step = next((item for item in task["steps"] if item["step_id"] == step_id), None)
    if not step or step["target_platform"] != "desktop" or step["capability"] not in {"device.pc.shutdown", "device.pc.restart"} or step["capability"] not in device["capabilities"]:
        raise HTTPException(status_code=403, detail="This desktop approval is not valid for the requested action.")
    return {"success": True, "task": _runtime_call(runtime.approve_step, task_id, step_id)}


@router.post("/tasks/{task_id}/steps/{step_id}/reject-device")
def reject_desktop_task_step(task_id: str, step_id: str, authorization: str | None = Header(default=None)):
    device = _authorize_device(authorization)
    if device["platform"] != "desktop":
        raise HTTPException(status_code=403, detail="Only a paired desktop can reject a Windows power action.")
    task = _runtime_call(runtime.get_task, task_id)
    if task.get("owner_user_id") != device.get("user_id"):
        raise HTTPException(status_code=403, detail="This task belongs to another VOSI account.")
    step = next((item for item in task["steps"] if item["step_id"] == step_id), None)
    if not step or step["target_platform"] != "desktop" or step["capability"] not in {"device.pc.shutdown", "device.pc.restart"} or step["capability"] not in device["capabilities"]:
        raise HTTPException(status_code=403, detail="This desktop rejection is not valid for the requested action.")
    return {"success": True, "task": _runtime_call(runtime.reject_step, task_id, step_id)}


@router.get("/tasks/{task_id}/events")
def list_agent_task_events(
    task_id: str,
    limit: int = Query(default=50, ge=1, le=100),
    before_event_id: int | None = Query(default=None, gt=0),
    authorization: str | None = Header(default=None),
):
    """Read a bounded, account-scoped page of immutable task lifecycle events."""
    device = _authorize_device(authorization)
    task = _runtime_call(runtime.get_task, task_id)
    if (
        task.get("owner_user_id") != device.get("user_id")
        or (not device.get("user_id") and task.get("origin_device_id") != device.get("device_id"))
    ):
        raise HTTPException(status_code=403, detail="This task belongs to another account or device.")
    page = _runtime_call(
        runtime.list_audit_events, task_id, limit, before_event_id,
        user_id=device.get("user_id"),
    )
    return {"success": True, **page}


@router.get("/tasks/{task_id}/events/verify")
def verify_agent_task_event_ledger(
    task_id: str,
    authorization: str | None = Header(default=None),
):
    """Verify the complete task event hash chain without returning private event content."""
    device = _authorize_device(authorization)
    task = _runtime_call(runtime.get_task, task_id)
    if (
        task.get("owner_user_id") != device.get("user_id")
        or (not device.get("user_id") and task.get("origin_device_id") != device.get("device_id"))
    ):
        raise HTTPException(status_code=403, detail="This task belongs to another account or device.")
    integrity = _runtime_call(runtime.verify_audit_chain, task_id)
    return {"success": True, "integrity": integrity}


@router.get("/tasks/{task_id}/trust-summary")
def get_agent_task_trust_summary(task_id: str, authorization: str | None = Header(default=None)):
    """Account-scoped task ledger summary with integrity and evidence state, not raw receipts."""
    device = _authorize_device(authorization)
    task = _runtime_call(runtime.get_task, task_id)
    if (
        task.get("owner_user_id") != device.get("user_id")
        or (not device.get("user_id") and task.get("origin_device_id") != device.get("device_id"))
    ):
        raise HTTPException(status_code=403, detail="This task belongs to another account or device.")
    events = _runtime_call(runtime.list_audit_events, task_id, 100, None, user_id=device.get("user_id"))
    integrity = _runtime_call(runtime.verify_audit_chain, task_id)
    approvals = [
        {"event_id": item["event_id"], "event_type": item["event_type"],
         "step_id": item["step_id"], "occurred_at": item["occurred_at"]}
        for item in events["events"] if item["event_type"] in {"step_approved", "step_rejected"}
    ]
    evidence = []
    for step in task.get("steps", []):
        receipt = step.get("receipt") if isinstance(step.get("receipt"), dict) else {}
        verification = receipt.get("verification") if isinstance(receipt.get("verification"), dict) else {}
        evidence.append({
            "step_id": step.get("step_id"),
            "execution_success": receipt.get("execution_success") is True,
            "outcome_verified": receipt.get("outcome_verified") is True,
            "verification_method": verification.get("method"),
            "verified_at": verification.get("observed_at"),
            "receipt_present": bool(receipt),
        })
    return {
        "success": True,
        "task_id": task_id,
        "state": task.get("state"),
        "approval_history": approvals,
        "evidence_summary": evidence,
        "ledger_integrity": integrity,
        "events_page": {"total": events["total"], "has_more": events["has_more"]},
    }


@router.get("/tasks/{task_id}")
def get_agent_task(task_id: str, authorization: str | None = Header(default=None)):
    _authorize(authorization)
    task = _runtime_call(runtime.get_task, task_id)
    return {"success": True, "task": task}


@router.post("/tasks/{task_id}/steps/{step_id}/approve")
def approve_agent_step(
    task_id: str,
    step_id: str,
    authorization: str | None = Header(default=None),
):
    _authorize(authorization)
    task = _runtime_call(runtime.approve_step, task_id, step_id)
    return {"success": True, "task": task}


@router.post("/tasks/{task_id}/checkpoints/resume")
def resume_agent_task_checkpoint(task_id: str, authorization: str | None = Header(default=None)):
    """Only the originating authenticated device can continue past a checkpoint."""
    device = _authorize_device(authorization)
    task = _runtime_call(runtime.get_task, task_id)
    if task.get("owner_user_id") != device.get("user_id"):
        raise HTTPException(status_code=403, detail="This task belongs to another VOSI account.")
    if task.get("origin_device_id") and task.get("origin_device_id") != device.get("device_id"):
        raise HTTPException(status_code=403, detail="Only the originating device may resume this checkpoint.")
    return {"success": True, "task": _runtime_call(runtime.resume_task, task_id, device.get("device_id"))}



@router.get("/scheduled-tasks")
def list_scheduled_agent_tasks(
    limit: int = 50,
    authorization: str | None = Header(default=None),
):
    device = _authorize_device(authorization)
    if not device.get("user_id"):
        raise HTTPException(status_code=403, detail="An account-linked paired device is required.")
    tasks = _runtime_call(runtime.list_scheduled_tasks, device["user_id"], limit)
    return {"success": True, "tasks": tasks}


@router.post("/tasks/{task_id}/schedule")
def reschedule_agent_task(
    task_id: str,
    request: TaskScheduleRequest,
    authorization: str | None = Header(default=None),
):
    device = _authorize_device(authorization)
    task = _runtime_call(runtime.get_task, task_id)
    if task.get("owner_user_id") != device.get("user_id") or task.get("origin_device_id") != device.get("device_id"):
        raise HTTPException(status_code=403, detail="Only the originating paired device in this account may reschedule this task.")
    updated = _runtime_call(runtime.reschedule_task, task_id, request.scheduled_at, device.get("device_id"))
    return {"success": True, "task": updated}

@router.post("/tasks/{task_id}/cancel")
def cancel_agent_task(task_id: str, authorization: str | None = Header(default=None)):
    _authorize(authorization)
    task = _runtime_call(runtime.cancel_task, task_id)
    return {"success": True, "task": task}
@router.post("/tasks/{task_id}/cancel/origin")
def cancel_origin_agent_task(task_id: str, authorization: str | None = Header(default=None)):
    """Allow only the authenticated origin device to cancel its own account-scoped task."""
    device = _authorize_device(authorization)
    task = _runtime_call(runtime.get_task, task_id)
    if task.get("owner_user_id") != device.get("user_id") or task.get("origin_device_id") != device.get("device_id"):
        raise HTTPException(status_code=403, detail="Only the originating paired device may cancel this task.")
    cancelled = _runtime_call(runtime.cancel_task, task_id)
    return {"success": True, "task": cancelled}


@router.post("/devices/pairing/local")
def create_local_phone_pairing(request: Request):
    # The desktop app talks to its own loopback backend. Do not expose this
    # bootstrap route to LAN clients; the generated code is a temporary credential.
    client_host = request.client.host if request.client else ""
    if client_host not in {"127.0.0.1", "::1", "localhost"}:
        raise HTTPException(status_code=403, detail="Phone pairing-code generation is available only on this computer.")
    pairing = _runtime_call(devices.create_pairing, "android", "VOSI Android phone")
    return {"success": True, "pairing": pairing}


@router.post("/devices/pairing")
def create_device_pairing(
    request: DevicePairingRequest,
    authorization: str | None = Header(default=None),
):
    _authorize(authorization)
    pairing = _runtime_call(devices.create_pairing, request.platform, request.label)
    return {"success": True, "pairing": pairing}


@router.post("/devices/pair")
def complete_device_pairing(request: DevicePairCompleteRequest):
    # The short-lived, single-use pairing code is the bootstrap credential.
    paired = _runtime_call(devices.complete_pairing, request.pairing_code, request.capabilities, request.public_key_pem)
    return {"success": True, "device": paired}


@router.get("/devices")
def list_paired_devices(authorization: str | None = Header(default=None)):
    _authorize(authorization)
    return {"success": True, "devices": devices.list_devices()}


@router.delete("/devices/me")
def revoke_current_device(authorization: str | None = Header(default=None)):
    device = _authorize_device(authorization)
    result = _runtime_call(devices.revoke_device, device["device_id"])
    return {"success": True, **result}


@router.delete("/devices/{device_id}")
def revoke_paired_device(device_id: str, authorization: str | None = Header(default=None)):
    # Device revocation is an account-scoped security operation. A valid
    # application/API token alone is not sufficient to revoke another user's
    # paired device.
    actor = _authorize_device(authorization)
    account_id = actor.get("user_id")
    if not account_id:
        raise HTTPException(status_code=403, detail="An account-linked paired device is required to revoke devices.")
    owned_devices = devices.list_devices(user_id=account_id)
    target = next((item for item in owned_devices if item.get("device_id") == device_id), None)
    if target is None:
        # Do not disclose whether a device belonging to another account exists.
        raise HTTPException(status_code=404, detail="Device not found.")

    result = _runtime_call(devices.revoke_device, device_id)

    # Invalidate outstanding origin-device approvals and active task claims
    # immediately; do not wait for a worker's next claim poll to notice revocation.
    for task in runtime.list_tasks(100, user_id=account_id):
        if (
            task.get("origin_device_id") == device_id
            and task.get("state") not in {"completed", "failed", "cancelled"}
        ):
            _runtime_call(runtime.cancel_task, task["task_id"])
    return {"success": True, **result}


@router.post("/devices/{device_id}/heartbeat")
def device_heartbeat(device_id: str, authorization: str | None = Header(default=None)):
    device = _authorize_device(authorization)
    result = _runtime_call(devices.heartbeat, device_id, _bearer(authorization) or "")
    return {"success": True, "device": {**result, "platform": device["platform"], "label": device["label"]}}


@router.put("/devices/{device_id}/capabilities")
def update_device_capabilities(
    device_id: str,
    request: DeviceCapabilitiesUpdateRequest,
    authorization: str | None = Header(default=None),
):
    token = _bearer(authorization) or ""
    device = _authorize_device(authorization)
    result = _runtime_call(devices.update_capabilities, device_id, token, request.capabilities)
    return {"success": True, "device": {**result, "label": device["label"]}}


@router.post("/tasks/{task_id}/claim")
def claim_agent_task_step(
    task_id: str,
    authorization: str | None = Header(default=None),
):
    device = _authorize_device(authorization)
    task = _runtime_call(runtime.get_task, task_id)
    if task.get("owner_user_id") != device.get("user_id"):
        raise HTTPException(status_code=403, detail="This task belongs to another VOSI account.")
    # If the task's originating device has been revoked since it approved
    # the plan, invalidate the still-active task before any worker can claim
    # another step. Offline origin devices remain valid; revocation is the
    # explicit security signal.
    origin_device_id = task.get("origin_device_id")
    if origin_device_id and task.get("state") not in {"completed", "failed", "cancelled"}:
        origin_records = devices.list_devices(user_id=device.get("user_id"))
        origin_record = next(
            (item for item in origin_records if item.get("device_id") == origin_device_id),
            None,
        )
        if origin_record and origin_record.get("status") == "revoked":
            _runtime_call(runtime.cancel_task, task_id)
            raise HTTPException(
                status_code=409,
                detail="The originating device was revoked; this task has been cancelled and cannot be claimed.",
            )
    with claim_slot() as slot_available:
        if not slot_available:
            raise HTTPException(
                status_code=503,
                detail="Execution claim capacity is temporarily full; retry after a short delay.",
                headers={"Retry-After": "1"},
            )
        step = _runtime_call(
            runtime.claim_next_step,
            task_id,
            device["device_id"],
            device["platform"],
            set(device["capabilities"]),
        )
    if step is not None:
        step = {
            **step,
            "receipt_context": {"account_id": task.get("owner_user_id") or ""},
        }
    return {"success": True, "step": step}


@router.post("/tasks/{task_id}/steps/{step_id}/lease")
def renew_agent_task_claim(
    task_id: str,
    step_id: str,
    authorization: str | None = Header(default=None),
):
    """Renew a live execution lease for the exact authenticated paired worker."""
    device = _authorize_device(authorization)
    task = _runtime_call(runtime.get_task, task_id)
    if task.get("owner_user_id") != device.get("user_id"):
        raise HTTPException(status_code=403, detail="This task belongs to another VOSI account.")
    step = next((item for item in task.get("steps", []) if item.get("step_id") == step_id), None)
    if not step or step.get("target_platform") != device.get("platform") or step.get("capability") not in device.get("capabilities", []):
        raise HTTPException(status_code=403, detail="This paired device is not authorized for the claimed step.")
    lease = _runtime_call(runtime.renew_claim, task_id, step_id, device["device_id"])
    return {"success": True, "lease": lease}


@router.post("/tasks/{task_id}/steps/{step_id}/result")
def record_agent_step_result(
    task_id: str,
    step_id: str,
    request: DeviceStepResultRequest,
    authorization: str | None = Header(default=None),
):
    device = _authorize_device(authorization)
    existing_task = _runtime_call(runtime.get_task, task_id)
    if existing_task.get("owner_user_id") != device.get("user_id"):
        raise HTTPException(status_code=403, detail="This task belongs to another VOSI account.")

    receipt_id = None
    if request.success:
        public_key = device.get("public_key_pem")
        # Desktop and Android execute locally and must prove possession of their
        # registered key. Browser sessions retain their separate server-managed
        # page-evidence trust model until browser-key support is implemented.
        if not public_key and device.get("platform") != "browser":
            raise HTTPException(status_code=409, detail="This device has no registered signing key. Disconnect and pair it again with an updated CHERRY AI client.")
        if public_key:
            receipt = request.receipt
            claimed_step = next((item for item in existing_task.get("steps", []) if item.get("step_id") == step_id), None)
            if not claimed_step or claimed_step.get("claimed_by") != device["device_id"] or claimed_step.get("state") != "running":
                raise HTTPException(status_code=409, detail="The device does not hold the active claim for this step.")
            expected = {
                "account_id": existing_task.get("owner_user_id") or "",
                "device_id": device["device_id"],
                "task_id": task_id,
                "step_id": step_id,
                "capability": claimed_step.get("capability"),
                "args_sha256": arguments_sha256(claimed_step.get("arguments") or {}),
                "verified": request.verified,
            }
            try:
                verify_receipt(receipt, public_key, expected)
            except ReceiptVerificationError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            receipt_id = receipt["receipt_id"]

    task = _runtime_call(
        runtime.record_step_result,
        task_id,
        step_id,
        device["device_id"],
        request.success,
        request.verified,
        request.receipt,
        request.error,
        request.retryable,
        receipt_id=receipt_id,
    )
    return {"success": True, "task": task}

@router.post("/tasks/{task_id}/steps/{step_id}/verify")
def verify_agent_step_outcome(
    task_id: str,
    step_id: str,
    request: StepOutcomeVerificationRequest,
    authorization: str | None = Header(default=None),
):
    """Submit a fresh local observation from the paired device holding this step."""
    device = _authorize_device(authorization)
    task = _runtime_call(runtime.get_task, task_id)
    capability = request.method
    if capability == "owner.manual_confirmation":
        if request.evidence.strip() != "I visually confirmed the expected outcome.":
            raise HTTPException(status_code=422, detail="Manual confirmation must use the explicit CHERRY AI confirmation statement.")
        if task.get("owner_user_id"):
            if task.get("owner_user_id") != device.get("user_id"):
                raise HTTPException(status_code=403, detail="Only the authenticated account owner may manually confirm this task.")
        elif task.get("origin_device_id") != device.get("device_id"):
            raise HTTPException(status_code=403, detail="Only the device that originated this task may manually confirm its result.")
        evidence = {
            "method": capability,
            "evidence": "The authenticated task owner explicitly confirmed the visible outcome in CHERRY AI.",
            "observed_at": request.observed_at,
        }
        verified = _runtime_call(
            runtime.record_step_verification, task_id, step_id, device["device_id"], evidence,
            owner_confirmation=True, actor_user_id=device.get("user_id"),
        )
        return {"success": True, "task": verified}
    if task.get("owner_user_id"):
        if task.get("owner_user_id") != device.get("user_id"):
            raise HTTPException(status_code=403, detail="This task belongs to another account.")
    else:
        claimed_step = next(
            (item for item in task.get("steps", []) if item.get("step_id") == step_id),
            None,
        )
        if not claimed_step or claimed_step.get("claimed_by") != device.get("device_id"):
            raise HTTPException(status_code=403, detail="Only the paired desktop currently holding this step claim may submit its verification.")
    if capability not in {"screen.verify_text", "screen.verify_control", "screen.verify_change"}:
        raise HTTPException(status_code=422, detail="Verification method is not supported.")
    if capability not in device.get("capabilities", []):
        raise HTTPException(status_code=403, detail="This paired device has not been granted the requested verification capability.")
    evidence = {"method": capability, "evidence": request.evidence, "observed_at": request.observed_at}
    verified = _runtime_call(runtime.record_step_verification, task_id, step_id, device["device_id"], evidence)
    return {"success": True, "task": verified}
