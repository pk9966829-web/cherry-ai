"""Tests for encrypted and account-isolated connector credential storage."""
import json

import pytest
from cryptography.fernet import Fernet

import connectors_token_store as store


@pytest.fixture
def credential_store(tmp_path, monkeypatch):
    monkeypatch.setenv("CHERRY_CONNECTORS_DB_PATH", str(tmp_path / "connectors.sqlite3"))
    monkeypatch.setenv("CHERRY_CONNECTORS_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))


def test_credentials_round_trip_and_metadata_is_safe(credential_store):
    result = store.save_credentials("account-A", "google_gmail",
                                    {"access_token": "secret", "refresh_token": "refresh"},
                                    ["gmail.readonly"])
    assert result["status"] == "connected"
    assert store.load_credentials("account-A", "google_gmail") == {
        "access_token": "secret", "refresh_token": "refresh"
    }
    metadata = store.connection_metadata("account-A")["google_gmail"]
    assert metadata["scopes"] == ["gmail.readonly"]
    assert "access_token" not in json.dumps(metadata)
    assert "refresh_token" not in json.dumps(metadata)


def test_credentials_are_isolated_between_accounts(credential_store):
    store.save_credentials("account-A", "google_gmail", {"refresh_token": "A"}, [])
    store.save_credentials("account-B", "google_gmail", {"refresh_token": "B"}, [])
    assert store.load_credentials("account-A", "google_gmail") == {"refresh_token": "A"}
    assert store.load_credentials("account-B", "google_gmail") == {"refresh_token": "B"}
    assert store.load_credentials("account-C", "google_gmail") is None


def test_disconnect_removes_only_matching_account(credential_store):
    store.save_credentials("account-A", "google_gmail", {"token": "A"}, [])
    store.save_credentials("account-B", "google_gmail", {"token": "B"}, [])
    assert store.disconnect("account-A", "google_gmail") is True
    assert store.load_credentials("account-A", "google_gmail") is None
    assert store.load_credentials("account-B", "google_gmail") == {"token": "B"}
    assert store.disconnect("account-A", "google_gmail") is False


def test_missing_encryption_key_fails_closed(credential_store, monkeypatch):
    monkeypatch.delenv("CHERRY_CONNECTORS_ENCRYPTION_KEY")
    with pytest.raises(store.ConnectorCredentialError, match="not configured"):
        store.save_credentials("account-A", "google_gmail", {"token": "x"}, [])


def test_invalid_encryption_key_fails_closed(credential_store, monkeypatch):
    monkeypatch.setenv("CHERRY_CONNECTORS_ENCRYPTION_KEY", "not-a-valid-fernet-key")
    with pytest.raises(store.ConnectorCredentialError, match="valid Fernet"):
        store.load_credentials("account-A", "google_gmail")


def test_oauth_state_is_account_bound_and_single_use(credential_store):
    state = store.issue_oauth_state("account-A", "google_gmail")
    assert store.consume_oauth_state(state, "account-B", "google_gmail") is False
    assert store.consume_oauth_state(state, "account-A", "google_gmail") is False


def test_oauth_state_validates_and_consumes_once(credential_store):
    state = store.issue_oauth_state("account-A", "google_gmail")
    assert store.consume_oauth_state(state, "account-A", "google_gmail") is True
    assert store.consume_oauth_state(state, "account-A", "google_gmail") is False


def test_oauth_state_rejects_invalid_lifetime(credential_store):
    with pytest.raises(ValueError):
        store.issue_oauth_state("account-A", "google_gmail", ttl_seconds=10)
