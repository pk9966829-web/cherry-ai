from datetime import datetime, timedelta, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

import companion_brain as brain
import personal_memory_api as api


def _client():
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app)


def _auth(monkeypatch, user_id):
    monkeypatch.setattr(api.identity_api.store, "authenticate", lambda token: {"user_id": user_id})


def test_memory_retention_is_per_record_and_correction_refreshes_expiry(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.db")
    _auth(monkeypatch, "account-a")
    client = _client()
    headers = {"Authorization": "Bearer account-session"}
    created = client.post("/personal-memory", headers=headers, json={
        "category": "preference", "content": "Prefers practical technical examples", "retention_days": 7
    })
    assert created.status_code == 200
    item = created.json()["memories"][0]
    expiry = datetime.fromisoformat(item["expires_at"])
    now = datetime.now(timezone.utc)
    assert now + timedelta(days=6, hours=23) < expiry < now + timedelta(days=7, minutes=1)
    updated = client.put(f"/personal-memory/{item['id']}", headers=headers, json={
        "category": "preference", "content": "Prefers concise practical technical examples", "retention_days": 30
    })
    assert updated.status_code == 200
    new_expiry = datetime.fromisoformat(updated.json()["memory"]["expires_at"])
    assert new_expiry > expiry


def test_clear_all_requires_confirmation_and_is_account_isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.db")
    client = _client()
    headers = {"Authorization": "Bearer account-session"}
    _auth(monkeypatch, "account-a")
    for content in ("Account A preference one", "Account A preference two"):
        assert client.post("/personal-memory", headers=headers, json={"content": content}).status_code == 200
    _auth(monkeypatch, "account-b")
    assert client.post("/personal-memory", headers=headers, json={"content": "Account B private preference"}).status_code == 200

    denied = client.request("DELETE", "/personal-memory/all", headers=headers, json={"confirm": False})
    assert denied.status_code == 422
    _auth(monkeypatch, "account-a")
    cleared = client.request("DELETE", "/personal-memory/all", headers=headers, json={"confirm": True})
    assert cleared.status_code == 200
    assert cleared.json()["deleted_count"] == 2
    assert client.get("/personal-memory", headers=headers).json()["memories"] == []
    _auth(monkeypatch, "account-b")
    assert len(client.get("/personal-memory", headers=headers).json()["memories"]) == 1


def test_retention_days_are_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.db")
    _auth(monkeypatch, "account-a")
    response = _client().post("/personal-memory", headers={"Authorization": "Bearer x"}, json={
        "content": "A valid preference memory", "retention_days": 366
    })
    assert response.status_code == 422


def test_expired_memory_is_physically_purged_on_account_recall(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.db")
    _auth(monkeypatch, "account-a")
    client = _client()
    created = client.post("/personal-memory", headers={"Authorization": "Bearer x"}, json={
        "content": "A short lived preference", "retention_days": 1
    })
    assert created.status_code == 200
    with brain._connect() as db:
        db.execute(
            "UPDATE account_companion_memories SET expires_at = ? WHERE user_id = ?",
            ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(), "account-a"),
        )
    assert client.get("/personal-memory", headers={"Authorization": "Bearer x"}).json()["memories"] == []
    with brain._connect() as db:
        remaining = db.execute(
            "SELECT COUNT(*) FROM account_companion_memories WHERE user_id = ?",
            ("account-a",),
        ).fetchone()[0]
    assert remaining == 0


def test_companion_model_json_decoder_rejects_duplicate_keys_and_nonfinite_numbers():
    import pytest
    with pytest.raises(ValueError, match="Duplicate"):
        brain._decode_model_json('{"answer":"first","answer":"second"}')
    with pytest.raises(ValueError, match="Non-finite"):
        brain._decode_model_json('{"answer":"ok","confidence":NaN}')


def test_companion_model_json_decoder_rejects_oversized_and_deep_payloads():
    import pytest
    with pytest.raises(ValueError, match="size"):
        brain._decode_model_json('{"answer":"' + ("x" * (brain.MAX_MODEL_JSON_CHARS + 1)) + '"}')
    nested = '{"answer":' + ("[" * 20) + '"x"' + ("]" * 20) + '}'
    with pytest.raises(ValueError, match="unsupported"):
        brain._decode_model_json(nested)


def test_companion_message_ingress_is_bounded_and_removes_controls():
    assert brain.sanitize_companion_message("  hello\x00\x1f world  ") == "hello world"
    assert len(brain.sanitize_companion_message("x" * 20000)) == brain.MAX_COMPANION_MESSAGE_CHARS
    assert brain.sanitize_companion_message(None) == ""


def test_plan_argument_validator_rejects_nonfinite_and_deep_payloads():
    assert brain._validate_plan_arguments("device.volume.set", {"volume": 50, "extra": float("nan")}) is False
    assert brain._validate_plan_arguments("device.volume.set", {"volume": 50, "extra": {"nested": [[[["x"]]]]}}) is False


def test_model_memory_candidate_cannot_claim_manual_provenance(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.db")
    saved = brain._save_memory_candidates([{
        "key": "model_note", "content": "User prefers concise answers",
        "category": "preference", "source": "manual",
    }], user_id="account-a")
    assert saved == 1
    with brain._connect() as db:
        row = db.execute(
            "SELECT source FROM account_companion_memories WHERE user_id = ? AND memory_key = ?",
            ("account-a", "model_note"),
        ).fetchone()
    assert row["source"] == "model"


def test_model_memory_expiry_must_be_future_and_within_one_year(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.db")
    now = datetime.now(timezone.utc)
    for expiry in ((now - timedelta(days=1)).isoformat(), (now + timedelta(days=366)).isoformat()):
        saved = brain._save_memory_candidates([{
            "key": "temporary_note", "content": "User prefers concise answers",
            "expires_at": expiry,
        }], user_id="account-a")
        assert saved == 0


def test_memory_pruning_preserves_manual_records_before_model_records(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.db")
    brain.initialize_companion_memory()
    now = datetime.now(timezone.utc).isoformat()
    with brain._connect() as db:
        for index in range(brain.MAX_MEMORIES):
            db.execute(
                """INSERT INTO account_companion_memories
                   (user_id, memory_key, category, content, created_at, updated_at, source, confidence)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                ("account-a", f"manual_{index}", "preference", f"Manual fact {index}",
                 now, now, "manual", 1.0),
            )
    saved = brain._save_memory_candidates([{
        "key": "new_model_fact", "content": "User prefers concise answers",
    }], user_id="account-a")
    assert saved == 1
    with brain._connect() as db:
        manual_count = db.execute(
            "SELECT COUNT(*) FROM account_companion_memories WHERE user_id = ? AND source = 'manual'",
            ("account-a",),
        ).fetchone()[0]
        model_count = db.execute(
            "SELECT COUNT(*) FROM account_companion_memories WHERE user_id = ? AND source = 'model'",
            ("account-a",),
        ).fetchone()[0]
    assert manual_count == brain.MAX_MEMORIES
    assert model_count == 0


def test_research_query_is_explicit_bounded_and_control_character_safe():
    assert brain._companion_research_query("Hello, how are you?") is None
    query = brain._companion_research_query("Research\x00 the latest AI safety\x1f")
    assert query is not None
    assert "\x00" not in query and "\x1f" not in query
    assert len(brain._companion_research_query("Research " + ("x" * 500)) or "") <= 300


def test_companion_answer_sanitizer_requires_text_and_bounds_output():
    assert brain.sanitize_companion_answer(None) == ""
    assert brain.sanitize_companion_answer("  hello\x00 world  ") == "hello world"
    assert len(brain.sanitize_companion_answer("x" * 20000)) == 12000
