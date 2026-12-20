"""Part 4.1 fail-closed security policy regression tests."""
import pytest

from orchestration.security import (
    SecurityPolicyError,
    constant_time_secret_matches,
    resolve_single_tenant_account,
    validate_admin_secret,
    validate_service_secret,
)


def test_single_tenant_identity_comes_only_from_server_configuration():
    assert resolve_single_tenant_account(None, "account-owner") == "account-owner"
    assert resolve_single_tenant_account("account-owner", "account-owner") == "account-owner"


def test_single_tenant_identity_cannot_be_chosen_by_the_client():
    with pytest.raises(SecurityPolicyError) as denied:
        resolve_single_tenant_account("attacker-account", "account-owner")
    assert denied.value.status_code == 403


def test_single_tenant_mode_fails_closed_without_bound_identity():
    with pytest.raises(SecurityPolicyError) as disabled:
        resolve_single_tenant_account("client-chosen-account", None)
    assert disabled.value.status_code == 503


@pytest.mark.parametrize("configured", ["", "bad id", "a" * 101])
def test_invalid_server_account_binding_is_rejected(configured):
    with pytest.raises(SecurityPolicyError) as error:
        resolve_single_tenant_account(None, configured)
    assert error.value.status_code == 503


def test_admin_secret_must_be_long_distinct_and_non_placeholder():
    service = "service-token-with-more-than-thirty-two-characters"
    validate_admin_secret(service, "admin-token-with-more-than-thirty-two-characters")
    for invalid in (
        "short",
        service,
        "x" * 40,
        "changeme" + "x" * 30,
    ):
        with pytest.raises(SecurityPolicyError):
            validate_admin_secret(service, invalid)


def test_secret_comparison_requires_exact_secret():
    assert constant_time_secret_matches("expected", "expected")
    assert not constant_time_secret_matches("expected-extra", "expected")
    assert not constant_time_secret_matches(None, "expected")


@pytest.mark.parametrize(
    "secret",
    ["", "short", "x" * 40, "replace_with_a_real_secret" + "A" * 20, " " + "aB3!" * 10],
)
def test_service_secret_rejects_missing_weak_or_placeholder_values(secret):
    with pytest.raises(SecurityPolicyError) as error:
        validate_service_secret(secret)
    assert error.value.status_code == 503


def test_service_secret_accepts_a_distinct_high_diversity_value():
    validate_service_secret("service-token-with-more-than-32-characters")


def test_security_audit_records_privileged_registry_changes_without_credentials(tmp_path):
    from security_audit import SecurityAudit

    audit = SecurityAudit(tmp_path / "security-audit.db")
    audit.record("orchestration.specialist_registered", subject_id="research_helper")
    audit.record("orchestration.admin_access_denied", outcome="denied")

    events = audit.list_events()
    assert [event["event_type"] for event in events] == [
        "orchestration.admin_access_denied",
        "orchestration.specialist_registered",
    ]
    assert events[0]["outcome"] == "denied"
    assert events[1]["subject_id"] == "research_helper"
    assert all("token" not in str(event).lower() for event in events)


@pytest.mark.parametrize("identifier", ["", "contains whitespace", "line\nbreak", "x" * 81, "ümlaut"])
def test_security_audit_rejects_unsafe_identifiers(tmp_path, identifier):
    from security_audit import SecurityAudit

    audit = SecurityAudit(tmp_path / "security-audit.db")
    with pytest.raises(ValueError):
        audit.record("orchestration.specialist_registered", subject_id=identifier)


def test_security_audit_rejects_unapproved_event_and_invalid_outcome(tmp_path):
    from security_audit import SecurityAudit

    audit = SecurityAudit(tmp_path / "security-audit.db")
    with pytest.raises(ValueError):
        audit.record("orchestration.raw_request_logged")
    with pytest.raises(ValueError):
        audit.record("orchestration.admin_access_denied", outcome="secret")
