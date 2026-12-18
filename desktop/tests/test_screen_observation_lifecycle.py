from datetime import datetime, timedelta, timezone

import pytest

from desktop.screen_observation_lifecycle import ScreenObservationSessionStore


def _context():
    return {"observation": {
        "window_title": "Editor", "application_name": "code.exe",
        "foreground_window": {
            "application_name": "code.exe", "window_identity": "b" * 24,
            "bounds": {"left": 100, "top": 200, "right": 1000, "bottom": 900},
        },
        "text": "x" * 5000, "text_regions": [{"text": str(i)} for i in range(40)],
        "interactive_elements": [{"name": str(i)} for i in range(70)],
        "source_status": {"ocr": "available"},
        "source_captured_at": {"ocr": "2026-12-11T12:00:00+00:00"},
        "freshness": {"context_usable": True},
        "source_observations": {"ocr": {"text": "do not retain raw payload"}},
        "screenshot_retained": False,
    }}


def test_session_is_task_scoped_ephemeral_and_content_bounded():
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    store = ScreenObservationSessionStore(ttl_seconds=30)
    lifecycle = store.begin("task-1", _context(), now=now)
    current = store.get(lifecycle["session_id"], now=now)
    assert lifecycle["state"] == "active"
    assert lifecycle["storage"] == "ephemeral_process_memory"
    assert lifecycle["screenshot_retained"] is False
    assert len(current["observation"]["text"]) == 4000
    assert len(current["observation"]["text_regions"]) == 30
    assert len(current["observation"]["interactive_elements"]) == 60
    assert "source_observations" not in current["observation"]


def test_session_expires_at_ttl_boundary():
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    store = ScreenObservationSessionStore(ttl_seconds=30)
    lifecycle = store.begin("task-1", _context(), now=now)
    assert store.get(lifecycle["session_id"], now=now + timedelta(seconds=29)) is not None
    assert store.get(lifecycle["session_id"], now=now + timedelta(seconds=30)) is None


def test_new_session_for_task_replaces_previous_and_task_clear_is_explicit():
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    store = ScreenObservationSessionStore()
    first = store.begin("task-1", _context(), now=now)
    second = store.begin("task-1", _context(), now=now + timedelta(seconds=1))
    assert store.get(first["session_id"], now=now + timedelta(seconds=1)) is None
    assert store.get(second["session_id"], now=now + timedelta(seconds=1)) is not None
    assert store.clear_task("task-1") == 1
    assert store.get(second["session_id"], now=now + timedelta(seconds=1)) is None


def test_store_capacity_evicts_oldest_session():
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    store = ScreenObservationSessionStore(max_sessions=2)
    first = store.begin("task-1", _context(), now=now)
    second = store.begin("task-2", _context(), now=now + timedelta(seconds=1))
    third = store.begin("task-3", _context(), now=now + timedelta(seconds=2))
    assert store.get(first["session_id"], now=now + timedelta(seconds=2)) is None
    assert store.get(second["session_id"], now=now + timedelta(seconds=2)) is not None
    assert store.get(third["session_id"], now=now + timedelta(seconds=2)) is not None


@pytest.mark.parametrize("task_id", ["", " ", "x" * 129, None])
def test_task_id_validation(task_id):
    with pytest.raises(ValueError):
        ScreenObservationSessionStore().begin(task_id, _context())


