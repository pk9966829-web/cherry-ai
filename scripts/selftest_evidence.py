"""Schema-versioned, privacy-conscious SelfTest evidence helpers."""
from __future__ import annotations
import json
import math
import os
import platform
import subprocess
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 2
VALID_STATUSES = {"PASS", "FAIL", "BLOCKED", "NOT RUN", "MANUAL REQUIRED"}
VALID_FAILURE_CODES = {
    "MISSING_EXECUTABLE", "TIMEOUT", "NONZERO_EXIT", "PROCESS_START_ERROR",
    "AUDIO_BACKEND_MISSING", "MICROPHONE_PERMISSION_OR_DEVICE",
    "LOW_INPUT_LEVEL", "MANUAL_CONFIRMATION_REQUIRED",
    "INVALID_TEST_CONFIGURATION", "AUDIO_TEST_ERROR",
    "DEVICE_NOT_CONNECTED", "DEVICE_NOT_AUTHORIZED", "AMBIGUOUS_DEVICE_TARGET",
}

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()

def environment_metadata(root: Path) -> dict[str, Any]:
    """Collect non-secret runtime facts; never serialize process environment."""
    metadata: dict[str, Any] = {
        "platform": platform.platform(),
        "python_version": platform.python_version(),
        "python_implementation": platform.python_implementation(),
    }
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=root, check=True,
            capture_output=True, text=True, timeout=5, shell=False,
        ).stdout.strip()
        if len(commit) == 40 and all(c in "0123456789abcdef" for c in commit.lower()):
            metadata["commit_sha"] = commit
    except (OSError, subprocess.SubprocessError):
        pass
    return metadata

def validate_report(report: dict[str, Any]) -> None:
    if not isinstance(report, dict):
        raise ValueError("SelfTest evidence report must be an object")
    if type(report.get("schema_version")) is not int or report["schema_version"] != SCHEMA_VERSION:
        raise ValueError("Unsupported SelfTest evidence schema version")
    if report.get("product") != "CHERRY AI":
        raise ValueError("Evidence product must be CHERRY AI")
    if not isinstance(report.get("status"), str) or report["status"] not in VALID_STATUSES:
        raise ValueError("Invalid SelfTest status")
    if not isinstance(report.get("run_id"), str) or not report["run_id"].strip():
        raise ValueError("Evidence run_id is required")
    if not isinstance(report.get("profile"), str) or not report["profile"].strip():
        raise ValueError("Evidence profile is required")
    if not isinstance(report.get("steps"), list) or not report["steps"]:
        raise ValueError("Evidence steps must be a non-empty list")
    step_names: set[str] = set()
    for step in report["steps"]:
        if not isinstance(step, dict):
            raise ValueError("Every evidence step must be an object")
        if not isinstance(step.get("status"), str) or step["status"] not in VALID_STATUSES:
            raise ValueError("Every evidence step must have a valid status")
        if not isinstance(step.get("name"), str) or not step["name"].strip():
            raise ValueError("Every evidence step must have a name")
        if step["name"] in step_names:
            raise ValueError("Evidence step names must be unique")
        step_names.add(step["name"])
        failure_code = step.get("failure_code")
        if failure_code is not None and (
            not isinstance(failure_code, str) or failure_code not in VALID_FAILURE_CODES
        ):
            raise ValueError("Every evidence failure_code must be recognized")
        duration = step.get("duration_seconds")
        if duration is not None and (
            type(duration) not in (int, float) or not math.isfinite(duration) or duration < 0
        ):
            raise ValueError("Every evidence duration_seconds must be a finite non-negative number")

    step_statuses = {step["status"] for step in report["steps"]}
    if report["status"] == "PASS" and step_statuses != {"PASS"}:
        raise ValueError("A PASS report requires every evidence step to PASS")
    if report["status"] == "FAIL" and "FAIL" not in step_statuses:
        raise ValueError("A FAIL report requires at least one failed evidence step")
    if report["status"] == "BLOCKED" and "BLOCKED" not in step_statuses:
        raise ValueError("A BLOCKED report requires at least one blocked evidence step")
    if report["status"] == "MANUAL REQUIRED" and "MANUAL REQUIRED" not in step_statuses:
        raise ValueError("A MANUAL REQUIRED report needs a manual evidence step")
    if report["status"] == "NOT RUN" and step_statuses != {"NOT RUN"}:
        raise ValueError("A NOT RUN report may contain only NOT RUN evidence steps")

def write_report_atomic(report: dict[str, Any], destination: Path) -> Path:
    """Validate then atomically replace a local JSON report."""
    validate_report(report)
    target = destination.expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(report, indent=2, sort_keys=True) + "\n"
    fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, target)
    except BaseException:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise
    return target

def make_run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"selftest-{stamp}-{uuid.uuid4().hex[:8]}"
