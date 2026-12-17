from scripts.selftest import PROFILES, build_environment, run_profile


def test_selftest_profiles_are_named_and_allowlisted():
    assert {"backend", "desktop", "voice", "agents", "browser", "memory", "connectors", "security", "pairing", "models", "frontend", "android", "android-instrumentation", "full"} <= set(PROFILES)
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

    for name in ("voice", "agents", "browser", "memory", "connectors", "security", "pairing", "models"):
        for step in PROFILES[name]["steps"]:
            command = step["command"]
            assert "-m" in command and "pytest" in command
            for argument in command[command.index("-q") + 1:]:
                if argument.endswith(".py"):
                    assert (ROOT / argument).is_file(), f"{name}: missing test file {argument}"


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

    capability_ids = [item["id"] for item in inventory["capabilities"]]
    hardware_ids = [item["id"] for item in inventory["hardware_suites"]]
    assert len(capability_ids) == len(set(capability_ids))
    assert len(hardware_ids) == len(set(hardware_ids))
    assert inventory["hardware_suites"]
    assert all(item["status"] == "MANUAL REQUIRED" for item in inventory["hardware_suites"])
    assert all(item["manual_required"] for item in inventory["capabilities"])
