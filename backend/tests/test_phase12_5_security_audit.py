"""Phase 12.5 privacy, retention, and boundedness tests for security audit events."""

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from security_audit import SecurityAudit


def test_audit_records_only_allowlisted_privacy_preserving_fields(tmp_path):
    audit = SecurityAudit(tmp_path / "audit.sqlite3")
    audit.record(
        "device.linked",
        actor_id="opaque-account-id",
        subject_id="opaque-device-id",
        outcome="success",
    )
    event = audit.list_events()[0]
    assert set(event) == {
        "event_id", "event_type", "actor_id", "subject_id", "outcome", "occurred_at"
    }
    assert event["event_type"] == "device.linked"
    assert event["actor_id"] == "opaque-account-id"
    assert event["subject_id"] == "opaque-device-id"
    assert "token" not in repr(event).lower()
    assert "password" not in repr(event).lower()


def test_audit_rejects_arbitrary_events_outcomes_and_unbounded_identifiers(tmp_path):
    audit = SecurityAudit(tmp_path / "audit.sqlite3")
    with pytest.raises(ValueError):
        audit.record("request.body.logged")
    with pytest.raises(ValueError):
        audit.record("device.linked", outcome="secret")
    with pytest.raises(ValueError):
        audit.record("device.linked", actor_id="x" * 81)
    with pytest.raises(ValueError):
        audit.record("device.linked", actor_id="")


def test_audit_query_limit_is_bounded(tmp_path):
    audit = SecurityAudit(tmp_path / "audit.sqlite3")
    for limit in (0, 501, True):
        with pytest.raises(ValueError):
            audit.list_events(limit=limit)


def test_audit_retention_removes_events_older_than_ninety_days(tmp_path):
    path = tmp_path / "audit.sqlite3"
    audit = SecurityAudit(path)
    audit.record("account.session_created", actor_id="account-a")
    with sqlite3.connect(path) as db:
        old = (datetime.now(timezone.utc) - timedelta(days=91)).isoformat()
        db.execute(
            """INSERT INTO security_audit_events
               (event_id, event_type, actor_id, subject_id, outcome, occurred_at)
               VALUES ('old-event', 'account.session_created', 'account-a', NULL, 'success', ?)""",
            (old,),
        )
    audit.record("account.session_revoked", actor_id="account-a")
    ids = {event["event_id"] for event in audit.list_events()}
    assert "old-event" not in ids



def test_identity_session_lifecycle_emits_audit_events_without_credentials(tmp_path):
    from identity_store import IdentityStore

    store = IdentityStore(tmp_path / "identity-audit.sqlite3")
    secret = "audit-test-challenge-secret-long-enough"
    account, code = store.create_account("audit@example.test", "correct horse battery", secret)
    store.verify_email("audit@example.test", code, secret)
    _, token = store.login("audit@example.test", "correct horse battery")
    store.revoke_session(token)

    events = store.audit.list_events()
    kinds = {event["event_type"] for event in events}
    assert {"account.email_verified", "account.session_created", "account.session_revoked"} <= kinds
    serialized = repr(events)
    assert token not in serialized
    assert "audit@example.test" not in serialized
    assert account["user_id"] in serialized
