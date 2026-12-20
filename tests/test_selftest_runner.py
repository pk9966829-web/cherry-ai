import pytest
from scripts.selftest import PROFILES, build_environment, run_profile


def test_selftest_cli_can_start_as_a_direct_script_without_pythonpath():
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    result = subprocess.run(
        [sys.executable, str(root / "scripts" / "selftest.py"), "--help"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "--profile" in result.stdout

def test_selftest_profiles_are_named_and_allowlisted():
    assert {"backend", "desktop", "desktop-safety", "voice", "calls", "agents", "browser", "memory", "connectors", "security", "pairing", "models", "frontend", "android", "android-instrumentation", "android-device", "android-companion", "e2e", "integration", "full"} <= set(PROFILES)
    for profile in PROFILES.values():
        for step in profile["steps"]:
            assert isinstance(step["command"], list)
            assert step["command"]
            assert step.get("cwd") in {".", "screen ai"}
            assert step["timeout"] > 0
            assert "shell" not in step


def test_selftest_environment_adds_project_import_paths():
    env = build_environment()
    assert str(__import__("pathlib").Path(__file__).resolve().parents[1] / "backend") in env["PYTHONPATH"]
    assert str(__import__("pathlib").Path(__file__).resolve().parents[1] / "desktop") in env["PYTHONPATH"]


def test_unknown_profile_is_rejected_without_execution():
    import pytest

    with pytest.raises(ValueError, match="Unknown profile"):
        run_profile("run-any-shell-command")


def test_focused_pytest_profiles_reference_existing_test_files():
    from pathlib import Path
    from scripts.selftest import ROOT

    for name, profile in PROFILES.items():
        for step in profile["steps"]:
            command = step["command"]
            if "-m" not in command or "pytest" not in command:
                continue
            assert "-q" in command, f"{name}/{step['name']}: pytest step must be quiet and deterministic"
            for argument in command[command.index("-q") + 1:]:
                if argument.endswith(".py") or "/" in argument:
                    target = ROOT / argument
                    assert target.is_file() or target.is_dir(), (
                        f"{name}/{step['name']}: missing pytest target {argument}"
                    )


def test_capability_inventory_covers_every_profile_and_manual_check():
    import json
    from scripts.selftest import ROOT, PROFILES

    inventory_path = ROOT / "screen ai" / "public" / "capability-inventory.json"
    inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
    assert inventory["product"] == "CHERRY AI"
    assert inventory["policy"]["pass_requires_execution_evidence"] is True
    assert inventory["policy"]["hardware_tests_never_inferred_from_builds"] is True

    covered_profiles = {
        profile
        for capability in inventory["capabilities"]
        for profile in capability["profiles"]
    }
    assert covered_profiles == set(PROFILES)

    capabilities = inventory["capabilities"]
    hardware_suites = inventory["hardware_suites"]
    capability_ids = [item["id"] for item in capabilities]
    hardware_ids = [item["id"] for item in hardware_suites]
    assert capabilities and hardware_suites
    assert len(capability_ids) == len(set(capability_ids))
    assert len(hardware_ids) == len(set(hardware_ids))

    for capability in capabilities:
        for field in ("id", "name", "evidence"):
            assert isinstance(capability.get(field), str) and capability[field].strip(), (
                f"capability {capability.get('id', '<unknown>')} has no {field}"
            )
        profiles = capability.get("profiles")
        assert isinstance(profiles, list) and profiles
        assert len(profiles) == len(set(profiles)), f"{capability['id']} repeats a profile"
        assert isinstance(capability.get("manual_required"), list) and capability["manual_required"], (
            f"{capability['id']} must state its remaining manual acceptance"
        )

    for suite in hardware_suites:
        for field in ("id", "area", "requirement"):
            assert isinstance(suite.get(field), str) and suite[field].strip(), (
                f"hardware suite {suite.get('id', '<unknown>')} has no {field}"
            )
        assert suite.get("status") == "MANUAL REQUIRED", (
            f"hardware suite {suite['id']} cannot be inferred from hosted CI"
        )


def test_full_profile_declares_its_actual_automated_coverage():
    from scripts.selftest import PROFILES

    steps = {step["name"]: step["command"] for step in PROFILES["full"]["steps"]}
    assert {
        "backend-and-root-tests",
        "desktop-python-tests",
        "telephony-and-call-followup-tests",
        "agent-end-to-end-acceptance",
        "frontend-production-build",
        "android-companion-contract-tests",
        "android-unit-tests-and-apk",
    } == set(steps)
    assert steps["backend-and-root-tests"][-2:] == ["tests", "backend/tests"]
    assert steps["desktop-python-tests"][-1] == "desktop/tests"
    assert steps["frontend-production-build"][-2:] == ["run", "build"]
    assert ":app:testDebugUnitTest" in steps["android-unit-tests-and-apk"]
    assert ":app:assembleDebug" in steps["android-unit-tests-and-apk"]
    assert ":app:connectedDebugAndroidTest" not in steps["android-unit-tests-and-apk"]
    import json
    from pathlib import Path
    from scripts.selftest import ROOT

    inventory = json.loads(
        (ROOT / "screen ai" / "public" / "capability-inventory.json").read_text(encoding="utf-8")
    )
    full_regression = next(item for item in inventory["capabilities"] if item["id"] == "full-regression")
    assert full_regression["evidence"] == (
        "backend-and-root-pytest-desktop-pytest-call-and-e2e-acceptance-"
        "frontend-production-build-android-companion-contracts-and-android-unit-build"
    )
    assert "all-configured-automated-profiles" not in full_regression["evidence"]


def test_evidence_report_is_versioned_validated_and_written_atomically(tmp_path):
    import json
    from scripts.selftest_evidence import SCHEMA_VERSION, validate_report, write_report_atomic

    report = {
        "schema_version": SCHEMA_VERSION,
        "run_id": "selftest-test-123",
        "product": "CHERRY AI",
        "profile": "backend",
        "status": "PASS",
        "steps": [{"name": "unit-tests", "status": "PASS"}],
    }
    target = write_report_atomic(report, tmp_path / "nested" / "run.json")
    assert json.loads(target.read_text(encoding="utf-8")) == report
    assert not list(target.parent.glob("*.tmp"))
    validate_report(report)


def test_evidence_rejects_invalid_status_and_schema():
    import pytest
    from scripts.selftest_evidence import validate_report

    base = {
        "schema_version": 2, "run_id": "r1", "product": "CHERRY AI",
        "status": "PASS", "steps": [{"name": "check", "status": "PASS"}],
    }
    with pytest.raises(ValueError, match="status"):
        validate_report({**base, "status": "MAYBE"})
    with pytest.raises(ValueError, match="schema"):
        validate_report({**base, "schema_version": 99})


def test_environment_metadata_never_exposes_environment_variables(tmp_path, monkeypatch):
    from scripts.selftest_evidence import environment_metadata

    monkeypatch.setenv("CHERRY_TEST_SECRET", "must-not-appear")
    metadata = environment_metadata(tmp_path)
    assert "CHERRY_TEST_SECRET" not in str(metadata)
    assert "must-not-appear" not in str(metadata)
    assert metadata["python_version"]


def test_run_profile_emits_unique_versioned_evidence(monkeypatch):
    from scripts import selftest
    from scripts.selftest_evidence import SCHEMA_VERSION

    monkeypatch.setattr(selftest, "run_step", lambda step, env: {
        "name": step["name"], "status": "PASS", "exit_code": 0,
        "started_at": "2026-12-18T00:00:00+00:00", "duration_seconds": 0.01,
    })
    first = selftest.run_profile("backend")
    second = selftest.run_profile("backend")
    assert first["schema_version"] == SCHEMA_VERSION
    assert first["status"] == "PASS"
    assert first["run_id"] != second["run_id"]
    assert first["environment"]["python_version"]


def test_run_step_classifies_missing_executable_as_blocked(monkeypatch):
    import subprocess
    from scripts.selftest import run_step

    def missing(*args, **kwargs):
        raise FileNotFoundError("not installed")

    monkeypatch.setattr(subprocess, "Popen", missing)
    result = run_step({
        "name": "missing-tool", "command": ["not-a-real-tool"],
        "cwd": ".", "timeout": 1,
    }, {})
    assert result["status"] == "BLOCKED"
    assert result["failure_code"] == "MISSING_EXECUTABLE"
    assert result["exit_code"] is None
    assert "missing" in result["output_summary"].lower()


def test_voice_hardware_rms_and_microphone_opt_in(monkeypatch):
    import sys
    import types
    import pytest
    from scripts.voice_hardware_selftest import check_microphone, rms_level

    assert rms_level([0.0, 0.0]) == 0.0
    assert rms_level([]) == 0.0

    class FakeArray(list):
        def reshape(self, *_args):
            return self
    fake_numpy = types.SimpleNamespace(
        asarray=lambda value: FakeArray(value),
    )
    class FakeSoundDevice:
        def rec(self, *args, **kwargs):
            return [0.1, -0.1, 0.1, -0.1]
        def wait(self):
            pass

    monkeypatch.setitem(sys.modules, "numpy", fake_numpy)
    result = check_microphone(FakeSoundDevice(), 1)
    assert result["status"] == "PASS"
    assert result["audio_saved"] is False
    with pytest.raises(ValueError):
        check_microphone(FakeSoundDevice(), 8)


def test_voice_hardware_script_requires_explicit_permission():
    from scripts.voice_hardware_selftest import main

    with pytest.raises(SystemExit) as exc:
        main([])
    assert exc.value.code == 2


def test_voice_hardware_evidence_keeps_speaker_manual_and_writes_report(tmp_path, monkeypatch):
    import json
    from scripts import voice_hardware_selftest as voice

    monkeypatch.setattr(voice, "load_audio_backend", lambda: object())
    monkeypatch.setattr(voice, "check_speaker", lambda *_args: {
        "status": "MANUAL REQUIRED",
        "tone_hz": 440,
        "duration_seconds": 1,
        "amplitude": 0.08,
        "audio_saved": False,
        "failure_code": "MANUAL_CONFIRMATION_REQUIRED",
        "note": "Human confirmation required.",
    })
    report_path = tmp_path / "voice.json"
    assert voice.main(["--allow-speaker", "--seconds", "1", "--report", str(report_path)]) == 0
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["profile"] == "voice-hardware"
    assert report["status"] == "MANUAL REQUIRED"
    assert report["steps"][0]["failure_code"] == "MANUAL_CONFIRMATION_REQUIRED"
    assert "audio_saved" not in report["limitations"]
    assert "device names" in report["limitations"][-1].lower()


def test_voice_hardware_failure_codes_are_stable():
    from scripts.voice_hardware_selftest import failure_code_for

    assert failure_code_for(RuntimeError("Optional audio dependency missing")) == "AUDIO_BACKEND_MISSING"
    assert failure_code_for(PermissionError("denied")) == "MICROPHONE_PERMISSION_OR_DEVICE"
    assert failure_code_for(OSError("device unavailable")) == "MICROPHONE_PERMISSION_OR_DEVICE"
    assert failure_code_for(ValueError("bad duration")) == "INVALID_TEST_CONFIGURATION"


def test_voice_hardware_microphone_low_level_has_failure_code(monkeypatch):
    import sys
    import types
    from scripts.voice_hardware_selftest import check_microphone

    class FakeArray(list):
        def reshape(self, *_args):
            return self

    monkeypatch.setitem(sys.modules, "numpy", types.SimpleNamespace(asarray=lambda value: FakeArray(value)))

    class SilentSoundDevice:
        def rec(self, *args, **kwargs):
            return [0.0, 0.0, 0.0, 0.0]

        def wait(self):
            pass

    result = check_microphone(SilentSoundDevice(), 1)
    assert result["status"] == "FAIL"
    assert result["failure_code"] == "LOW_INPUT_LEVEL"
    assert result["audio_saved"] is False


def test_run_step_classifies_timeout_and_nonzero_exit(monkeypatch):
    import subprocess
    from scripts import selftest

    step = {"name": "sample", "command": ["pytest"], "cwd": ".", "timeout": 2}

    class TimedOutProcess:
        pid = 4321
        def __init__(self):
            self.wait_calls = 0
            self.killed = False
        def wait(self, timeout=None):
            self.wait_calls += 1
            if self.wait_calls == 1:
                raise subprocess.TimeoutExpired("pytest", timeout)
            return -9
        def kill(self):
            self.killed = True

    timed_process = TimedOutProcess()
    monkeypatch.setattr(selftest.subprocess, "Popen", lambda *_a, **_k: timed_process)
    monkeypatch.setattr(selftest.os, "killpg", lambda *_a, **_k: None, raising=False)
    timed_out = selftest.run_step(step, {})
    assert timed_out["status"] == "BLOCKED"
    assert timed_out["failure_code"] == "TIMEOUT"
    assert timed_process.wait_calls == 2
    assert "process tree" in timed_out["output_summary"]

    class FailedProcess:
        pid = 4322
        def wait(self, timeout=None):
            return 7
        def kill(self):
            raise AssertionError("A completed process must not be killed")

    monkeypatch.setattr(selftest.subprocess, "Popen", lambda *_a, **_k: FailedProcess())
    failed = selftest.run_step(step, {})
    assert failed["status"] == "FAIL"
    assert failed["failure_code"] == "NONZERO_EXIT"
    assert "7" in failed["error"]


def test_run_step_rejects_unsafe_or_unbounded_configuration_without_launch(monkeypatch):
    from scripts import selftest

    def unexpected_launch(*_args, **_kwargs):
        raise AssertionError("Invalid profile configuration must not launch a process")

    monkeypatch.setattr(selftest.subprocess, "Popen", unexpected_launch)
    outside_repo = selftest.run_step({
        "name": "escape", "command": ["pytest"], "cwd": "../", "timeout": 10,
    }, {})
    excessive_timeout = selftest.run_step({
        "name": "too-long", "command": ["pytest"], "cwd": ".", "timeout": 3601,
    }, {})
    invalid_argument = selftest.run_step({
        "name": "control-char", "command": ["pytest\n--help"], "cwd": ".", "timeout": 10,
    }, {})
    for result in (outside_repo, excessive_timeout, invalid_argument):
        assert result["status"] == "BLOCKED"
        assert result["failure_code"] == "INVALID_TEST_CONFIGURATION"


def test_evidence_rejects_unknown_failure_code():
    import pytest
    from scripts.selftest_evidence import validate_report

    report = {
        "schema_version": 2, "run_id": "r2", "product": "CHERRY AI",
        "profile": "backend", "status": "FAIL",
        "steps": [{"name": "check", "status": "FAIL", "failure_code": "EXECUTE_ANYTHING"}],
    }
    with pytest.raises(ValueError, match="failure_code"):
        validate_report(report)


def test_evidence_rejects_invalid_duration_values():
    import pytest
    from scripts.selftest_evidence import validate_report

    base = {
        "schema_version": 2, "run_id": "r-duration", "product": "CHERRY AI",
        "profile": "backend", "status": "PASS",
        "steps": [{"name": "check", "status": "PASS"}],
    }
    for invalid in (-0.1, float("nan"), float("inf"), True, "0.2", []):
        report = {
            **base,
            "steps": [{"name": "check", "status": "PASS", "duration_seconds": invalid}],
        }
        with pytest.raises(ValueError, match="duration_seconds"):
            validate_report(report)

    validate_report({
        **base,
        "steps": [{"name": "check", "status": "PASS", "duration_seconds": 0}],
    })

def test_selftest_dashboard_documents_failure_diagnosis():
    from scripts.selftest import ROOT

    dashboard = (ROOT / "screen ai" / "selftest.html").read_text(encoding="utf-8")
    for code in (
        "MISSING_EXECUTABLE", "TIMEOUT", "NONZERO_EXIT", "PROCESS_START_ERROR",
        "AUDIO_BACKEND_MISSING", "MICROPHONE_PERMISSION_OR_DEVICE",
        "LOW_INPUT_LEVEL", "MANUAL_CONFIRMATION_REQUIRED",
    ):
        assert code in dashboard
    assert "Codes never trigger automatic repairs." in dashboard


def test_selftest_dashboard_exposes_end_to_end_acceptance_profile():
    from scripts.selftest import ROOT

    dashboard = (ROOT / "screen ai" / "selftest.html").read_text(encoding="utf-8")
    assert "--profile e2e" in dashboard
    assert "inert synthetic adapters only" in dashboard
    assert "never sends email" in dashboard


def test_android_adb_probe_requires_one_authorized_device(monkeypatch):
    import subprocess
    from scripts import android_adb_probe

    class Completed:
        returncode = 0
        stdout = "List of devices attached\nZX1G22 device product:test model:test\n"
        stderr = ""

    monkeypatch.setattr(android_adb_probe.shutil, "which", lambda _name: "adb")
    monkeypatch.setattr(android_adb_probe.subprocess, "run", lambda *_a, **_k: Completed())
    result = android_adb_probe.probe_adb()
    assert result["status"] == "PASS"
    assert result["device_count"] == 1
    assert result["authorized_device_count"] == 1
    assert result["device_serials_recorded"] is False


def test_android_adb_probe_blocks_when_no_device_is_connected(monkeypatch):
    from scripts import android_adb_probe

    class Completed:
        returncode = 0
        stdout = "List of devices attached\n"
        stderr = ""

    monkeypatch.setattr(android_adb_probe.shutil, "which", lambda _name: "adb")
    monkeypatch.setattr(android_adb_probe.subprocess, "run", lambda *_a, **_k: Completed())
    result = android_adb_probe.probe_adb()
    assert result["status"] == "BLOCKED"
    assert result["failure_code"] == "DEVICE_NOT_CONNECTED"


def test_android_adb_probe_blocks_unauthorized_and_ambiguous_targets(monkeypatch):
    from scripts import android_adb_probe

    class Unauthorized:
        returncode = 0
        stdout = "List of devices attached\nZX1G unauthorized usb:1\n"
        stderr = ""

    class Multiple:
        returncode = 0
        stdout = "List of devices attached\nZX1G device\nemulator-5554 device\n"
        stderr = ""

    monkeypatch.setattr(android_adb_probe.shutil, "which", lambda _name: "adb")
    monkeypatch.setattr(android_adb_probe.subprocess, "run", lambda *_a, **_k: Unauthorized())
    assert android_adb_probe.probe_adb()["failure_code"] == "DEVICE_NOT_AUTHORIZED"
    monkeypatch.setattr(android_adb_probe.subprocess, "run", lambda *_a, **_k: Multiple())
    assert android_adb_probe.probe_adb()["failure_code"] == "AMBIGUOUS_DEVICE_TARGET"


def test_android_adb_probe_missing_executable_is_blocked(monkeypatch):
    from scripts import android_adb_probe

    monkeypatch.setattr(android_adb_probe.shutil, "which", lambda _name: None)
    result = android_adb_probe.probe_adb()
    assert result["status"] == "BLOCKED"
    assert result["failure_code"] == "MISSING_EXECUTABLE"


def test_android_adb_probe_blocks_offline_and_no_permission_targets(monkeypatch):
    from scripts import android_adb_probe

    class Offline:
        returncode = 0
        stdout = "List of devices attached\nZX1G offline transport_id:1\n"
        stderr = ""

    class NoPermissions:
        returncode = 0
        stdout = "List of devices attached\n???????????? no permissions (user in plugdev group; are your udev rules wrong?)\n"
        stderr = ""

    monkeypatch.setattr(android_adb_probe.shutil, "which", lambda _name: "adb")
    monkeypatch.setattr(android_adb_probe.subprocess, "run", lambda *_a, **_k: Offline())
    offline = android_adb_probe.probe_adb()
    assert offline["status"] == "BLOCKED"
    assert offline["failure_code"] == "DEVICE_NOT_AUTHORIZED"

    monkeypatch.setattr(android_adb_probe.subprocess, "run", lambda *_a, **_k: NoPermissions())
    no_permissions = android_adb_probe.probe_adb()
    assert no_permissions["status"] == "BLOCKED"
    assert no_permissions["failure_code"] == "DEVICE_NOT_AUTHORIZED"


def test_android_adb_probe_timeout_and_process_start_errors(monkeypatch):
    import subprocess
    from scripts import android_adb_probe

    monkeypatch.setattr(android_adb_probe.shutil, "which", lambda _name: "adb")
    def timeout(*_args, **_kwargs):
        raise subprocess.TimeoutExpired("adb", 15)
    monkeypatch.setattr(android_adb_probe.subprocess, "run", timeout)
    assert android_adb_probe.probe_adb()["failure_code"] == "TIMEOUT"

    def cannot_start(*_args, **_kwargs):
        raise OSError("cannot start")
    monkeypatch.setattr(android_adb_probe.subprocess, "run", cannot_start)
    assert android_adb_probe.probe_adb()["failure_code"] == "PROCESS_START_ERROR"

def test_evidence_rejects_boolean_schema_version():
    import pytest
    from scripts.selftest_evidence import validate_report

    report = {
        "schema_version": True, "run_id": "r-bool", "product": "CHERRY AI",
        "status": "PASS", "steps": [{"name": "check", "status": "PASS"}],
    }
    with pytest.raises(ValueError, match="schema"):
        validate_report(report)


def test_evidence_rejects_unhashable_status_and_failure_code():
    import pytest
    from scripts.selftest_evidence import validate_report

    base = {
        "schema_version": 2, "run_id": "r-invalid", "product": "CHERRY AI", "profile": "backend",
        "status": "PASS", "steps": [{"name": "check", "status": "PASS"}],
    }
    with pytest.raises(ValueError, match="status"):
        validate_report({**base, "status": []})
    with pytest.raises(ValueError, match="failure_code"):
        validate_report({
            **base,
            "steps": [{"name": "check", "status": "FAIL", "failure_code": []}],
        })


def test_evidence_rejects_non_object_report_and_step():
    import pytest
    from scripts.selftest_evidence import validate_report

    with pytest.raises(ValueError, match="object"):
        validate_report([])
    with pytest.raises(ValueError, match="object"):
        validate_report({
            "schema_version": 2, "run_id": "r-step", "product": "CHERRY AI", "profile": "backend",
            "status": "PASS", "steps": [[]],
        })

def test_evidence_rejects_empty_steps_and_inconsistent_pass(tmp_path):
    import pytest
    from scripts.selftest_evidence import validate_report

    base = {
        "schema_version": 2, "run_id": "r-inconsistent", "product": "CHERRY AI",
        "profile": "backend", "status": "PASS",
        "steps": [{"name": "unit-tests", "status": "PASS"}],
    }
    with pytest.raises(ValueError, match="non-empty"):
        validate_report({**base, "steps": []})
    with pytest.raises(ValueError, match="every evidence step"):
        validate_report({
            **base,
            "steps": [
                {"name": "unit-tests", "status": "PASS"},
                {"name": "desktop-tests", "status": "BLOCKED"},
            ],
        })


def test_evidence_rejects_duplicate_step_names_and_false_fail_status():
    import pytest
    from scripts.selftest_evidence import validate_report

    base = {
        "schema_version": 2, "run_id": "r-duplicate", "product": "CHERRY AI",
        "profile": "backend", "status": "PASS",
        "steps": [
            {"name": "unit-tests", "status": "PASS"},
            {"name": "unit-tests", "status": "PASS"},
        ],
    }
    with pytest.raises(ValueError, match="unique"):
        validate_report(base)
    with pytest.raises(ValueError, match="failed evidence step"):
        validate_report({
            **base, "status": "FAIL",
            "steps": [{"name": "unit-tests", "status": "PASS"}],
        })


def test_android_device_profile_runs_only_the_non_invasive_probe():
    from scripts.selftest import PROFILES

    steps = PROFILES["android-device"]["steps"]
    assert len(steps) == 1
    command = steps[0]["command"]
    assert command[1:3] == ["scripts/android_adb_probe.py", "--report"]
    assert "devices" not in command
    assert steps[0]["timeout"] == 30


def test_selftest_dashboard_can_import_and_validate_local_evidence():
    from scripts.selftest import ROOT, PROFILES

    dashboard = (ROOT / "screen ai" / "selftest.html").read_text(encoding="utf-8")
    assert 'id="evidence-file"' in dashboard
    assert "file.text()" in dashboard
    assert "validateEvidence(report)" in dashboard
    assert "report.schema_version !== 2" in dashboard
    assert 'new Set(["PASS","FAIL","BLOCKED","NOT RUN","MANUAL REQUIRED"])' in dashboard
    assert "allowedEvidenceFailureCodes.has(step.failure_code)" in dashboard
    assert "Number.isFinite(step.duration_seconds)" in dashboard
    assert "replaceChildren(table)" in dashboard
    assert "is not uploaded" in dashboard
    for profile in PROFILES:
        assert f"--report artifacts/selftest/{profile}.json" in dashboard


def test_selftest_dashboard_does_not_render_imported_report_fields_as_html():
    from scripts.selftest import ROOT

    dashboard = (ROOT / "screen ai" / "selftest.html").read_text(encoding="utf-8")
    assert "textContent = step.name" in dashboard
    assert 'failure.textContent = typeof step.failure_code === "string" ? step.failure_code : "—"' in dashboard
    assert "innerHTML" not in dashboard

def test_selftest_dashboard_commands_match_real_profiles_and_unique_reports():
    import re
    from scripts.selftest import ROOT, PROFILES

    dashboard = (ROOT / "screen ai" / "selftest.html").read_text(encoding="utf-8")
    commands = re.findall(
        r'<code class="cmd">(py -3\.12 scripts/selftest\.py --profile ([a-z-]+) --report ([^<]+))</code>',
        dashboard,
    )
    assert commands, "dashboard should expose runnable profile commands"
    report_paths = []
    for command, profile, report_path in commands:
        assert profile in PROFILES, f"dashboard references unknown profile: {profile}"
        assert report_path.startswith("artifacts/selftest/")
        assert report_path.endswith(".json")
        assert f'data-copy="{command}"' in dashboard
        report_paths.append(report_path)
    assert len(report_paths) == len(set(report_paths)), "each dashboard profile must write a distinct report"




def test_selftest_report_destination_is_confined_to_repository_artifacts(tmp_path, monkeypatch):
    from scripts import selftest

    monkeypatch.setattr(selftest, "ROOT", tmp_path)
    report_root = tmp_path / "artifacts" / "selftest"
    report_root.mkdir(parents=True)

    assert selftest.resolve_report_destination("artifacts/selftest/backend.json") == (
        report_root / "backend.json"
    )
    assert selftest.resolve_report_destination(report_root / "voice.json") == (
        report_root / "voice.json"
    )
    with pytest.raises(ValueError, match="inside artifacts/selftest"):
        selftest.resolve_report_destination("../outside.json")
    with pytest.raises(ValueError, match="JSON files"):
        selftest.resolve_report_destination("artifacts/selftest/README.md")


def test_selftest_report_destination_rejects_symlink_escape(tmp_path, monkeypatch):
    from scripts import selftest

    monkeypatch.setattr(selftest, "ROOT", tmp_path)
    report_root = tmp_path / "artifacts" / "selftest"
    report_root.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    link = report_root / "external"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Directory symlinks are unavailable on this platform")

    with pytest.raises(ValueError, match="inside artifacts/selftest"):
        selftest.resolve_report_destination("artifacts/selftest/external/report.json")


def test_selftest_report_destination_rejects_report_root_symlink_escape(tmp_path, monkeypatch):
    from scripts import selftest

    monkeypatch.setattr(selftest, "ROOT", tmp_path)
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (artifacts / "selftest").symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match="inside the repository"):
        selftest.resolve_report_destination("artifacts/selftest/report.json")


def test_evidence_rejects_oversized_step_lists_and_environment_leaks():
    from scripts.selftest_evidence import validate_report
    base = {
        "schema_version": 2, "run_id": "r-bounds", "product": "CHERRY AI", "profile": "backend",
        "status": "PASS", "steps": [{"name": "check", "status": "PASS"}],
    }
    with pytest.raises(ValueError, match="at most 100"):
        validate_report({**base, "steps": [{"name": f"step-{i}", "status": "PASS"} for i in range(101)]})
    with pytest.raises(ValueError, match="sensitive"):
        validate_report({**base, "environment": {"platform": "safe", "api_key": "secret"}})


def test_evidence_rejects_invalid_commit_sha_and_timestamp_order():
    from scripts.selftest_evidence import validate_report
    base = {
        "schema_version": 2, "run_id": "r-time", "product": "CHERRY AI", "profile": "backend",
        "status": "PASS", "steps": [{"name": "check", "status": "PASS"}],
    }
    with pytest.raises(ValueError, match="Git SHA"):
        validate_report({**base, "environment": {"commit_sha": "not-a-sha"}})
    with pytest.raises(ValueError, match="finished_at cannot precede"):
        validate_report({
            **base, "started_at": "2026-12-19T02:00:00+00:00",
            "finished_at": "2026-12-19T01:00:00+00:00",
        })


def test_evidence_rejects_status_exit_code_and_failure_code_conflicts():
    from scripts.selftest_evidence import validate_report
    base = {
        "schema_version": 2, "run_id": "r-exit", "product": "CHERRY AI", "profile": "backend",
        "status": "PASS", "steps": [{"name": "check", "status": "PASS", "exit_code": 1}],
    }
    with pytest.raises(ValueError, match="conflicts"):
        validate_report(base)
    with pytest.raises(ValueError, match="NONZERO_EXIT requires"):
        validate_report({
            **base, "status": "FAIL",
            "steps": [{"name": "check", "status": "BLOCKED", "failure_code": "NONZERO_EXIT"}],
        })


def test_evidence_rejects_unbounded_or_timezone_naive_timestamps():
    from scripts.selftest_evidence import validate_report
    base = {
        "schema_version": 2, "run_id": "r-timestamp", "product": "CHERRY AI", "profile": "backend",
        "status": "PASS", "steps": [{"name": "check", "status": "PASS"}],
    }
    with pytest.raises(ValueError, match="include a timezone"):
        validate_report({**base, "started_at": "2026-12-19T01:00:00", "finished_at": "2026-12-19T02:00:00+00:00"})


def test_evidence_rejects_invalid_step_timing_and_oversized_text():
    from scripts.selftest_evidence import validate_report
    base = {
        "schema_version": 2, "run_id": "r-step-time", "product": "CHERRY AI", "profile": "backend",
        "status": "PASS", "steps": [{
            "name": "check", "status": "PASS",
            "started_at": "2026-12-19T02:00:00+00:00", "finished_at": "2026-12-19T01:00:00+00:00",
        }],
    }
    with pytest.raises(ValueError, match="finished_at cannot precede"):
        validate_report(base)
    with pytest.raises(ValueError, match="bounded string"):
        validate_report({
            **base, "steps": [{"name": "check", "status": "PASS", "error": "x" * 2001}],
        })



def test_evidence_rejects_malformed_command_and_unbounded_metadata():
    import pytest
    from scripts.selftest_evidence import validate_report

    base = {
        "schema_version": 2, "run_id": "r-command", "product": "CHERRY AI",
        "profile": "backend", "status": "PASS",
        "steps": [{"name": "check", "status": "PASS"}],
    }
    for command in ("pytest", [], ["pytest\n--help"], ["x" * 501], ["pytest"] * 65):
        with pytest.raises(ValueError, match="command"):
            validate_report({
                **base,
                "steps": [{"name": "check", "status": "PASS", "command": command}],
            })
    with pytest.raises(ValueError, match="description"):
        validate_report({**base, "description": "x" * 501})
    with pytest.raises(ValueError, match="limitations"):
        validate_report({**base, "limitations": ["x" * 501]})


def test_evidence_writer_rejects_reports_over_one_megabyte(tmp_path):
    import pytest
    from scripts.selftest_evidence import MAX_REPORT_BYTES, write_report_atomic

    steps = [
        {
            "name": f"step-{index:03d}", "status": "PASS",
            "command": ["x" * 500] * 64,
        }
        for index in range(100)
    ]
    report = {
        "schema_version": 2, "run_id": "r-large", "product": "CHERRY AI",
        "profile": "backend", "status": "PASS", "steps": steps,
    }
    with pytest.raises(ValueError, match="byte limit"):
        write_report_atomic(report, tmp_path / "large.json")
    assert not (tmp_path / "large.json").exists()
    assert MAX_REPORT_BYTES == 1_000_000


def test_evidence_rejects_control_characters_and_unbounded_identifiers():
    from scripts.selftest_evidence import validate_report

    base = {
        "schema_version": 2, "run_id": "run-1", "product": "CHERRY AI",
        "profile": "backend", "status": "PASS",
        "steps": [{"name": "check", "status": "PASS"}],
    }
    for field, value in (
        ("run_id", "run\nforged"), ("run_id", "x" * 101),
        ("profile", "backend\x00hidden"), ("profile", "x" * 81),
    ):
        with pytest.raises(ValueError):
            validate_report({**base, field: value})

    with pytest.raises(ValueError, match="step name"):
        validate_report({**base, "steps": [{"name": "check\x7f", "status": "PASS"}]})


def test_evidence_bounds_description_and_limitation_text():
    from scripts.selftest_evidence import validate_report

    base = {
        "schema_version": 2, "run_id": "run-2", "product": "CHERRY AI",
        "profile": "backend", "status": "PASS",
        "steps": [{"name": "check", "status": "PASS"}],
    }
    with pytest.raises(ValueError, match="description"):
        validate_report({**base, "description": "x" * 501})
    with pytest.raises(ValueError, match="limitations"):
        validate_report({**base, "limitations": ["x"] * 21})
    with pytest.raises(ValueError, match="limitations"):
        validate_report({**base, "limitations": ["bad\x00text"]})


def test_evidence_rejects_step_timestamps_outside_report_window():
    from scripts.selftest_evidence import validate_report

    base = {
        "schema_version": 2, "run_id": "run-3", "product": "CHERRY AI",
        "profile": "backend", "status": "PASS",
        "started_at": "2026-12-19T01:00:00+00:00",
        "finished_at": "2026-12-19T02:00:00+00:00",
        "steps": [{
            "name": "check", "status": "PASS",
            "started_at": "2026-12-19T00:59:59+00:00",
            "finished_at": "2026-12-19T01:30:00+00:00",
        }],
    }
    with pytest.raises(ValueError, match="within the report timeline"):
        validate_report(base)


def test_evidence_rejects_implausibly_long_step_durations():
    from scripts.selftest_evidence import validate_report

    base = {
        "schema_version": 2, "run_id": "run-4", "product": "CHERRY AI",
        "profile": "backend", "status": "PASS",
        "steps": [{"name": "check", "status": "PASS", "duration_seconds": 86400.01}],
    }
    with pytest.raises(ValueError, match="duration_seconds"):
        validate_report(base)


def test_selftest_dashboard_matches_strict_evidence_metadata_and_command_limits():
    from scripts.selftest import ROOT

    dashboard = (ROOT / "screen ai" / "selftest.html").read_text(encoding="utf-8")
    assert "report.run_id.length > 100" in dashboard
    assert "report.profile.length > 80" in dashboard
    assert "report.description" in dashboard
    assert "report.limitations" in dashboard
    assert "step.command.some(argument" in dashboard
    assert "step.duration_seconds > 86400" in dashboard
    assert "Step timestamps must fall within the report timeline" in dashboard


def test_evidence_rejects_unknown_top_level_and_step_fields():
    from scripts.selftest_evidence import validate_report

    base = {
        "schema_version": 2, "run_id": "closed-schema", "product": "CHERRY AI",
        "profile": "backend", "status": "PASS",
        "steps": [{"name": "check", "status": "PASS"}],
    }
    with pytest.raises(ValueError, match="unsupported fields"):
        validate_report({**base, "access_token": "must-not-be-accepted"})
    with pytest.raises(ValueError, match="unsupported fields"):
        validate_report({**base, "steps": [{"name": "check", "status": "PASS", "raw_stdout": "secret"}]})


def test_evidence_requires_canonical_timezone_aware_timestamps():
    from scripts.selftest_evidence import validate_report

    base = {
        "schema_version": 2, "run_id": "canonical-time", "product": "CHERRY AI",
        "profile": "backend", "status": "PASS",
        "started_at": "2026-12-19T01:00:00+00:00",
        "finished_at": "2026-12-19T01:00:01.123456Z",
        "steps": [{"name": "check", "status": "PASS"}],
    }
    validate_report(base)
    for invalid in ("2026-12-19", "2026-12-19T01:00:00"):
        with pytest.raises(ValueError, match="include a timezone"):
            validate_report({**base, "started_at": invalid})
    for invalid in ("2026-12-19T01:00:00.1234567Z", "2026-02-30T01:00:00Z", "2026-12-19T01:00:00+24:00"):
        with pytest.raises(ValueError, match="valid timezone-aware ISO-8601"):
    for invalid in ("2026-12-19", "2026-12-19T01:00:00", "2026-12-19T01:00:00.1234567Z", "2026-02-30T01:00:00Z", "2026-12-19T01:00:00+24:00"):
        with pytest.raises(ValueError, match="timezone-aware ISO-8601"):
            validate_report({**base, "started_at": invalid})


def test_evidence_rejects_control_characters_in_environment_and_step_text():
    from scripts.selftest_evidence import validate_report

    base = {
        "schema_version": 2, "run_id": "plain-text", "product": "CHERRY AI",
        "profile": "backend", "status": "PASS",
        "steps": [{"name": "check", "status": "PASS"}],
    }
    with pytest.raises(ValueError, match="environment field"):
        validate_report({**base, "environment": {"platform": "Win\x00dows"}})
    with pytest.raises(ValueError, match="bounded string"):
        validate_report({**base, "steps": [{"name": "check", "status": "PASS", "error": "bad\x7ftext"}]})


def test_evidence_nonzero_exit_failure_code_cannot_claim_zero_exit():
    from scripts.selftest_evidence import validate_report

    report = {
        "schema_version": 2, "run_id": "exit-consistency", "product": "CHERRY AI",
        "profile": "backend", "status": "FAIL",
        "steps": [{
            "name": "check", "status": "FAIL",
            "failure_code": "NONZERO_EXIT", "exit_code": 0,
        }],
    }
    with pytest.raises(ValueError, match="non-zero exit code"):
        validate_report(report)


def test_selftest_dashboard_enforces_closed_schema_and_timestamp_parity():
    from scripts.selftest import ROOT

    dashboard = (ROOT / "screen ai" / "selftest.html").read_text(encoding="utf-8")
    assert "allowedReportFields" in dashboard
    assert "allowedStepFields" in dashboard
    assert "canonical timezone-aware ISO timestamp" in dashboard
    assert "The report contains unsupported fields" in dashboard
    assert "A test step contains unsupported fields" in dashboard


def test_evidence_allows_empty_command_only_for_blocked_invalid_configuration():
    from scripts.selftest_evidence import validate_report

    blocked = {
        "schema_version": 2, "run_id": "blocked-config", "product": "CHERRY AI",
        "profile": "backend", "status": "BLOCKED",
        "steps": [{
            "name": "invalid-step", "status": "BLOCKED",
            "failure_code": "INVALID_TEST_CONFIGURATION", "command": [],
        }],
    }
    validate_report(blocked)
    invalid = {
        **blocked,
        "steps": [{"name": "invalid-step", "status": "BLOCKED", "command": []}],
    }
    with pytest.raises(ValueError, match="command"):
        validate_report(invalid)


def test_selftest_dashboard_preserves_blocked_invalid_config_evidence():
    from scripts.selftest import ROOT

    dashboard = (ROOT / "screen ai" / "selftest.html").read_text(encoding="utf-8")
    assert 'step.failure_code === "INVALID_TEST_CONFIGURATION" && step.status === "BLOCKED"' in dashboard


def test_selftest_dashboard_rejects_impossible_calendar_and_timezone_values():
    from scripts.selftest import ROOT

    dashboard = (ROOT / "screen ai" / "selftest.html").read_text(encoding="utf-8")
    assert "monthLengths" in dashboard
    assert "invalid calendar or clock value" in dashboard
    assert "invalid timezone offset" in dashboard


def test_evidence_rejects_explicit_null_for_present_timestamp_and_environment_fields():
    from scripts.selftest_evidence import validate_report

    base = {
        "schema_version": 2, "run_id": "null-fields", "product": "CHERRY AI",
        "profile": "backend", "status": "PASS",
        "steps": [{"name": "check", "status": "PASS"}],
    }
    with pytest.raises(ValueError, match="environment"):
        validate_report({**base, "environment": None})
    with pytest.raises(ValueError, match="bounded ISO-8601"):
    with pytest.raises(ValueError, match="timezone-aware ISO-8601"):
        validate_report({**base, "started_at": None, "finished_at": None})
    with pytest.raises(ValueError, match="step started_at"):
        validate_report({**base, "steps": [{
            "name": "check", "status": "PASS", "started_at": None, "finished_at": None,
        }]})
    

def test_selftest_dashboard_uses_field_presence_for_optional_timestamps():
    from scripts.selftest import ROOT

    dashboard = (ROOT / "screen ai" / "selftest.html").read_text(encoding="utf-8")
    assert 'hasOwnProperty.call(report, "started_at")' in dashboard
    assert 'hasOwnProperty.call(report, "finished_at")' in dashboard
    assert 'hasOwnProperty.call(step, "started_at")' in dashboard
    assert 'hasOwnProperty.call(report, "environment")' in dashboard


def test_selftest_dashboard_preserves_microsecond_timestamp_ordering():
    from scripts.selftest import ROOT

    dashboard = (ROOT / "screen ai" / "selftest.html").read_text(encoding="utf-8")
    assert "fractionalMicros" in dashboard
    assert "BigInt(parsed) * 1000n" in dashboard