def test_each_retained_region_and_control_field_is_individually_bounded():
    store = ScreenObservationSessionStore()
    fixture = {"observation": {
        "text": "safe",
        "text_regions": [{"text": "r" * 1000, "confidence": 140, "bounds": {"left": 999999}}],
        "interactive_elements": [{"name": "n" * 1000, "element_id": "i" * 500, "untrusted_extra": "z" * 10000}],
        "source_status": {"ocr": "available", "unexpected": "x" * 1000},
        "source_captured_at": {"ocr": "t" * 1000},
        "freshness": {"evaluated_at": "e" * 1000, "context_usable": True},
    }}
    lifecycle = store.begin("bounded", fixture)
    saved = store.get(lifecycle["session_id"])["observation"]
    assert len(saved["text_regions"][0]["text"]) == 128
    assert saved["text_regions"][0]["confidence"] == 100.0
    assert saved["text_regions"][0]["bounds"]["left"] == 100000
    assert len(saved["interactive_elements"][0]["name"]) == 160
    assert len(saved["interactive_elements"][0]["element_id"]) == 128
    assert "untrusted_extra" not in saved["interactive_elements"][0]
    assert len(saved["source_captured_at"]["ocr"]) == 80
    assert len(saved["freshness"]["evaluated_at"]) == 80

def test_session_retains_only_bounded_foreground_identity_and_enforces_task_scope():
    store = ScreenObservationSessionStore()
    lifecycle = store.begin("task-1", _context())
    same_task = store.get(lifecycle["session_id"], task_id="task-1")
    other_task = store.get(lifecycle["session_id"], task_id="task-2")
    foreground = same_task["observation"]["foreground_window"]
    assert foreground["window_identity"] == "b" * 24
    assert foreground["bounds"] == {"left": 100, "top": 200, "right": 1000, "bottom": 900}
    assert foreground["coordinate_space"] == "absolute_screen_pixels"
    assert other_task is None

def test_latest_returns_only_newest_unexpired_session_for_requested_task():
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    store = ScreenObservationSessionStore(ttl_seconds=30)
    first = store.begin("task-1", _context(), now=now)
    second = store.begin("task-2", _context(), now=now + timedelta(seconds=1))
    third = store.begin("task-1", _context(), now=now + timedelta(seconds=2))
    latest = store.latest("task-1", now=now + timedelta(seconds=2))
    assert latest["session_id"] == third["session_id"]
    assert latest["session_id"] != first["session_id"]
    assert store.latest("task-3", now=now + timedelta(seconds=2)) is None
    assert store.latest("task-2", now=now + timedelta(seconds=40)) is None

def test_session_retention_rechecks_and_withholds_sensitive_ocr_payloads():
    store = ScreenObservationSessionStore()
    fixture = {"observation": {
        "window_title": "Editor",
        "application_name": "editor.exe",
        "text": "Normal visible text",
        "text_regions": [{"text": "Password: " + "p" * 16, "confidence": 99}],
        "interactive_elements": [{"name": "Save"}],
        "source_status": {"ocr": "available", "ui_automation": "available"},
        "freshness": {"sources": {
            "ocr": {"status": "fresh", "age_seconds": 1},
            "ui_automation": {"status": "fresh", "age_seconds": 1},
        }},
    }}
    lifecycle = store.begin("privacy-ocr", fixture)
    saved = store.get(lifecycle["session_id"])["observation"]
    assert saved["text"] == ""
    assert saved["text_regions"] == []
    assert saved["interactive_elements"] == [{"name": "Save"}]
    assert saved["source_status"]["ocr"] == "withheld_sensitive"
    assert saved["freshness"]["sources"]["ocr"]["status"] == "withheld_sensitive"


def test_session_retention_rechecks_and_withholds_sensitive_uia_metadata():
    store = ScreenObservationSessionStore()
    fixture = {"observation": {
        "window_title": "Editor",
        "application_name": "editor.exe",
        "text": "Normal visible text",
        "text_regions": [{"text": "Normal", "confidence": 99}],
        "interactive_elements": [{"name": "Save", "automation_id": "cherry.user@example.com"}],
        "source_status": {"ocr": "available", "ui_automation": "available"},
        "freshness": {"sources": {
            "ocr": {"status": "fresh", "age_seconds": 1},
            "ui_automation": {"status": "fresh", "age_seconds": 1},
        }},
    }}
    lifecycle = store.begin("privacy-uia", fixture)
    saved = store.get(lifecycle["session_id"])["observation"]
    assert saved["text"] == "Normal visible text"
    assert saved["interactive_elements"] == []
    assert saved["source_status"]["ui_automation"] == "withheld_sensitive"
    assert saved["freshness"]["sources"]["ui_automation"]["status"] == "withheld_sensitive"


