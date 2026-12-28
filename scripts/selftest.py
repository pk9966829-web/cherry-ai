"""Run named, allowlisted CHERRY AI test profiles.

This runner never accepts arbitrary shell commands. Hardware-dependent checks are
reported as manual requirements in testing/README.md, not silently skipped.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

if __package__:
    from .selftest_evidence import SCHEMA_VERSION, environment_metadata, make_run_id, write_report_atomic
else:
    # Direct script execution puts scripts/ rather than the repository root on sys.path.
    from selftest_evidence import SCHEMA_VERSION, environment_metadata, make_run_id, write_report_atomic

ROOT = Path(__file__).resolve().parents[1]

PROFILES: dict[str, dict[str, Any]] = {
    "backend": {
        "description": "All root and backend pytest suites, including API, agent, voice-contract and isolation tests.",
        "steps": [
            {
                "name": "backend-and-root-tests",
                "command": [sys.executable, "-m", "pytest", "--import-mode=importlib", "-q", "tests", "backend/tests"],
                "cwd": ".",
                "timeout": 1800,
            }
        ],
    },
    "desktop-safety": {
        "description": "Focused Windows desktop safety regression: executor allowlists, file access boundaries, named UI actions, screen privacy, observation lifecycle and verified control.",
        "steps": [{
            "name": "desktop-safety-regression-tests",
            "command": [sys.executable, "-m", "pytest", "--import-mode=importlib", "-q",
                "desktop/tests/test_executor.py",
                "desktop/tests/test_file_access.py",
                "desktop/tests/test_named_ui_click.py",
                "desktop/tests/test_named_ui_click_executor.py",
                "desktop/tests/test_phase11_privacy_handoff_regression.py",
                "desktop/tests/test_screen_observation_lifecycle.py",
                "desktop/tests/test_screen_privacy.py",
                "desktop/tests/test_screen_control_verification_executor.py",
                "desktop/tests/test_screen_verification_executor.py"],
            "cwd": ".",
            "timeout": 900,
        }],
    },
    "desktop": {
        "description": "Desktop executor, screen observation, UI automation and verification tests.",
        "steps": [
            {
                "name": "desktop-python-tests",
                "command": [sys.executable, "-m", "pytest", "--import-mode=importlib", "-q", "desktop/tests"],
                "cwd": ".",
                "timeout": 1200,
            }
        ],
    },
    "voice": {
        "description": "Voice API authentication/account isolation, persistent request-ID deduplication for Android retries, replay-safe responses, provider failure handling, transcript persistence, browser speech interruption, Windows microphone disconnect/permission recovery, bounded eight-attempt hands-free reconnect recovery with manual resume, TTS-error wake-listening recovery, Android TTS interruption and audio-focus lifecycle; does not test physical microphones or speakers.",
        "steps": [
            {
                "name": "voice-contract-tests",
                "command": [
                    sys.executable, "-m", "pytest", "--import-mode=importlib", "-q",
                    "tests/test_companion_voice.py",
                    "backend/tests/test_phase14_6_voice_pipeline.py",
                    "tests/test_voice_interruption_contract.py",
                ],
                "cwd": ".",
                "timeout": 600,
            }
        ],
    },
    "calls": {
        "description": "Telephony receptionist, consent flow, call summaries and follow-up API contract tests; does not place real calls.",
        "steps": [{
            "name": "telephony-and-call-followup-tests",
            "command": [sys.executable, "-m", "pytest", "--import-mode=importlib", "-q",
                "tests/test_call_receptionist.py",
                "tests/test_call_summary_store.py",
                "tests/test_call_followups_api.py",
                "backend/tests/test_call_intelligence.py",
                "backend/tests/test_call_receptionist.py",
                "backend/tests/test_call_summary_store.py"],
            "cwd": ".",
            "timeout": 900,
        }],
    },
    "agents": {
        "description": "Agent runtime, API, planning, specialist delegation and skill tests.",
        "steps": [{
            "name": "agent-and-specialist-tests",
            "command": [sys.executable, "-m", "pytest", "--import-mode=importlib", "-q",
                "tests/test_agent_runtime.py", "tests/test_agent_api.py",
                "tests/test_task_orchestrator.py",
                "backend/tests/test_autonomous_task_intelligence.py",
                "backend/tests/test_specialist_assignment.py",
                "backend/tests/test_specialist_dispatcher.py",
                "backend/tests/test_specialist_provider.py",
                "backend/tests/test_specialist_review.py",
                "backend/tests/test_specialist_supervisor.py",
                "backend/tests/test_specialist_team.py",
                "backend/tests/test_specialist_work_orders.py",
                "backend/tests/test_specialist_worker.py",
                "backend/tests/test_agent_skills.py"],
            "cwd": ".",
            "timeout": 1200,
        }],
    },
    "browser": {
        "description": "Browser agent, approval policy, bridge authentication and cloud browser tests.",
        "steps": [{
            "name": "browser-agent-tests",
            "command": [sys.executable, "-m", "pytest", "--import-mode=importlib", "-q",
                "tests/test_browser_agent_api.py", "tests/test_browser_agent_approval.py",
                "tests/test_browser_agent_core.py", "tests/test_browser_agent_phase35_36.py",
                "tests/test_browser_bridge_auth.py", "tests/test_cloud_browser_worker.py",
                "tests/test_cloud_worker.py",
                "backend/tests/test_phase5_browser_integration_contract.py"],
            "cwd": ".",
            "timeout": 900,
        }],
    },
    "memory": {
        "description": "Personal memory APIs, lifecycle, account scoping and companion memory tests.",
        "steps": [{
            "name": "memory-tests",
            "command": [sys.executable, "-m", "pytest", "--import-mode=importlib", "-q",
                "backend/tests/test_personal_memory_api.py",
                "backend/tests/test_phase14_7_memory_lifecycle.py",
                "tests/test_account_legacy_storage.py",
                "tests/test_companion_brain.py",
                "backend/tests/test_phase6_memory_consent.py"],
            "cwd": ".",
            "timeout": 900,
        }],
    },
    "connectors": {
        "description": "Gmail, Calendar, Drive, OAuth, account dispatch and MCP connector tests.",
        "steps": [{
            "name": "connector-tests",
            "command": [sys.executable, "-m", "pytest", "--import-mode=importlib", "-q",
                "backend/tests/test_connectors_api.py",
                "backend/tests/test_connectors_calendar_api.py",
                "backend/tests/test_connectors_dispatch_api.py",
                "backend/tests/test_connectors_drive_api.py",
                "backend/tests/test_connectors_gmail_api.py",
                "backend/tests/test_connectors_oauth_api.py",
                "backend/tests/test_connectors_token_store.py",
                "backend/tests/test_mcp_compat_api.py",
                "backend/tests/test_phase14_8_connector_policy.py"],
            "cwd": ".",
            "timeout": 900,
        }],
    },
    "security": {
        "description": "Account isolation, permissions, secrets, audit, privacy, request limits and receipt security tests.",
        "steps": [{
            "name": "security-and-isolation-tests",
            "command": [sys.executable, "-m", "pytest", "--import-mode=importlib", "-q",
                "tests/test_phase12_1_account_isolation.py",
                "tests/test_screen_privacy.py", "tests/test_request_limits.py",
                "tests/test_power_action_confirmation.py",
                "backend/tests/test_account_companion_isolation.py",
                "backend/tests/test_account_task_isolation.py",
                "backend/tests/test_phase12_3_permissions_approval.py",
                "backend/tests/test_phase12_4_crypto_secrets.py",
                "backend/tests/test_phase12_5_security_audit.py",
                "backend/tests/test_phase14_13_security_audit.py",
                "backend/tests/test_receipt_security.py"],
            "cwd": ".",
            "timeout": 900,
        }],
    },
    "pairing": {
        "description": "QR pairing, companion authentication and device capability registration tests.",
        "steps": [{
            "name": "device-pairing-tests",
            "command": [sys.executable, "-m", "pytest", "--import-mode=importlib", "-q",
                "tests/test_qr_pairing.py", "tests/test_companion.py",
                "tests/test_device_registry.py",
                "backend/tests/test_device_registry_capabilities.py",
                "backend/tests/test_android_semantic_click.py"],
            "cwd": ".",
            "timeout": 900,
        }],
    },
    "models": {
        "description": "Provider selection, fallback, planner routing and companion model integration tests.",
        "steps": [{
            "name": "model-routing-tests",
            "command": [sys.executable, "-m", "pytest", "--import-mode=importlib", "-q",
                "backend/tests/test_model_routing.py",
                "backend/tests/test_planner_model_routing.py",
                "tests/test_companion_brain.py",
                "backend/tests/test_benchmark_api.py"],
            "cwd": ".",
            "timeout": 900,
        }],
    },
    "frontend": {
        "description": "TypeScript typecheck and production frontend build.",
        "steps": [
            {
                "name": "frontend-production-build",
                "command": ["npm.cmd" if os.name == "nt" else "npm", "run", "build"],
                "cwd": "screen ai",
                "timeout": 1200,
            }
        ],
    },
    "android": {
        "description": "Android JVM unit tests and debug APK build.",
        "steps": [
            {
                "name": "android-unit-tests-and-apk",
                "command": [
                    "gradle.bat" if os.name == "nt" else "gradle",
                    "-p", "android", "--no-daemon",
                    ":app:testDebugUnitTest", ":app:assembleDebug",
                ],
                "cwd": ".",
                "timeout": 2100,
            }
        ],
    },
    "android-instrumentation": {
        "description": "Android connected instrumentation tests; requires an already running emulator or attached test device.",
        "steps": [
            {
                "name": "android-connected-instrumentation",
                "command": [
                    "gradle.bat" if os.name == "nt" else "gradle",
                    "-p", "android", "--no-daemon", ":app:connectedDebugAndroidTest",
                ],
                "cwd": ".",
                "timeout": 2400,
            }
        ],
    },
    "android-companion": {
        "description": "Android companion source contracts for manifest permissions, secure pairing credentials, screen privacy, semantic-click guards, backend URL policy, background recovery, voice cancellation/timeout recovery, persistent request-ID reuse after network failure, Activity lifecycle cleanup, TTS interruption and Android audio-focus acquisition/release.",
        "steps": [{
            "name": "android-companion-contract-tests",
            "command": [sys.executable, "-m", "pytest", "--import-mode=importlib", "-q",
                "tests/test_android_companion_contract.py"],
            "cwd": ".",
            "timeout": 180,
        }],
    },
    "android-device": {
        "description": "Non-invasive ADB probe; passes only when exactly one authorized Android device is connected. Does not inspect or modify device data.",
        "steps": [{
            "name": "android-device-connectivity-probe",
            "command": [sys.executable, "scripts/android_adb_probe.py", "--report", "artifacts/selftest/android-adb.json"],
            "cwd": ".",
            "timeout": 30,
        }],
    },
    "integration": {
        "description": "Local cross-component integration: FastAPI agent API, paired-device authorization, browser worker queue, companion API, approval policy and durable end-to-end acceptance. All external executors are inert fixtures.",
        "steps": [{
            "name": "backend-device-browser-integration",
            "command": [sys.executable, "-m", "pytest", "--import-mode=importlib", "-q",
                "tests/test_selftest_e2e.py", "tests/test_agent_api.py",
                "tests/test_companion.py", "tests/test_browser_agent_api.py",
                "tests/test_browser_agent_approval.py", "tests/test_browser_bridge_auth.py",
                "tests/test_device_registry.py"],
            "cwd": ".",
            "timeout": 900,
        }, {
            "name": "desktop-agent-integration-contracts",
            "command": [sys.executable, "-m", "pytest", "--import-mode=importlib", "-q", "desktop/tests"],
            "cwd": ".",
            "timeout": 1200,
        }],
    },
    "e2e": {
        "description": "End-to-end agent acceptance: persisted planning, approval gates, capability-scoped claims, independent verification, execution receipts, audit integrity, bounded specialist delegation, provider-failure retry limits, expired-lease recovery across supervisor restarts, duplicate-result rejection, parent-cancellation invalidation and live parent-state revalidation with inert synthetic adapters.",
        "steps": [{
            "name": "agent-end-to-end-acceptance",
            "command": [sys.executable, "-m", "pytest", "--import-mode=importlib", "-q", "tests/test_selftest_e2e.py", "backend/tests/test_specialist_worker.py", "backend/tests/test_specialist_supervisor.py"],
            "cwd": ".",
            "timeout": 300,
        }],
    },
    "full": {
        "description": "Backend, desktop, frontend and Android unit/build checks. Physical hardware checks remain separate.",
        "steps": [
            {
                "name": "backend-and-root-tests",
                "command": [sys.executable, "-m", "pytest", "--import-mode=importlib", "-q", "tests", "backend/tests"],
                "cwd": ".",
                "timeout": 1800,
            },
            {
                "name": "desktop-python-tests",
                "command": [sys.executable, "-m", "pytest", "--import-mode=importlib", "-q", "desktop/tests"],
                "cwd": ".",
                "timeout": 1200,
            },
            {
                "name": "telephony-and-call-followup-tests",
                "command": [sys.executable, "-m", "pytest", "--import-mode=importlib", "-q",
                    "tests/test_call_receptionist.py", "tests/test_call_summary_store.py",
                    "tests/test_call_followups_api.py", "backend/tests/test_call_intelligence.py",
                    "backend/tests/test_call_receptionist.py", "backend/tests/test_call_summary_store.py"],
                "cwd": ".",
                "timeout": 900,
            },
            {
                "name": "agent-end-to-end-acceptance",
                "command": [sys.executable, "-m", "pytest", "--import-mode=importlib", "-q", "tests/test_selftest_e2e.py"],
                "cwd": ".",
                "timeout": 300,
            },
            {
                "name": "frontend-production-build",
                "command": ["npm.cmd" if os.name == "nt" else "npm", "run", "build"],
                "cwd": "screen ai",
                "timeout": 1200,
            },
            {
                "name": "android-companion-contract-tests",
                "command": [sys.executable, "-m", "pytest", "--import-mode=importlib", "-q",
                    "tests/test_android_companion_contract.py"],
                "cwd": ".",
                "timeout": 180,
            },
            {
                "name": "android-unit-tests-and-apk",
                "command": [
                    "gradle.bat" if os.name == "nt" else "gradle",
                    "-p", "android", "--no-daemon",
                    ":app:testDebugUnitTest", ":app:assembleDebug",
                ],
                "cwd": ".",
                "timeout": 2100,
            },
        ],
    },
}


def build_environment() -> dict[str, str]:
    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    paths = [str(ROOT / "backend"), str(ROOT / "desktop")]
    if existing:
        paths.append(existing)
    env["PYTHONPATH"] = os.pathsep.join(paths)
    env.setdefault("PYTHONUNBUFFERED", "1")
    return env


def _validate_step_config(step: dict[str, Any]) -> tuple[list[str], Path, int]:
    if not isinstance(step, dict):
        raise ValueError("SelfTest step configuration must be an object")
    name = step.get("name")
    command = step.get("command")
    cwd_value = step.get("cwd")
    timeout = step.get("timeout")
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        raise ValueError("SelfTest step name is invalid")
    if not isinstance(command, list) or not command or len(command) > 64:
        raise ValueError("SelfTest command must be a non-empty argument list of at most 64 items")
    if any(
        not isinstance(argument, str) or not argument or len(argument) > 500
        or any(ord(character) < 32 or ord(character) == 127 for character in argument)
        for argument in command
    ):
        raise ValueError("SelfTest command arguments must be bounded plain strings")
    if not isinstance(cwd_value, str) or not cwd_value:
        raise ValueError("SelfTest working directory is invalid")
    cwd = (ROOT / cwd_value).resolve()
    try:
        cwd.relative_to(ROOT.resolve())
    except ValueError as exc:
        raise ValueError("SelfTest working directory must remain inside the repository") from exc
    if not cwd.is_dir():
        raise ValueError("SelfTest working directory does not exist")
    if type(timeout) is not int or not 1 <= timeout <= 3600:
        raise ValueError("SelfTest timeout must be an integer between 1 and 3600 seconds")
    return list(command), cwd, timeout


def _terminate_process_tree(process: subprocess.Popen[Any]) -> None:
    """Stop the complete process group/tree after a profile timeout."""
    def kill_root_if_needed() -> None:
        try:
            process.kill()
        except OSError:
            # The process may have exited between timeout detection and cleanup.
            pass

    if os.name == "nt":
        try:
            stopped = subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=10, shell=False,
            )
            if stopped.returncode != 0:
                kill_root_if_needed()
        except (OSError, subprocess.SubprocessError):
            kill_root_if_needed()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            kill_root_if_needed()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        kill_root_if_needed()
        process.wait()


def run_step(step: dict[str, Any], env: dict[str, str]) -> dict[str, Any]:
    started_at = datetime.now(timezone.utc).isoformat()
    started = time.monotonic()
    try:
        command, cwd, timeout = _validate_step_config(step)
        step_name = step["name"]
    except (TypeError, ValueError) as exc:
        result = {
            "name": step.get("name") if isinstance(step, dict) and isinstance(step.get("name"), str) else "invalid-step",
            "command_label": "invalid-step",
            "command": [],
            "working_directory": ".",
            "started_at": started_at,
            "status": "BLOCKED",
            "exit_code": None,
            "duration_seconds": round(time.monotonic() - started, 3),
            "error": str(exc)[:500],
            "failure_code": "INVALID_TEST_CONFIGURATION",
            "output_summary": "Blocked: SelfTest configuration failed validation.",
            "finished_at": datetime.now(timezone.utc).isoformat(),
        }
        return result

    result: dict[str, Any] = {
        "name": step_name,
        "command_label": step_name,
        "command": command,
        "working_directory": str(cwd.relative_to(ROOT)),
        "started_at": started_at,
        "status": "FAIL",
        "exit_code": None,
        "duration_seconds": None,
        "error": None,
        "failure_code": None,
        "output_summary": "Detailed stdout/stderr is intentionally not stored in evidence.",
    }
    process: subprocess.Popen[Any] | None = None
    try:
        launch_options: dict[str, Any] = {}
        if os.name == "nt":
            launch_options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            launch_options["start_new_session"] = True
        process = subprocess.Popen(
            command, cwd=cwd, env=env, shell=False, **launch_options
        )
        return_code = process.wait(timeout=timeout)
        result["exit_code"] = return_code
        result["status"] = "PASS" if return_code == 0 else "FAIL"
        if return_code == 0:
            result["output_summary"] = "Command completed successfully."
        else:
            result["failure_code"] = "NONZERO_EXIT"
            result["error"] = f"Test process exited with code {return_code}."
            result["output_summary"] = "Non-zero exit code; inspect live console or CI logs."
    except FileNotFoundError:
        result["status"] = "BLOCKED"
        result["failure_code"] = "MISSING_EXECUTABLE"
        result["error"] = f"Required executable is unavailable: {command[0]}"
        result["output_summary"] = "Blocked: required executable is missing."
    except subprocess.TimeoutExpired:
        if process is not None:
            _terminate_process_tree(process)
        result["status"] = "BLOCKED"
        result["failure_code"] = "TIMEOUT"
        result["error"] = f"Timed out after {timeout} seconds."
        result["output_summary"] = "Blocked: timeout reached; the complete test process tree was terminated."
    except OSError as exc:
        result["status"] = "BLOCKED"
        result["failure_code"] = "PROCESS_START_ERROR"
        result["error"] = f"Could not start test process: {type(exc).__name__}"
        result["output_summary"] = "Blocked before the test process could start."
    result["duration_seconds"] = round(time.monotonic() - started, 3)
    result["finished_at"] = datetime.now(timezone.utc).isoformat()
    return result


def run_profile(name: str) -> dict[str, Any]:
    if name not in PROFILES:
        raise ValueError(f"Unknown profile: {name}")
    profile = PROFILES[name]
    env = build_environment()
    steps = [run_step(step, env) for step in profile["steps"]]
    statuses = {step["status"] for step in steps}
    if statuses == {"PASS"}:
        status = "PASS"
    elif "FAIL" in statuses:
        status = "FAIL"
    else:
        status = "BLOCKED"
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": make_run_id(),
        "product": "CHERRY AI",
        "profile": name,
        "description": profile["description"],
        "status": status,
        "environment": environment_metadata(ROOT),
        "started_at": steps[0].get("started_at", datetime.now(timezone.utc).isoformat()) if steps else datetime.now(timezone.utc).isoformat(),
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "steps": steps,
        "limitations": [
            "PASS means only that the listed command completed successfully.",
            "A software build does not prove real-world microphone, speaker, camera, phone-call or LAN behavior.",
            "Hardware and provider tests must be run explicitly in their dedicated environments.",
        ],
    }


def resolve_report_destination(destination: Path) -> Path:
    """Confine CLI evidence writes to the ignored repository artifact directory."""
    root = ROOT.resolve()
    reports_root = root / "artifacts" / "selftest"
    resolved_reports_root = reports_root.resolve()
    if ((root / "artifacts").is_symlink() or reports_root.is_symlink()
            or not resolved_reports_root.is_relative_to(root)):
        raise ValueError("SelfTest report directory must remain inside the repository")
    candidate = Path(destination).expanduser()
    if not candidate.is_absolute():
        candidate = root / candidate
    resolved = candidate.resolve()
    if resolved == resolved_reports_root or resolved.suffix.lower() != ".json":
        raise ValueError("SelfTest reports must be JSON files inside artifacts/selftest")
    try:
        resolved.relative_to(resolved_reports_root)
    except ValueError as exc:
        raise ValueError("SelfTest report path must stay inside artifacts/selftest") from exc
    return resolved


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True, choices=sorted(PROFILES))
    parser.add_argument("--report", type=Path, help="Optional JSON report destination.")
    args = parser.parse_args()

    report = run_profile(args.profile)
    rendered = json.dumps(report, indent=2)
    if args.report:
        try:
            destination = resolve_report_destination(args.report)
        except ValueError as exc:
            parser.error(str(exc))
        destination = write_report_atomic(report, destination)
        print(f"Report written to {destination}")
    print(rendered)
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
