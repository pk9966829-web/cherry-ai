"""Security, account isolation, and idempotency tests for connector dispatch."""
import pytest
from fastapi import HTTPException

import connectors_dispatch_api as dispatch


@pytest.fixture
def receipt_db(tmp_path, monkeypatch):
    monkeypatch.setenv("CHERRY_CONNECTORS_DB_PATH", str(tmp_path / "dispatch.db"))


def test_write_requires_payload_bound_confirmation(receipt_db, monkeypatch):
    monkeypatch.setattr(dispatch, "_account", lambda authorization: {"user_id": "acct-a"})
    monkeypatch.setattr(dispatch, "_dispatch", lambda *args: pytest.fail("unconfirmed action must not dispatch"))
    req = dispatch.ConnectorDispatchRequest(
        connector_id="google_gmail", operation="send",
        payload={"recipient": "person@example.com", "body": "Hello"},
        idempotency_key="send-action-key-0001",
    )
    with pytest.raises(HTTPException) as error:
        dispatch.dispatch_connector_action(req, authorization="token")
    assert error.value.status_code == 403


def test_confirmation_must_match_exact_payload(receipt_db, monkeypatch):
    monkeypatch.setattr(dispatch, "_account", lambda authorization: {"user_id": "acct-a"})
    monkeypatch.setattr(dispatch, "_dispatch", lambda *args: pytest.fail("mismatched action must not dispatch"))
    payload = {"recipient": "person@example.com", "body": "Hello"}
    req = dispatch.ConnectorDispatchRequest(
        connector_id="google_gmail", operation="send", payload=payload,
        idempotency_key="send-action-key-0002",
        confirmation_digest=dispatch.confirmation_digest("acct-a", "google_gmail", "send", {"recipient": "other@example.com", "body": "Hello"}),
    )
    with pytest.raises(HTTPException) as error:
        dispatch.dispatch_connector_action(req, authorization="token")
    assert error.value.status_code == 403


def test_successful_action_is_idempotent_and_receipt_is_account_scoped(receipt_db, monkeypatch):
    monkeypatch.setattr(dispatch, "_account", lambda authorization: {"user_id": "acct-a"})
    calls = []
    monkeypatch.setattr(dispatch, "_dispatch", lambda *args: calls.append(args) or {
        "success": True, "message_id": "provider-message-123"
    })
    payload = {"recipient": "person@example.com", "body": "Hello"}
    req = dispatch.ConnectorDispatchRequest(
        connector_id="google_gmail", operation="send", payload=payload,
        idempotency_key="send-action-key-0003",
        confirmation_digest=dispatch.confirmation_digest("acct-a", "google_gmail", "send", payload),
    )
    first = dispatch.dispatch_connector_action(req, authorization="token")
    second = dispatch.dispatch_connector_action(req, authorization="token")
    assert first["receipt"]["status"] == "completed"
    assert first["receipt"]["result_reference"] == "provider-message-123"
    assert second["replayed"] is True
    assert len(calls) == 1

    monkeypatch.setattr(dispatch, "_account", lambda authorization: {"user_id": "acct-b"})
    assert dispatch.list_connector_receipts(20, authorization="token")["receipts"] == []


def test_reusing_idempotency_key_for_different_payload_is_rejected(receipt_db, monkeypatch):
    monkeypatch.setattr(dispatch, "_account", lambda authorization: {"user_id": "acct-a"})
    monkeypatch.setattr(dispatch, "_dispatch", lambda *args: {"success": True})
    first_payload = {"query": "invoice"}
    first = dispatch.ConnectorDispatchRequest(
        connector_id="google_gmail", operation="search", payload=first_payload,
        idempotency_key="search-action-key-0001",
    )
    dispatch.dispatch_connector_action(first, authorization="token")
    second = dispatch.ConnectorDispatchRequest(
        connector_id="google_gmail", operation="search", payload={"query": "payroll"},
        idempotency_key="search-action-key-0001",
    )
    with pytest.raises(HTTPException) as error:
        dispatch.dispatch_connector_action(second, authorization="token")
    assert error.value.status_code == 409


