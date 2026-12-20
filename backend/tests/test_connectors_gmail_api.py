"""Contract and permission tests for account-scoped Gmail connector endpoints."""
import pytest
from fastapi import HTTPException

import connectors_gmail_api as gmail


def test_send_requires_confirmation(monkeypatch):
    monkeypatch.setattr(gmail, "_account", lambda authorization: {"user_id": "acct-a"})
    monkeypatch.setattr(gmail, "_gmail_service", lambda *args: pytest.fail("service must not be called"))
    with pytest.raises(HTTPException) as error:
        gmail.send_message(gmail.GmailSendRequest(recipient="person@example.com", body="Hello", confirmed=False), authorization="token")
    assert error.value.status_code == 403


def test_send_validates_recipient(monkeypatch):
    monkeypatch.setattr(gmail, "_account", lambda authorization: {"user_id": "acct-a"})
    monkeypatch.setattr(gmail, "_gmail_service", lambda *args: pytest.fail("service must not be called"))
    with pytest.raises(HTTPException) as error:
        gmail.send_message(gmail.GmailSendRequest(recipient="bad-address", body="Hello", confirmed=True), authorization="token")
    assert error.value.status_code == 422


def test_search_is_account_scoped_and_count_bounded(monkeypatch):
    observed = {}
    class Messages:
        def list(self, **kwargs):
            observed.update(kwargs)
            return type("Call", (), {"execute": lambda self: {"messages": []}})()
    class Users:
        def messages(self):
            return Messages()
    service = type("Service", (), {"users": lambda self: Users()})()
    monkeypatch.setattr(gmail, "_account", lambda authorization: {"user_id": "acct-b"})
    monkeypatch.setattr(gmail, "_gmail_service", lambda user_id, scope: service)
    response = gmail.search_messages(gmail.GmailSearchRequest(query="from:hello@example.com", count=25), authorization="bearer")
    assert response["account_id"] == "acct-b"
    assert observed["userId"] == "me"
    assert observed["maxResults"] == 25



def test_service_restores_persisted_token_expiry(monkeypatch):
    from datetime import datetime, timezone
    expiry = datetime(2099, 1, 2, 3, 4, tzinfo=timezone.utc)
    captured = {}
    class FakeCredentials:
        def __init__(self, **kwargs):
            captured.update(kwargs)
            self.valid = True
    monkeypatch.setattr(gmail, "load_credentials", lambda *args: {
        "token": "access", "refresh_token": "refresh", "token_uri": "uri",
        "client_id": "client", "client_secret": "secret",
        "scopes": [gmail.READ_SCOPE], "expiry": expiry.isoformat(),
    })
    monkeypatch.setattr(gmail, "Credentials", FakeCredentials)
    monkeypatch.setattr(gmail, "build", lambda *args, **kwargs: "service")
    assert gmail._gmail_service("acct-a", gmail.READ_SCOPE) == "service"
    assert captured["expiry"] == expiry
