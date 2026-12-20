"""Phase 14.3 multi-client encrypted profile synchronization contract."""

import pytest

from identity_store import IdentityError, IdentityStore


SECRET = "phase14-sync-test-secret-at-least-32-characters"
PASSWORD = "correct horse battery"


def _verified(store: IdentityStore, email: str):
    account, code = store.create_account(email, PASSWORD, SECRET)
    store.verify_email(email, code, SECRET)
    return account["user_id"]


def test_two_client_sessions_use_revision_conflicts_and_recover_from_latest(tmp_path):
    store = IdentityStore(tmp_path / "identity.sqlite3")
    user_id = _verified(store, "sync-owner@example.test")
    _, desktop_session = store.login("sync-owner@example.test", PASSWORD)
    _, android_session = store.login("sync-owner@example.test", PASSWORD)

    assert store.authenticate(desktop_session)["user_id"] == user_id
    assert store.authenticate(android_session)["user_id"] == user_id

    profile_v1 = {
        "version": 1, "algorithm": "AES-256-GCM",
        "nonce": "bm9uY2UtMDAwMDAwMDA=", "ciphertext": "Y2lwaGVydGV4dC12MQ==",
        "key_id": "account-profile-key-v1",
    }
    saved = store.put_profile(user_id, 0, profile_v1)
    assert saved["revision"] == 1

    # Android has an older local revision and must not silently overwrite desktop.
    stale_profile = dict(profile_v1, ciphertext="Y2lwaGVydGV4dC1zdGFsZQ==")
    with pytest.raises(IdentityError) as conflict:
        store.put_profile(user_id, 0, stale_profile)
    assert conflict.value.status_code == 409

    latest = store.get_profile(user_id)
    assert latest["revision"] == 1
    assert latest["encrypted_profile"] == profile_v1

    profile_v2 = dict(profile_v1, ciphertext="Y2lwaGVydGV4dC12Mg==")
    saved_v2 = store.put_profile(user_id, latest["revision"], profile_v2)
    assert saved_v2["revision"] == 2
    assert store.get_profile(user_id)["encrypted_profile"] == profile_v2


def test_profile_sync_isolated_between_two_accounts(tmp_path):
    store = IdentityStore(tmp_path / "identity.sqlite3")
    account_a = _verified(store, "sync-a@example.test")
    account_b = _verified(store, "sync-b@example.test")
    envelope = {
        "version": 1, "algorithm": "AES-256-GCM",
        "nonce": "bm9uY2UtMDAwMDAwMDA=", "ciphertext": "cHJpdmF0ZS1jaXBoZXJ0ZXh0",
        "key_id": "account-profile-key-v1",
    }

    store.put_profile(account_a, 0, envelope)
    assert store.get_profile(account_b)["revision"] == 0
    assert store.get_profile(account_b)["encrypted_profile"] is None
    assert store.get_profile(account_a)["encrypted_profile"] == envelope