def test_unknown_payload_fields_are_rejected_before_dispatch(receipt_db, monkeypatch):
    monkeypatch.setattr(dispatch, "_account", lambda authorization: {"user_id": "acct-a"})
    monkeypatch.setattr(dispatch, "_dispatch", lambda *args: pytest.fail("invalid payload must not dispatch"))
    req = dispatch.ConnectorDispatchRequest(
        connector_id="google_calendar", operation="list_events",
        payload={"max_results": 5, "authorization": "attacker-controlled"},
        idempotency_key="calendar-list-key-0001",
    )
    with pytest.raises(HTTPException) as error:
        dispatch.dispatch_connector_action(req, authorization="token")
    assert error.value.status_code == 422

def test_confirmation_digest_cannot_be_reused_across_accounts(receipt_db, monkeypatch):
    monkeypatch.setattr(dispatch, "_account", lambda authorization: {"user_id": "acct-b"})
    monkeypatch.setattr(dispatch, "_dispatch", lambda *args: pytest.fail("cross-account approval must not dispatch"))
    payload = {"recipient": "person@example.com", "body": "Hello"}
    req = dispatch.ConnectorDispatchRequest(
        connector_id="google_gmail", operation="send", payload=payload,
        idempotency_key="send-action-key-0004",
        confirmation_digest=dispatch.confirmation_digest("acct-a", "google_gmail", "send", payload),
    )
    with pytest.raises(HTTPException) as error:
        dispatch.dispatch_connector_action(req, authorization="token")
    assert error.value.status_code == 403

def test_failed_dispatch_leaves_non_replayable_failure_receipt(receipt_db, monkeypatch):
    monkeypatch.setattr(dispatch, "_account", lambda authorization: {"user_id": "acct-a"})
    def fail_dispatch(*args):
        raise HTTPException(status_code=502, detail="provider unavailable")
    monkeypatch.setattr(dispatch, "_dispatch", fail_dispatch)
    req = dispatch.ConnectorDispatchRequest(
        connector_id="google_gmail", operation="search", payload={"query": "invoice"},
        idempotency_key="search-action-key-0002",
    )
    with pytest.raises(HTTPException) as error:
        dispatch.dispatch_connector_action(req, authorization="token")
    assert error.value.status_code == 502
    receipts = dispatch.list_connector_receipts(20, authorization="token")["receipts"]
    assert receipts[0]["status"] == "failed"
    with pytest.raises(HTTPException) as replay_error:
        dispatch.dispatch_connector_action(req, authorization="token")
    assert replay_error.value.status_code == 409

def test_receipts_never_expose_or_persist_request_content(receipt_db, monkeypatch):
    monkeypatch.setattr(dispatch, "_account", lambda authorization: {"user_id": "acct-private"})
    secret_body = "sensitive message body that must not enter receipt storage"
    monkeypatch.setattr(dispatch, "_dispatch", lambda *args: {
        "success": True, "message_id": "provider-message-safe-ref", "body": secret_body
    })
    payload = {"recipient": "person@example.com", "body": secret_body}
    req = dispatch.ConnectorDispatchRequest(
        connector_id="google_gmail", operation="send", payload=payload,
        idempotency_key="send-private-receipt-0001",
        confirmation_digest=dispatch.confirmation_digest("acct-private", "google_gmail", "send", payload),
    )
    dispatch.dispatch_connector_action(req, authorization="token")
    receipts = dispatch.list_connector_receipts(20, authorization="token")
    assert secret_body not in repr(receipts)
    with dispatch._connect() as db:
        columns = {row["name"] for row in db.execute("PRAGMA table_info(connector_action_receipts)")}
        stored = db.execute("SELECT * FROM connector_action_receipts").fetchone()
    assert "payload" not in columns and "body" not in columns and "access_token" not in columns
    assert secret_body not in repr(dict(stored))


def test_idempotency_keys_are_isolated_between_accounts(receipt_db, monkeypatch):
    current_account = {"user_id": "acct-a"}
    monkeypatch.setattr(dispatch, "_account", lambda authorization: dict(current_account))
    calls = []
    monkeypatch.setattr(dispatch, "_dispatch", lambda *args: calls.append(args) or {"success": True})
    req = dispatch.ConnectorDispatchRequest(
        connector_id="google_gmail", operation="search", payload={"query": "invoice"},
        idempotency_key="shared-search-key-0001",
    )
    dispatch.dispatch_connector_action(req, authorization="token")
    current_account["user_id"] = "acct-b"
    second = dispatch.dispatch_connector_action(req, authorization="token")
    assert second["replayed"] is False
    assert len(calls) == 2
