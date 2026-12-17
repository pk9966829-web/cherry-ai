from scripts.selftest import PROFILES, build_environment, run_profile


def test_selftest_profiles_are_named_and_allowlisted():
    assert {"backend", "desktop", "voice", "frontend", "android", "android-instrumentation", "full"} <= set(PROFILES)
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