def test_session_retention_withholds_foreground_identity_for_sensitive_title_or_metadata():
    store = ScreenObservationSessionStore()
    fixture = {"observation": {
        "window_title": "Inbox cherry.user@example.com",
        "application_name": "browser.exe",
        "foreground_window": {
            "application_name": "browser.exe",
            "window_title": "Inbox",
            "window_identity": "opaque-window-id",
            "bounds": {"left": 0, "top": 0, "right": 100, "bottom": 100},
        },
        "text": "Ordinary text",
        "text_regions": [{"text": "Ordinary"}],
        "interactive_elements": [{"name": "Open"}],
        "source_status": {"ocr": "available", "ui_automation": "available"},
    }}
    lifecycle = store.begin("privacy-window", fixture)
    saved = store.get(lifecycle["session_id"])["observation"]
    assert saved["window_title"] is None
    assert saved["application_name"] is None
    assert saved["foreground_window"]["window_identity"] is None
    assert saved["text"] == ""
    assert saved["text_regions"] == []
    assert saved["interactive_elements"] == []
    assert saved["source_status"] == {
        "ocr": "withheld_sensitive",
        "ui_automation": "withheld_sensitive",
    }
    assert "cherry.user@example.com" not in repr(saved)


def test_session_retention_scans_raw_source_provenance_even_when_flattened_fields_are_clean():
    store = ScreenObservationSessionStore()
    fixture = {"observation": {
        "window_title": "Editor",
        "application_name": "editor.exe",
        "text": "Ordinary text",
        "text_regions": [{"text": "Ordinary"}],
        "interactive_elements": [{"name": "Save"}],
        "source_observations": {
            "ocr": {"debug_metadata": {"account": "cherry.user@example.com"}},
            "ui_automation": {"elements": [{"name": "Save"}]},
        },
        "source_status": {"ocr": "available", "ui_automation": "available"},
    }}
    lifecycle = store.begin("privacy-provenance", fixture)
    saved = store.get(lifecycle["session_id"])["observation"]
    assert saved["text"] == ""
    assert saved["text_regions"] == []
    assert saved["interactive_elements"] == [{"name": "Save"}]
    assert saved["source_status"]["ocr"] == "withheld_sensitive"
    assert "cherry.user@example.com" not in repr(saved)

def test_session_retention_scans_metadata_that_would_otherwise_be_copied():
    store = ScreenObservationSessionStore()
    fixture = {"observation": {
        "window_title": "Editor",
        "application_name": "editor.exe",
        "text": "Ordinary text",
        "text_regions": [{"text": "Ordinary"}],
        "interactive_elements": [{"name": "Save"}],
        "source_status": {"ocr": "available", "ui_automation": "available"},
        "source_captured_at": {
            "ocr": "capture cherry.user@example.com",
            "ui_automation": "2026-12-18T12:00:00+00:00",
        },
        "freshness": {
            "evaluated_at": "2026-12-18T12:00:00+00:00",
            "sources": {
                "ocr": {"status": "fresh", "age_seconds": 1},
                "ui_automation": {"status": "fresh", "age_seconds": 1},
            },
        },
    }}
    lifecycle = store.begin("privacy-timestamp", fixture)
    saved = store.get(lifecycle["session_id"])["observation"]
    assert saved["text"] == ""
    assert saved["text_regions"] == []
    assert saved["interactive_elements"] == [{"name": "Save"}]
    assert saved["source_status"]["ocr"] == "withheld_sensitive"
    assert saved["source_captured_at"]["ocr"] is None
    assert saved["freshness"]["sources"]["ocr"]["captured_at"] is None
    assert "cherry.user@example.com" not in repr(saved)
    assert saved["freshness"]["sources"]["ocr"]["status"] == "withheld_sensitive"

