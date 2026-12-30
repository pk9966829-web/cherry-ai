from __future__ import annotations

from desktop.live_eval import run_all
from desktop.live_recovery import assess_recovery
from desktop.live_safety import gate_live_steps
from desktop.live_skills import SkillError, validate_skill


def test_new_skills_are_allow_listed_and_high_risk_skills_wait():
    listed = gate_live_steps([{"capability": "device.window.list", "arguments": {}, "title": "List windows"}])
    assert listed["ok"] is True
    assert listed["ready"]
    held = gate_live_steps([{"capability": "device.clipboard.write", "arguments": {"text": "milk"}, "title": "Copy"}])
    assert held["ok"] is True
    assert held["held"]
    assert held["ready"] == []
    bad = gate_live_steps([{"capability": "device.dialog.file", "arguments": {"action": "save", "root": "documents", "relative_path": "../secret.txt"}}])
    assert bad["ok"] is False


def test_skill_validation_rejects_shell_and_escape_paths():
    try:
        validate_skill("device.window.focus", {"title": "Notepad"})
    except SkillError as exc:
        raise AssertionError(str(exc)) from exc
    try:
        validate_skill("device.dialog.file", {"action": "open", "root": "documents", "relative_path": "..\\x.txt"})
        raise AssertionError("path escape should fail")
    except SkillError:
        pass


def test_recovery_asks_on_dialog_and_replans_when_stuck():
    dialog = assess_recovery(
        before_digest="a",
        after_digest="b",
        capability="device.mouse.click",
        visible_text="Do you want to save changes?",
    )
    assert dialog["action"] == "ask_user"
    stuck = assess_recovery(
        before_digest="same",
        after_digest="same",
        capability="device.keyboard.type_text",
        success=True,
    )
    assert stuck["action"] == "replan"
    assert "CTRL+Z" in stuck["undo_hint"]
    wrong = assess_recovery(
        before_digest="a",
        after_digest="b",
        capability="device.window.focus",
        expected_window="notepad",
        foreground_title="Calculator",
    )
    assert wrong["wrong_window"] is True


def test_eval_harness_covers_ten_scenarios():
    report = run_all()
    assert report["count"] >= 10
    assert report["success_rate"] == 1, f"Live eval failures: {[item for item in report[\"scenarios\"] if not item[\"success\"]]}"
    assert report["latency_ms"]["avg"] >= 0
    failed = [item["id"] for item in report["scenarios"] if not item["success"]]
    assert failed == []
