import pytest

import check_production_endpoint
import test_smtp_delivery


def test_endpoint_diagnostic_rejects_non_https_and_embedded_credentials():
    with pytest.raises(ValueError, match="HTTPS URL"):
        check_production_endpoint.check_endpoint("http://api.example.com")
    with pytest.raises(ValueError, match="HTTPS URL"):
        check_production_endpoint.check_endpoint("https://user:password@api.example.com")


def test_endpoint_diagnostic_checks_expected_dns_ip_before_connecting(monkeypatch):
    monkeypatch.setattr(
        check_production_endpoint.socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(None, None, None, None, ("203.0.113.10", 443))],
    )
    with pytest.raises(RuntimeError, match="expected deployment IP"):
        check_production_endpoint.check_endpoint("https://api.example.com", expected_ip="203.0.113.11")


def test_smtp_diagnostic_uses_starttls_and_sends_only_minimal_message(monkeypatch):
    calls = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            calls.append(("connect", host, port, timeout))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            calls.append(("ehlo",))

        def starttls(self, context):
            calls.append(("starttls", bool(context.check_hostname)))

        def login(self, username, password):
            calls.append(("login", username, password))

        def send_message(self, message):
            calls.append(("send", message["To"], message["Subject"], message.get_content()))

    monkeypatch.setattr(test_smtp_delivery.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setenv("VOSI_SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("VOSI_SMTP_PORT", "587")
    monkeypatch.setenv("VOSI_SMTP_USERNAME", "diagnostic-user")
    monkeypatch.setenv("VOSI_SMTP_PASSWORD", "test-only-secret")
    monkeypatch.setenv("VOSI_SMTP_FROM", "noreply@example.test")

    test_smtp_delivery.send_test_email("ops@example.test", timeout=9)

    assert calls[0] == ("connect", "smtp.example.test", 587, 9)
    assert ("starttls", True) in calls
    assert ("login", "diagnostic-user", "test-only-secret") in calls
    assert any(item[0] == "send" and item[1] == "ops@example.test" for item in calls)


def test_smtp_diagnostic_rejects_unsupported_port(monkeypatch):
    monkeypatch.setenv("VOSI_SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("VOSI_SMTP_PORT", "2525")
    monkeypatch.setenv("VOSI_SMTP_USERNAME", "user")
    monkeypatch.setenv("VOSI_SMTP_PASSWORD", "password")
    monkeypatch.setenv("VOSI_SMTP_FROM", "noreply@example.test")
    with pytest.raises(ValueError, match="only implicit TLS port 465"):
        test_smtp_delivery.send_test_email("ops@example.test")
