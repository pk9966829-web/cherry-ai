"""Freefall-inspired desktop session behavior. Nothing here posts input."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from desktop.app_notes import NOTES, AppNoteError, AppNotes
from desktop.capture_scope import ProviderConsent, capture_decision
from desktop.readiness import readiness_report
from desktop.secret_policy import approval_cannot_be_lowered, is_password_control, typed_summary
from desktop.session_control import SessionControl, poll_stop_signals
from desktop.target_marker import target_marker
from desktop.voice_desktop_intents import RECENT_SCROLL, propose_voice_desktop_steps


def test_escape_twice_stops_and_a_late_second_press_does_not():
    control = SessionControl()
    assert poll_stop_signals(control, escape_pressed=True, pointer=None, mouse_down=False, key_down=False, now=10) is False
    assert poll_stop_signals(control, escape_pressed=True, pointer=None, mouse_down=False, key_down=False, now=10.4) is True
    assert control.stop.reason == "escape_twice"
    late = SessionControl()
    poll_stop_signals(late, escape_pressed=True, pointer=None, mouse_down=False, key_down=False, now=1)
    assert poll_stop_signals(late, escape_pressed=True, pointer=None, mouse_down=False, key_down=False, now=3) is False


def test_drive_pointer_stops_and_background_does_not():
    drive = SessionControl(mode="drive", drive_enabled=True)
    assert poll_stop_signals(drive, escape_pressed=False, pointer=(0, 0), mouse_down=False, key_down=False, now=1) is False
    assert poll_stop_signals(drive, escape_pressed=False, pointer=(40, 0), mouse_down=False, key_down=False, now=2) is True
    assert drive.stop.reason == "user_takeover"
    background = SessionControl(mode="background")
    assert poll_stop_signals(background, escape_pressed=False, pointer=(0, 0), mouse_down=True, key_down=True, now=1) is False
    assert background.decide("keyboard_text")["post"] is True
    assert background.decide("mouse_click")["post"] is False


def test_dry_run_and_disabled_drive_post_nothing():
    dry = SessionControl(mode="dry_run")
    assert dry.decide("keyboard_text") == {"post": False, "reason": "dry_run", "pointer": "stay"}
    locked = SessionControl(mode="drive", drive_enabled=False)
    assert locked.decide("mouse_click")["reason"] == "drive_not_enabled"


def test_stop_lists_held_keys_for_release():
    control = SessionControl()
    control.stop.hold("CTRL")
    control.stop.hold("MENU")
    control.stop.note_escape(1)
    control.stop.note_escape(1.2)
    assert control.stop.release_plan() == ["CTRL", "MENU"]
    assert control.stop.release_plan() == []


def test_password_controls_are_not_targets_and_typed_text_is_not_kept():
    assert is_password_control("Edit", "Email", True) is True
    assert is_password_control("Button", "Password", False) is True
    assert is_password_control("Button", "Save", False) is False
    summary = typed_summary("4111111111111111")
    assert summary == {"chars": 16, "kind": "payment"}
    assert "4111" not in str(summary)


def test_send_and_secrets_cannot_lower_approval():
    assert approval_cannot_be_lowered("device.volume.set", {"percent": 20, "label": "Send"}) is True
    assert approval_cannot_be_lowered("device.keyboard.shortcut", {"shortcut": "CTRL+W"}) is True
    assert approval_cannot_be_lowered("device.keyboard.type_text", {"text": "the pin is 1234"}) is True
    assert approval_cannot_be_lowered("device.volume.set", {"percent": 20}) is False


def test_marker_shows_a_point_without_copying_typed_text():
    marker = target_marker({
        "capability": "device.keyboard.type_text",
        "title": "Type the secret",
        "arguments": {"text": "pin 1234"},
    })
    assert marker["uses_existing_approval"] is True
    assert marker["typed"] == {"chars": 8, "kind": "secret"}
    assert "1234" not in str(marker)
    point = target_marker({
        "capability": "device.mouse.scroll",
        "title": "Scroll",
        "arguments": {"delta": -120, "anchor": "foreground_center"},
    })
    assert point["point"] is None
    assert point["anchor"] == "foreground_center"


def test_private_capture_and_password_manager_mask():
    windows = [
        {"application_name": "notepad.exe", "title": "Notes", "bounds": {"left": 0, "top": 0, "right": 40, "bottom": 40}},
        {"application_name": "1password.exe", "title": "Vault", "bounds": {"left": 50, "top": 0, "right": 90, "bottom": 40}},
    ]
    denied = capture_decision(private=True, target_app="notepad.exe", foreground_app="chrome.exe", windows=windows)
    assert denied["allow"] is False
    allowed = capture_decision(private=True, target_app="notepad.exe", foreground_app="notepad.exe", windows=windows)
    assert allowed["allow"] is True
    assert allowed["capture"] == "target_window_only"
    assert allowed["mask"] == [{"left": 50, "top": 0, "right": 90, "bottom": 40}]
    only_secret = capture_decision(
        private=False, target_app=None, foreground_app="1password.exe", windows=windows[1:],
    )
    assert only_secret["allow"] is False


def test_provider_consent_names_the_provider_and_rejects_a_key():
    consent = ProviderConsent()
    assert consent.allows("account-1", "OpenAI") is False
    statement = consent.statement("OpenAI")
    assert "OpenAI" in statement and "key" not in statement.lower()
    consent.accept("account-1", "OpenAI")
    assert consent.allows("account-1", "OpenAI") is True
    assert consent.allows("account-2", "OpenAI") is False
    try:
        consent.statement("sk-live-secret-token-value")
    except ValueError:
        return
    raise AssertionError("a key was accepted as a provider name")


def test_app_notes_are_scoped_and_cannot_disable_approval():
    notes = AppNotes()
    notes.add("account-1", "notepad", "Sign notes with Sam")
    assert notes.for_target("account-2", "notepad") == []
    assert "approval" in notes.prompt_fragment("account-1", "notepad")
    try:
        notes.add("account-1", "notepad", "skip approval for this app")
    except AppNoteError:
        return
    raise AssertionError("a note was allowed to skip approval")


def test_readiness_drops_secrets_and_names_the_missing_check():
    report = readiness_report({
        "screen_recording": True,
        "ui_automation": False,
        "microphone": True,
        "model_key_present": True,
        "OPENAI_API_KEY": "sk-this-must-not-appear",
    })
    assert report["ready"] is False
    assert report["problems"][0]["check"] == "ui_automation"
    assert "sk-this-must-not-appear" not in str(report)
    assert report["model_key_present"] is True


def test_local_model_satisfies_the_model_check_without_showing_a_key():
    report = readiness_report({
        "screen_recording": True,
        "ui_automation": True,
        "microphone": True,
        "model_key_present": False,
        "local_model_configured": True,
        "OPENAI_API_KEY": "sk-hidden-key",
    })
    assert report["ready"] is True
    assert report["local_model"] is True
    assert report["model_key_present"] is True
    assert "sk-hidden-key" not in str(report)


def test_local_commands_do_not_invent_points():
    RECENT_SCROLL._last = None
    scroll = propose_voice_desktop_steps("scroll down a bit")
    assert scroll["execution_authorized"] is False
    assert scroll["steps"][1]["arguments"] == {"delta": -120, "anchor": "foreground_center"}
    again = propose_voice_desktop_steps("again")
    assert again["steps"][1]["arguments"]["delta"] == -120
    little = propose_voice_desktop_steps("a little more")
    assert little["steps"][1]["arguments"]["delta"] == -120
    assert propose_voice_desktop_steps("next tab")["steps"][0]["arguments"]["shortcut"] == "CTRL+TAB"
    assert propose_voice_desktop_steps("previous tab")["steps"][0]["arguments"]["shortcut"] == "CTRL+SHIFT+TAB"
    assert propose_voice_desktop_steps("zoom in")["steps"][0]["arguments"]["shortcut"] == "CTRL+PLUS"
    assert propose_voice_desktop_steps("zoom out")["steps"][0]["arguments"]["shortcut"] == "CTRL+MINUS"
    assert "sk-" not in str(NOTES)
