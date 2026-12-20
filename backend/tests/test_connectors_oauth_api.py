"""Security/API tests for Google OAuth PKCE connector lifecycle."""
from datetime import datetime, timezone
from urllib.parse import urlparse, parse_qs

import pytest
from fastapi import HTTPException
from cryptography.fernet import Fernet

import connectors_oauth_api as oauth
import connectors_token_store as store


@pytest.fixture
def oauth_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("CHERRY_CONNECTORS_DB_PATH", str(tmp_path / "oauth.sqlite3"))
    monkeypatch.setenv("CHERRY_CONNECTORS_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("CHERRY_CONNECTORS_OAUTH_REDIRECT_URI", "https://cherry.example/connectors/oauth/callback")
    monkeypatch.setattr(oauth, "_account", lambda authorization: {"user_id": "account-1"})


class FakeCredentials:
    token = "access-token"
    refresh_token = "refresh-token"
    token_uri = "https://oauth2.googleapis.com/token"
    client_id = "test-client-id"
    client_secret = "test-client-secret"
    scopes = ["https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/gmail.send"]
    expiry = datetime.now(timezone.utc)


class FakeFlow:
    def __init__(self, verifier=None):
        self.code_verifier = verifier
        self.redirect_uri = None
        self.credentials = FakeCredentials()
        self.fetch_code = None

    def authorization_url(self, **kwargs):
        self.auth_kwargs = kwargs
        return "https://accounts.google.com/o/oauth2/auth?state=" + kwargs["state"], kwargs["state"]

    def fetch_token(self, code):
        self.fetch_code = code


@pytest.fixture
def fake_flow(monkeypatch):
    created = []
    def factory(config, scopes, code_verifier=None):
        instance = FakeFlow(code_verifier)
        instance.scopes = scopes
        created.append(instance)
        return instance
    monkeypatch.setattr(oauth.Flow, "from_client_config", factory)
    return created


def test_oauth_start_uses_pkce_and_account_bound_state(oauth_environment, fake_flow):
    result = oauth.start_oauth("google_gmail", authorization="session")
    assert result["success"] is True
    assert result["expires_in"] == 600
    flow = fake_flow[0]
    assert flow.code_verifier
    assert flow.redirect_uri == "https://cherry.example/connectors/oauth/callback"
    assert flow.auth_kwargs["access_type"] == "offline"
    assert flow.auth_kwargs["prompt"] == "consent"
    assert result["authorization_url"].startswith("https://accounts.google.com/")


def test_oauth_callback_exchanges_code_and_encrypts_tokens(oauth_environment, fake_flow):
    started = oauth.start_oauth("google_gmail", authorization="session")
    state = parse_qs(urlparse(started["authorization_url"]).query)["state"][0]
    result = oauth.oauth_callback(code="authorization-code", state=state, error=None)
    assert result["success"] is True
    assert result["status"] == "connected"
    saved = store.load_credentials("account-1", "google_gmail")
    assert saved["token"] == "access-token"
    assert saved["refresh_token"] == "refresh-token"
    assert "access-token" not in str(store.connection_metadata("account-1"))


def test_oauth_callback_state_is_single_use(oauth_environment, fake_flow):
    started = oauth.start_oauth("google_gmail", authorization="session")
    state = parse_qs(urlparse(started["authorization_url"]).query)["state"][0]
    oauth.oauth_callback(code="code", state=state, error=None)
    with pytest.raises(HTTPException) as error:
        oauth.oauth_callback(code="code", state=state, error=None)
    assert error.value.status_code == 400


def test_oauth_start_rejects_unknown_connector(oauth_environment):
    with pytest.raises(HTTPException) as error:
        oauth.start_oauth("not-a-connector", authorization="session")
    assert error.value.status_code == 404


def test_oauth_configuration_fails_closed(oauth_environment, monkeypatch):
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET")
    with pytest.raises(HTTPException) as error:
        oauth.start_oauth("google_gmail", authorization="session")
    assert error.value.status_code == 503


def test_oauth_callback_rejects_missing_code_on_denial(oauth_environment):
    with pytest.raises(HTTPException) as error:
        oauth.oauth_callback(code=None, state=None, error="access_denied")
    assert error.value.status_code == 400

def test_disconnect_revokes_provider_token_before_deleting_local_credentials(monkeypatch):
    disconnected = []
    monkeypatch.setattr(oauth, "load_credentials", lambda user_id, connector_id: {"refresh_token": "refresh-secret"})
    monkeypatch.setattr(oauth, "disconnect", lambda user_id, connector_id: disconnected.append((user_id, connector_id)) or True)
    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): return False
    monkeypatch.setattr("urllib.request.urlopen", lambda request, timeout: Response())
    assert oauth.revoke_connector("acct-a", "google_gmail") is True
    assert disconnected == [("acct-a", "google_gmail")]


def test_disconnect_preserves_credentials_when_provider_revocation_fails(monkeypatch):
    disconnected = []
    monkeypatch.setattr(oauth, "load_credentials", lambda user_id, connector_id: {"refresh_token": "refresh-secret"})
    monkeypatch.setattr(oauth, "disconnect", lambda *args: disconnected.append(args) or True)
    def fail_request(request, timeout):
        raise OSError("provider unavailable")
    monkeypatch.setattr("urllib.request.urlopen", fail_request)
    with pytest.raises(RuntimeError, match="stored credentials were retained"):
        oauth.revoke_connector("acct-a", "google_gmail")
    assert disconnected == []


def test_oauth_scope_validation_rejects_missing_or_unrequested_permissions(oauth_environment):
    expected = oauth._CONNECTOR_SCOPES["google_gmail"]
    assert oauth.validate_granted_scopes("google_gmail", list(reversed(expected))) == sorted(expected)
    with pytest.raises(HTTPException) as missing:
        oauth.validate_granted_scopes("google_gmail", [expected[0]])
    assert missing.value.status_code == 403
    with pytest.raises(HTTPException) as excessive:
        oauth.validate_granted_scopes("google_gmail", expected + ["https://www.googleapis.com/auth/gmail.modify"])
    assert excessive.value.status_code == 403
    with pytest.raises(HTTPException) as unverifiable:
        oauth.validate_granted_scopes("google_gmail", None)
    assert unverifiable.value.status_code == 403


def test_oauth_callback_does_not_persist_credentials_when_granted_scopes_differ(oauth_environment, fake_flow, monkeypatch):
    started = oauth.start_oauth("google_gmail", authorization="session")
    state = parse_qs(urlparse(started["authorization_url"]).query)["state"][0]
    monkeypatch.setattr(FakeCredentials, "scopes", ["https://www.googleapis.com/auth/gmail.readonly"])
    with pytest.raises(HTTPException) as error:
        oauth.oauth_callback(code="authorization-code", state=state, error=None)
    assert error.value.status_code == 403
    assert store.load_credentials("account-1", "google_gmail") is None
