"""Probe Android ADB connectivity without interacting with device data.

This proves only that exactly one authorized Android target is visible to ADB.
It does not install, launch, inspect, or modify CHERRY AI on the device.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scripts.selftest_evidence import (
    SCHEMA_VERSION, environment_metadata, make_run_id, write_report_atomic,
)

ROOT = Path(__file__).resolve().parents[1]


def probe_adb(adb: str | None = None, timeout: int = 15) -> dict[str, Any]:
    executable = adb or shutil.which("adb")
    started = datetime.now(timezone.utc).isoformat()
    step: dict[str, Any] = {
        "name": "android-adb-connectivity",
        "status": "BLOCKED",
        "failure_code": None,
        "started_at": started,
        "finished_at": None,
        "device_count": 0,
        "authorized_device_count": 0,
        "device_serials_recorded": False,
    }
    if not executable:
        step["failure_code"] = "MISSING_EXECUTABLE"
        step["finished_at"] = datetime.now(timezone.utc).isoformat()
        return step

    try:
        result = subprocess.run(
            [executable, "devices", "-l"],
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
        )
    except subprocess.TimeoutExpired:
        step["failure_code"] = "TIMEOUT"
        step["finished_at"] = datetime.now(timezone.utc).isoformat()
        return step
    except OSError:
        step["failure_code"] = "PROCESS_START_ERROR"
        step["finished_at"] = datetime.now(timezone.utc).isoformat()
        return step

    if result.returncode != 0:
        step["status"] = "FAIL"
        step["failure_code"] = "NONZERO_EXIT"
        step["finished_at"] = datetime.now(timezone.utc).isoformat()
        return step

    entries = []
    for line in result.stdout.splitlines():
        parts = line.split()
        # Ignore the header, daemon chatter and empty lines. ADB device rows
        # begin with a serial-like token followed by a state token.
        if len(parts) < 2 or parts[0] == "List":
            continue
        state = parts[1].lower()
        if state in {"device", "unauthorized", "offline", "no"}:
            entries.append("unauthorized" if state == "no" else state)

    step["device_count"] = len(entries)
    step["authorized_device_count"] = sum(state == "device" for state in entries)
    if not entries:
        step["failure_code"] = "DEVICE_NOT_CONNECTED"
    elif any(state in {"unauthorized", "offline"} for state in entries):
        step["failure_code"] = "DEVICE_NOT_AUTHORIZED"
    elif len(entries) != 1:
        step["failure_code"] = "AMBIGUOUS_DEVICE_TARGET"
    elif entries[0] == "device":
        step["status"] = "PASS"
        step["failure_code"] = None
    else:
        step["failure_code"] = "DEVICE_NOT_CONNECTED"

    step["finished_at"] = datetime.now(timezone.utc).isoformat()
    return step


def build_report(step: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": make_run_id(),
        "product": "CHERRY AI",
        "profile": "android-adb-probe",
        "description": "Non-invasive check that one authorized Android target is visible to ADB.",
        "status": step["status"],
        "environment": environment_metadata(ROOT),
        "started_at": step["started_at"],
        "finished_at": step["finished_at"],
        "steps": [step],
        "limitations": [
            "PASS proves ADB visibility only; it does not prove CHERRY AI installation, launch, pairing, LAN, permissions or background behavior.",
            "No device serial, account data, screenshots, logs or personal files are stored.",
            "Physical app behavior still requires the separate Android instrumentation and manual device checks.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", help="Optional explicit adb executable path.")
    parser.add_argument("--report", type=Path, default=Path("artifacts/selftest/android-adb.json"))
    args = parser.parse_args(argv)

    report = build_report(probe_adb(args.adb))
    destination = write_report_atomic(report, args.report)
    print(f"Report written to {destination}")
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
