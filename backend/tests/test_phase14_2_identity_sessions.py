"""Phase 14.2 account-session lifecycle contract regressions."""

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

import identity_store as identity_store_module
from identity_store import IdentityError, IdentityStore


CHALLENGE_SECRET = "phase14-test-challenge-secret-at-least-32-chars"
PASSWORD = "correct horse battery"


def _verified_account(store: IdentityStore, email: str):
    account, code = store.create_account(email, PASSWORD, CHALLENGE_SECRET)
    verified = store.verify_email(email, code, CHALLENGE_SECRET)
    assert verified["user_id"] == account["user_id"]
    return account


def test_one_account_can_keep_independent_sessions_per_client(tmp_path):
    store = IdentityStore(tmp_path / "identity.sqlite3")
    _verified_account(store, "multi-device@example.test")

    _, desktop_token = store.login("multi-device@example.test", PASSWORD)
    _, android_token = store.login("multi-device@example.test", PASSWORD)

    assert store.authenticate(desktop_token)["user_id"] == store.authenticate(android_token)["user_id"]
    store.revoke_session(android_token)

    with pytest.raises(IdentityError) as revoked:
        store.authenticate(android_token)
    assert revoked.value.status_code == 401
    assert store.authenticate(desktop_token)["email"] == "multi-device@example.test"


def test_expired_session_is_rejected_across_all_clients(tmp_path, monkeypatch):
    store = IdentityStore(tmp_path / "identity.sqlite3")
    _verified_account(store, "expiry@example.test")
    _, token = store.login("expiry@example.test", PASSWORD)

    future = datetime.now(timezone.utc) + timedelta(days=31)
    monkeypatch.setattr(identity_store_module, "_now", lambda: future)

    with pytest.raises(IdentityError, match="invalid, expired or revoked") as error:
        store.authenticate(token)
    assert error.value.status_code == 401


def test_session_token_is_never_persisted_in_plaintext(tmp_path):
    database = tmp_path / "identity.sqlite3"
    store = IdentityStore(database)
    _verified_account(store, "hashed-token@example.test")
    _, token = store.login("hashed-token@example.test", PASSWORD)

    with sqlite3.connect(database) as connection:
        rows = connection.execute(
            "SELECT token_hash FROM identity_sessions"
        ).fetchall()

    assert len(rows) == 1
    stored_hash = rows[0][0]
    assert stored_hash != token
    assert len(stored_hash) == 64
    assert all(character in "0123456789abcdef" for character in stored_hash)
