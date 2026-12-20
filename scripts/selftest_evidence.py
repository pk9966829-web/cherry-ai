"""Schema-versioned, privacy-conscious SelfTest evidence helpers."""
from __future__ import annotations
import json
import math
import os
import platform
import re
import subprocess
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 2
VALID_STATUSES = {"PASS", "FAIL", "BLOCKED", "NOT RUN", "MANUAL REQUIRED"}
MAX_EVIDENCE_STEPS = 100
MAX_TEXT_FIELD = 2000
MAX_REPORT_BYTES = 1_000_000
ALLOWED_ENVIRONMENT_FIELDS = {"platform", "python_version", "python_implementation", "commit_sha"}
ALLOWED_REPORT_FIELDS = {
    "schema_version", "product", "status", "run_id", "profile", "description",
    "started_at", "finished_at", "steps", "environment", "limitations",
}
ALLOWED_STEP_FIELDS = {
    "name", "status", "failure_code", "started_at", "finished_at", "exit_code",
    "error", "output_summary", "command_label", "working_directory", "command",
    "duration_seconds",
}
_TIMESTAMP_PATTERN = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$"
)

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

def _validate_timestamp(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or len(value) > 64:
        raise ValueError(f"{field} must be a bounded timezone-aware ISO-8601 timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be a valid timezone-aware ISO-8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone (expected a timezone-aware ISO-8601 timestamp)")
    if not _TIMESTAMP_PATTERN.fullmatch(value):
        raise ValueError(f"{field} must be a valid timezone-aware ISO-8601 timestamp")
    return parsed


def validate_report(report: dict[str, Any]) -> None:
    if not isinstance(report, dict):
        raise ValueError("SelfTest evidence report must be an object")
    if set(report) - ALLOWED_REPORT_FIELDS:
        raise ValueError("Evidence report contains unsupported fields")
    if type(report.get("schema_version")) is not int or report["schema_version"] != SCHEMA_VERSION:
        raise ValueError("Unsupported SelfTest evidence schema version")
    if report.get("product") != "CHERRY AI":
        raise ValueError("Evidence product must be CHERRY AI")
    if not isinstance(report.get("status"), str) or report["status"] not in VALID_STATUSES:
        raise ValueError("Invalid SelfTest status")
    if (not isinstance(report.get("run_id"), str) or not report["run_id"].strip()
            or len(report["run_id"]) > 100
            or any(ord(character) < 32 or ord(character) == 127 for character in report["run_id"])):
        raise ValueError("Evidence run_id is required and must be bounded plain text")
    if (not isinstance(report.get("profile"), str) or not report["profile"].strip()
            or len(report["profile"]) > 80
            or any(ord(character) < 32 or ord(character) == 127 for character in report["profile"])):
        raise ValueError("Evidence profile is required and must be bounded plain text")
    description = report.get("description")
    if description is not None and (not isinstance(description, str) or len(description) > 500
                                    or any(ord(character) < 32 or ord(character) == 127 for character in description)):
        raise ValueError("Evidence description must be a bounded string")
    limitations = report.get("limitations")
    if limitations is not None and (
        not isinstance(limitations, list) or len(limitations) > 20
        or any(not isinstance(item, str) or len(item) > 500
                   or any(ord(character) < 32 or ord(character) == 127 for character in item)
                   for item in limitations)
    ):
        raise ValueError("Evidence limitations must be a bounded list of strings")
    if not isinstance(report.get("steps"), list) or not report["steps"] or len(report["steps"]) > MAX_EVIDENCE_STEPS:
        raise ValueError("Evidence steps must be a non-empty list of at most 100 items")
    if "environment" in report:
        environment = report["environment"]
        if not isinstance(environment, dict) or set(environment) - ALLOWED_ENVIRONMENT_FIELDS:
            raise ValueError("Evidence environment contains unsupported or sensitive fields")
        commit = environment.get("commit_sha")
        if commit is not None and (not isinstance(commit, str) or not re.fullmatch(r"[0-9a-fA-F]{40}", commit)):
            raise ValueError("Evidence commit_sha must be a 40-character Git SHA")
        for key, value in environment.items():
            if (not isinstance(value, str) or not value.strip() or len(value) > 200
                    or any(ord(character) < 32 or ord(character) == 127 for character in value)):
                raise ValueError(f"Evidence environment field {key} is invalid")
    report_started = _validate_timestamp(report["started_at"], "started_at") if "started_at" in report else None
    report_finished = _validate_timestamp(report["finished_at"], "finished_at") if "finished_at" in report else None
    if (report_started is None) != (report_finished is None):
        raise ValueError("Evidence report must include both started_at and finished_at")
    if report_started is not None and report_finished < report_started:
        raise ValueError("Evidence report finished_at cannot precede started_at")
    step_names: set[str] = set()
    for step in report["steps"]:
        if not isinstance(step, dict):
            raise ValueError("Every evidence step must be an object")
        if set(step) - ALLOWED_STEP_FIELDS:
            raise ValueError("Evidence step contains unsupported fields")
        if not isinstance(step.get("status"), str) or step["status"] not in VALID_STATUSES:
            raise ValueError("Every evidence step must have a valid status")
        if (not isinstance(step.get("name"), str) or not step["name"].strip() or len(step["name"]) > 120
                or any(ord(character) < 32 or ord(character) == 127 for character in step["name"])):
            raise ValueError("Evidence step name must be present, bounded plain text, and contain no control characters")
        if step["name"] in step_names:
            raise ValueError("Evidence step names must be unique")
        step_names.add(step["name"])
        failure_code = step.get("failure_code")
        if failure_code is not None and (
            not isinstance(failure_code, str) or failure_code not in VALID_FAILURE_CODES
        ):
            raise ValueError("Every evidence failure_code must be recognized")
        for field in ("started_at", "finished_at"):
            if field in step:
                _validate_timestamp(step[field], f"step {field}")
        if ("started_at" in step) != ("finished_at" in step):
            raise ValueError("Evidence step must include both started_at and finished_at")
        if "started_at" in step:
            step_started = _validate_timestamp(step["started_at"], "step started_at")
            step_finished = _validate_timestamp(step["finished_at"], "step finished_at")
            if step_finished < step_started:
                raise ValueError("Evidence step finished_at cannot precede started_at")
            if report_started is not None and (step_started < report_started or step_finished > report_finished):
                raise ValueError("Evidence step timestamps must fall within the report timeline")
        exit_code = step.get("exit_code")
        if exit_code is not None and (type(exit_code) is not int or not -255 <= exit_code <= 255):
            raise ValueError("Evidence exit_code must be an integer between -255 and 255")
        if failure_code == "NONZERO_EXIT" and (
            step["status"] != "FAIL" or (exit_code is not None and exit_code == 0)
        ):
            raise ValueError("NONZERO_EXIT requires a failed step and non-zero exit code")
        if exit_code is not None and ((step["status"] == "PASS" and exit_code != 0) or (step["status"] == "FAIL" and exit_code == 0)):
            raise ValueError("Evidence exit_code conflicts with the step status")
        if failure_code in {"MISSING_EXECUTABLE", "TIMEOUT", "PROCESS_START_ERROR"} and step["status"] != "BLOCKED":
            raise ValueError("Process-start failure codes require a BLOCKED step")
        for field in ("error", "output_summary", "command_label", "working_directory"):
            value = step.get(field)
            if value is not None and (
                not isinstance(value, str)
                or len(value) > MAX_TEXT_FIELD
                or any(ord(character) < 32 or ord(character) == 127 for character in value)
            ):
                raise ValueError(f"Evidence step {field} must be a bounded string")
        command = step.get("command")
        empty_command_allowed = failure_code == "INVALID_TEST_CONFIGURATION" and step["status"] == "BLOCKED"
        if command is not None and (
            not isinstance(command, list) or (not command and not empty_command_allowed) or len(command) > 64
            or any(
                not isinstance(argument, str) or not argument or len(argument) > 500
                or any(ord(character) < 32 or ord(character) == 127 for character in argument)
                for argument in command
            )
        ):
            raise ValueError("Evidence step command must be a bounded list of plain strings")
        duration = step.get("duration_seconds")
        if duration is not None and (
            type(duration) not in (int, float) or not math.isfinite(duration) or duration < 0 or duration > 86400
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
    if len(payload.encode("utf-8")) > MAX_REPORT_BYTES:
        raise ValueError(f"SelfTest evidence report exceeds the {MAX_REPORT_BYTES}-byte limit")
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
