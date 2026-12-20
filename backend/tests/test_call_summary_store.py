import sqlite3

import pytest
from fastapi import HTTPException

import call_summary_store


def _configure_store(monkeypatch, tmp_path, owner="owner-1"):
    monkeypatch.setenv("CHERRY_CALL_OWNER_USER_ID", owner)
    monkeypatch.setattr(call_summary_store, "DB_PATH", tmp_path / "calls.sqlite3")


def test_store_call_persists_structured_caller_fields(monkeypatch, tmp_path):
    _configure_store(monkeypatch, tmp_path)
    call_id = call_summary_store.store_call(
        "2026-12-09T10:00:00+00:00",
        "2026-12-09T10:01:00+00:00",
        "+911234567890",
        "+919876543210",
        "completed",
        60,
        "CHERRY AI: Is this urgent? Would you like a callback?\n"
        "Caller: My name is Asha. I'm calling about a delivery delay. This is urgent.\n"
        "Caller: Please call me back at 4 PM.",
    )
    with sqlite3.connect(call_summary_store.DB_PATH) as db:
        row = db.execute(
            "SELECT caller_name,purpose,urgency,callback_requested,callback_time,summary,transcript,owner_user_id "
            "FROM call_summaries WHERE id=?",
            (call_id,),
        ).fetchone()
    assert row[:5] == ("Asha", "a delivery delay", "urgent", 1, "4 PM")
    assert "Asha" in row[5]
    assert "CHERRY AI: Is this urgent?" not in row[6]
    assert row[7] == "owner-1"


def test_call_history_requires_matching_owner(monkeypatch, tmp_path):
    _configure_store(monkeypatch, tmp_path)
    monkeypatch.setattr(call_summary_store.identity_api, "_account", lambda auth: {"user_id": "other-user"})
    with pytest.raises(HTTPException) as exc:
        call_summary_store.history(authorization="Bearer wrong-owner")
    assert exc.value.status_code == 403


def test_call_detail_is_not_found_for_foreign_owner(monkeypatch, tmp_path):
    _configure_store(monkeypatch, tmp_path)
    call_id = call_summary_store.store_call("s", "e", "caller", "dest", "completed", 1, "Caller: hello")
    monkeypatch.setattr(call_summary_store.identity_api, "_account", lambda auth: {"user_id": "other-user"})
    with pytest.raises(HTTPException) as exc:
        call_summary_store.detail(call_id, authorization="Bearer other")
    assert exc.value.status_code == 404


def test_status_rejects_unrecognized_transition(monkeypatch, tmp_path):
    _configure_store(monkeypatch, tmp_path)
    monkeypatch.setattr(call_summary_store.identity_api, "_account", lambda auth: {"user_id": "owner-1"})
    call_id = call_summary_store.store_call("s", "e", "caller", "dest", "completed", 1, "Caller: hello")
    with pytest.raises(HTTPException) as exc:
        call_summary_store.update_status(call_id, "deleted", authorization="Bearer owner")
    assert exc.value.status_code == 400

def test_delete_call_removes_only_owner_record(monkeypatch, tmp_path):
    _configure_store(monkeypatch, tmp_path)
    monkeypatch.setattr(call_summary_store.identity_api, "_account", lambda auth: {"user_id": "owner-1"})
    call_id = call_summary_store.store_call("s", "e", "caller", "dest", "completed", 1, "Caller: hello")
    result = call_summary_store.delete_call(call_id, authorization="Bearer owner")
    assert result == {"success": True, "id": call_id, "deleted": True}
    with pytest.raises(HTTPException) as exc:
        call_summary_store.detail(call_id, authorization="Bearer owner")
    assert exc.value.status_code == 404


def test_delete_call_cannot_delete_another_owner_record(monkeypatch, tmp_path):
    _configure_store(monkeypatch, tmp_path)
    call_id = call_summary_store.store_call("s", "e", "caller", "dest", "completed", 1, "Caller: hello")
    monkeypatch.setattr(call_summary_store.identity_api, "_account", lambda auth: {"user_id": "other-user"})
    with pytest.raises(HTTPException) as exc:
        call_summary_store.delete_call(call_id, authorization="Bearer other")
    assert exc.value.status_code == 404
