"""Phase 12.1 regression tests for account-scoped identity data and sessions."""

import pytest

from identity_store import IdentityError, IdentityStore


@pytest.fixture
def identity_store(tmp_path):
    return IdentityStore(tmp_path / "identity.sqlite3")


def _verified_user(store: IdentityStore, email: str, password: str = "correct horse battery"):
    challenge_secret = "test-only-challenge-secret-which-is-long-enough"
    account, code = store.create_account(email, password, challenge_secret)
    verified = store.verify_email(email, code, challenge_secret)
    assert verified["user_id"] == account["user_id"]
    return account


def _login(store: IdentityStore, email: str, password: str = "correct horse battery"):
    account, token = store.login(email, password)
    return account, token


def test_encrypted_profile_isolation_between_accounts(identity_store):
    user_a = _verified_user(identity_store, "a@example.test")
    user_b = _verified_user(identity_store, "b@example.test")

    envelope_a = {"version": 1, "algorithm": "AES-256-GCM", "nonce": "nonce-a", "ciphertext": "cipher-a"}
    envelope_b = {"version": 1, "algorithm": "AES-256-GCM", "nonce": "nonce-b", "ciphertext": "cipher-b"}
    identity_store.put_profile(user_a["user_id"], 0, envelope_a)
    identity_store.put_profile(user_b["user_id"], 0, envelope_b)

    assert identity_store.get_profile(user_a["user_id"])["encrypted_profile"] == envelope_a
    assert identity_store.get_profile(user_b["user_id"])["encrypted_profile"] == envelope_b
    assert identity_store.get_profile(user_a["user_id"])["revision"] == 1
    assert identity_store.get_profile(user_b["user_id"])["revision"] == 1


def test_profile_revision_conflict_is_scoped_to_owning_account(identity_store):
    user_a = _verified_user(identity_store, "revision-a@example.test")
    user_b = _verified_user(identity_store, "revision-b@example.test")
    envelope = {"version": 1, "algorithm": "AES-256-GCM", "nonce": "n", "ciphertext": "c"}

    identity_store.put_profile(user_a["user_id"], 0, envelope)
    # User B's revision remains independent; A's update must not make B conflict.
    saved_b = identity_store.put_profile(user_b["user_id"], 0, envelope)
    assert saved_b["revision"] == 1
    with pytest.raises(IdentityError) as error:
        identity_store.put_profile(user_a["user_id"], 0, envelope)
    assert error.value.status_code == 409


def test_revoking_one_account_session_does_not_revoke_another(identity_store):
    _verified_user(identity_store, "session-a@example.test")
    _verified_user(identity_store, "session-b@example.test")
    _, token_a = _login(identity_store, "session-a@example.test")
    _, token_b = _login(identity_store, "session-b@example.test")

    identity_store.revoke_session(token_a)
    with pytest.raises(IdentityError) as error:
        identity_store.authenticate(token_a)
    assert error.value.status_code == 401
    assert identity_store.authenticate(token_b)["email"] == "session-b@example.test"


def test_unverified_account_cannot_create_authenticated_session(identity_store):
    identity_store.create_account(
        "pending@example.test", "correct horse battery", "test-only-challenge-secret-which-is-long-enough"
    )
    with pytest.raises(IdentityError) as error:
        identity_store.login("pending@example.test", "correct horse battery")
    assert error.value.status_code == 403
