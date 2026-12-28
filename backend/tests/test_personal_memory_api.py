from fastapi import FastAPI
from fastapi.testclient import TestClient

import companion_brain as brain
import personal_memory_api as api


def _client():
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app)


def _auth(monkeypatch, user_id="account-a"):
    monkeypatch.setattr(api.identity_api.store, "authenticate", lambda token: {
        "user_id": user_id, "email": user_id + "@example.test"
    })


def test_memory_settings_default_to_disabled_and_are_account_scoped(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.db")
    _auth(monkeypatch, "account-a")
    client = _client()

    response = client.get("/personal-memory/settings", headers={"Authorization": "Bearer token"})
    assert response.status_code == 200
    assert response.json()["settings"]["enabled"] is False

    response = client.put(
        "/personal-memory/settings",
        headers={"Authorization": "Bearer token"},
        json={"enabled": True},
    )
    assert response.status_code == 200
    assert response.json()["settings"]["enabled"] is True

    _auth(monkeypatch, "account-b")
    response = client.get("/personal-memory/settings", headers={"Authorization": "Bearer token"})
    assert response.json()["settings"]["enabled"] is False


def test_personal_memory_crud_is_private_to_authenticated_account(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.db")
    _auth(monkeypatch, "account-a")
    client = _client()
    headers = {"Authorization": "Bearer token"}

    created = client.post(
        "/personal-memory",
        headers=headers,
        json={"category": "preference", "content": "Prefers concise technical explanations"},
    )
    assert created.status_code == 200
    memory = created.json()["memories"][0]
    memory_id = memory["id"]

    updated = client.put(
        f"/personal-memory/{memory_id}",
        headers=headers,
        json={"category": "preference", "content": "Prefers concise and practical technical explanations"},
    )
    assert updated.status_code == 200
    assert updated.json()["memory"]["content"] == "Prefers concise and practical technical explanations"

    _auth(monkeypatch, "account-b")
    foreign_delete = client.delete(f"/personal-memory/{memory_id}", headers=headers)
    assert foreign_delete.status_code == 404
    assert client.get("/personal-memory", headers=headers).json()["memories"] == []

    _auth(monkeypatch, "account-a")
    own_delete = client.delete(f"/personal-memory/{memory_id}", headers=headers)
    assert own_delete.status_code == 200
    assert own_delete.json()["deleted"] is True


def test_memory_api_requires_authenticated_account(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.db")
    response = _client().get("/personal-memory")
    assert response.status_code == 401


def test_sensitive_memory_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.db")
    _auth(monkeypatch)
    response = _client().post(
        "/personal-memory",
        headers={"Authorization": "Bearer token"},
        json={"category": "other", "content": "My password is hunter2"},
    )
    assert response.status_code == 422


def test_conversational_remember_requires_opt_in_and_forget_is_exact(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.db")
    _auth(monkeypatch, "account-a")
    client = _client()
    headers = {"Authorization": "Bearer token"}

    disabled = client.post(
        "/personal-memory/command", headers=headers,
        json={"command": "Remember that I prefer concise answers"},
    )
    assert disabled.status_code == 200
    assert disabled.json()["reason"] == "memory_disabled"
    assert client.get("/personal-memory", headers=headers).json()["memories"] == []

    client.put("/personal-memory/settings", headers=headers, json={"enabled": True})
    remembered = client.post(
        "/personal-memory/command", headers=headers,
        json={"command": "Remember that I prefer concise answers"},
    )
    assert remembered.status_code == 200
    assert remembered.json()["success"] is True
    assert remembered.json()["memory"]["content"] == "I prefer concise answers"

    forgotten = client.post(
        "/personal-memory/command", headers=headers,
        json={"command": "Forget that I prefer concise answers"},
    )
    assert forgotten.status_code == 200
    assert forgotten.json()["deleted"] is True
    assert client.get("/personal-memory", headers=headers).json()["memories"] == []


def test_conversational_forget_does_not_delete_partial_or_foreign_match(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.db")
    _auth(monkeypatch, "account-a")
    client = _client()
    headers = {"Authorization": "Bearer token"}
    client.post("/personal-memory", headers=headers, json={
        "category": "preference", "content": "I prefer concise answers"
    })

    response = client.post("/personal-memory/command", headers=headers, json={
        "command": "Forget that I prefer answers"
    })
    assert response.status_code == 200
    assert response.json()["success"] is False
    assert response.json()["reason"] == "not_found"
    assert len(client.get("/personal-memory", headers=headers).json()["memories"]) == 1

    _auth(monkeypatch, "account-b")
    foreign = client.post("/personal-memory/command", headers=headers, json={
        "command": "Forget that I prefer concise answers"
    })
    assert foreign.json()["success"] is False
    assert foreign.json()["reason"] == "not_found"


def test_api_writes_correct_memory_provenance(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.db")
    _auth(monkeypatch, "account-a")
    client = _client()
    headers = {"Authorization": "Bearer token"}

    manual = client.post("/personal-memory", headers=headers, json={
        "category": "preference", "content": "Prefers concise technical explanations"
    })
    assert manual.status_code == 200
    manual_memory = next(
        item for item in manual.json()["memories"]
        if item["content"] == "Prefers concise technical explanations"
    )
    assert manual_memory["source"] == "manual"
    assert manual_memory["confidence"] == 1.0

    client.put("/personal-memory/settings", headers=headers, json={"enabled": True})
    conversational = client.post("/personal-memory/command", headers=headers, json={
        "command": "Remember that I prefer practical examples"
    })
    assert conversational.status_code == 200
    assert conversational.json()["memory"]["source"] == "conversation"
    assert conversational.json()["memory"]["confidence"] == 0.95



def test_cross_account_cannot_read_or_edit_foreign_memory_by_id(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.db")
    _auth(monkeypatch, "account-a")
    client = _client()
    headers = {"Authorization": "Bearer token"}
    created = client.post("/personal-memory", headers=headers, json={
        "category": "preference", "content": "Prefers concise technical explanations"
    })
    assert created.status_code == 200
    memory_id = created.json()["memories"][0]["id"]

    _auth(monkeypatch, "account-b")
    foreign_update = client.put(f"/personal-memory/{memory_id}", headers=headers, json={
        "category": "preference", "content": "Account B attempted to overwrite account A"
    })
    assert foreign_update.status_code == 404
    assert client.get("/personal-memory", headers=headers).json()["memories"] == []

    _auth(monkeypatch, "account-a")
    own = client.get("/personal-memory", headers=headers).json()["memories"]
    assert len(own) == 1
    assert own[0]["content"] == "Prefers concise technical explanations"


def test_memory_api_rejects_too_short_and_oversized_content(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.db")
    _auth(monkeypatch)
    client = _client()
    headers = {"Authorization": "Bearer token"}

    too_short = client.post("/personal-memory", headers=headers, json={
        "category": "other", "content": "ab"
    })
    oversized = client.post("/personal-memory", headers=headers, json={
        "category": "other", "content": "x" * 301
    })
    assert too_short.status_code == 422
    assert oversized.status_code == 422
    assert client.get("/personal-memory", headers=headers).json()["memories"] == []


def test_memory_settings_and_listing_reject_invalid_payloads(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.db")
    _auth(monkeypatch)
    client = _client()
    headers = {"Authorization": "Bearer token"}

    invalid_setting = client.put("/personal-memory/settings", headers=headers, json={
        "enabled": "not-a-boolean"
    })
    invalid_category_type = client.post("/personal-memory", headers=headers, json={
        "category": 17, "content": "A harmless preference note"
    })
    invalid_limit = client.get("/personal-memory?limit=not-a-number", headers=headers)

    assert invalid_setting.status_code == 422
    assert invalid_category_type.status_code == 422
    assert invalid_limit.status_code == 422



def test_memory_api_rejects_unknown_categories_on_create_and_update(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.db")
    _auth(monkeypatch, "account-a")
    client = _client()
    headers = {"Authorization": "Bearer token"}

    invalid_create = client.post("/personal-memory", headers=headers, json={
        "category": "admin_override", "content": "A harmless preference note"
    })
    assert invalid_create.status_code == 422
    assert client.get("/personal-memory", headers=headers).json()["memories"] == []

    created = client.post("/personal-memory", headers=headers, json={
        "category": "preference", "content": "Prefers concise technical explanations"
    })
    memory_id = created.json()["memories"][0]["id"]
    invalid_update = client.put(f"/personal-memory/{memory_id}", headers=headers, json={
        "category": "secret_internal", "content": "A harmless updated preference"
    })
    assert invalid_update.status_code == 422
    stored = client.get("/personal-memory", headers=headers).json()["memories"]
    assert len(stored) == 1
    assert stored[0]["category"] == "preference"
    assert stored[0]["content"] == "Prefers concise technical explanations"



def test_memory_api_rejects_malformed_authorization_headers(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.db")
    client = _client()

    for header in ("", "Basic token", "Bearer", "Bearer    ", "token"):
        headers = {"Authorization": header} if header else {}
        response = client.get("/personal-memory", headers=headers)
        assert response.status_code == 401


def test_remember_duplicate_returns_validation_error_not_server_error(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MEMORY_DB", tmp_path / "memory.db")
    _auth(monkeypatch, "account-a")
    client = _client()
    headers = {"Authorization": "Bearer token"}
    client.put("/personal-memory/settings", headers=headers, json={"enabled": True})
    created = client.post("/personal-memory", headers=headers, json={
        "category": "preference", "content": "I prefer concise technical explanations"
    })
    assert created.status_code == 200

    duplicate = client.post("/personal-memory/command", headers=headers, json={
        "command": "Remember that I prefer concise technical explanations"
    })
    assert duplicate.status_code == 422
    assert len(client.get("/personal-memory", headers=headers).json()["memories"]) == 1
