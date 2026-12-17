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