def test_session_retention_redacts_sensitive_freshness_evaluation_metadata():
    store = ScreenObservationSessionStore()
    fixture = {"observation": {
        "window_title": "Editor",
        "application_name": "editor.exe",
        "text": "Ordinary text",
        "text_regions": [{"text": "Ordinary"}],
        "interactive_elements": [{"name": "Save"}],
        "source_status": {"ocr": "available", "ui_automation": "available"},
        "freshness": {
            "evaluated_at": "audit cherry.user@example.com",
            "context_usable": True,
            "sources": {
                "ocr": {"status": "fresh", "age_seconds": 1},
                "ui_automation": {"status": "fresh", "age_seconds": 1},
            },
        },
    }}
    lifecycle = store.begin("privacy-evaluation", fixture)
    saved = store.get(lifecycle["session_id"])["observation"]
    assert saved["freshness"]["evaluated_at"] is None
    assert saved["window_title"] is None
    assert saved["text"] == ""
    assert saved["interactive_elements"] == []
    assert "cherry.user@example.com" not in repr(saved)



def test_session_retention_rejects_non_finite_or_invalid_freshness_numbers():
    store = ScreenObservationSessionStore()
    fixture = {"observation": {
        "text": "safe",
        "text_regions": [
            {"text": "valid", "confidence": float("nan")},
            {"text": "also valid", "confidence": float("inf")},
        ],
        "freshness": {
            "max_age_seconds": True,
            "sources": {
                "ocr": {"status": "fresh", "age_seconds": float("nan"), "captured_at": "2026-12-18T10:00:00Z"},
                "ui_automation": {"status": "fresh", "age_seconds": float("inf"), "captured_at": "2026-12-18T10:00:00Z"},
            },
        },
    }}
    lifecycle = store.begin("numeric-safety", fixture)
    saved = store.get(lifecycle["session_id"])["observation"]
    assert "confidence" not in saved["text_regions"][0]
    assert "confidence" not in saved["text_regions"][1]
    assert saved["freshness"]["max_age_seconds"] is None
    assert saved["freshness"]["sources"]["ocr"]["age_seconds"] is None
    assert saved["freshness"]["sources"]["ui_automation"]["age_seconds"] is None


def test_session_retention_bounds_unreasonable_freshness_ages():
    store = ScreenObservationSessionStore()
    fixture = {"observation": {
        "text": "safe",
        "freshness": {
            "max_age_seconds": 86401,
            "sources": {
                "ocr": {"status": "fresh", "age_seconds": 86401},
                "ui_automation": {"status": "fresh", "age_seconds": True},
            },
        },
    }}
    lifecycle = store.begin("age-bounds", fixture)
    freshness = store.get(lifecycle["session_id"])["observation"]["freshness"]
    assert freshness["max_age_seconds"] is None
    assert freshness["sources"]["ocr"]["age_seconds"] is None
    assert freshness["sources"]["ui_automation"]["age_seconds"] is None


def test_session_retention_handles_huge_integer_metadata_without_overflow():
    store = ScreenObservationSessionStore()
    fixture = {"observation": {
        "text": "safe",
        "text_regions": [{"text": "bounded confidence", "confidence": 10 ** 10000}],
        "freshness": {
            "max_age_seconds": 10 ** 10000,
            "sources": {
                "ocr": {"status": "fresh", "age_seconds": 10 ** 10000},
                "ui_automation": {"status": "fresh", "age_seconds": -1},
            },
        },
    }}
    lifecycle = store.begin("huge-numeric-metadata", fixture)
    saved = store.get(lifecycle["session_id"])["observation"]
    assert saved["text_regions"][0]["confidence"] is None or saved["text_regions"][0]["confidence"] == 100.0
    assert saved["freshness"]["max_age_seconds"] is None
    assert saved["freshness"]["sources"]["ocr"]["age_seconds"] is None
    assert saved["freshness"]["sources"]["ui_automation"]["age_seconds"] is None
