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
