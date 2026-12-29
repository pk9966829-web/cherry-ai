import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import browser_agent_approval as tickets
import browser_agent_policy as policy


def test_context_ticket_binds_action_session_and_payload(monkeypatch):
    ticket = tickets.approve("fill_field", "session-a", "Search", "blue shoes")
    assert tickets.consume(ticket, "fill_field", "session-a", "Search", "blue shoes")
    assert not tickets.consume(ticket, "fill_field", "session-a", "Search", "other")
    assert not tickets.consume(ticket, "fill_field", "session-b", "Search", "blue shoes")
    assert not tickets.consume(ticket, "fill_field", "session-a", "Search", "blue shoes")


def test_context_ticket_rejects_wrong_action_and_single_use():
    ticket = tickets.approve("click_text", "session-a", "Read article", None)
    assert not tickets.consume(ticket, "navigate", "session-a", "Read article", None)
    assert tickets.consume(ticket, "click_text", "session-a", "Read article", None)
    assert not tickets.consume(ticket, "click_text", "session-a", "Read article", None)


def test_ticket_expiry(monkeypatch):
    ticket = tickets.approve("navigate", "session-a", "https://example.org", None)
    entry = tickets._TICKETS[tickets._digest(ticket)]
    entry["expires"] = 0
    assert not tickets.consume(ticket, "navigate", "session-a", "https://example.org", None)


def test_navigation_preview_requires_contextual_approval(monkeypatch):
    monkeypatch.setattr(policy, "validate_public_https_url", lambda url: url)
    assert policy.preview("navigate", "https://example.org")["approval_required"]


def test_context_approval_api_rejects_shared_secrets_until_origin_ui_exists(monkeypatch):
    import browser_agent_api as api
    monkeypatch.setenv("CHERRY_BROWSER_AGENT_TOKEN", "browser-secret")
    monkeypatch.setenv("CHERRY_BROWSER_CONTEXT_APPROVAL_TOKEN", "human-approval-secret")
    request = api.BrowserContextApprovalRequest(action="click_text", session_id="s1", target="Article")
    for approval_secret in ("human-approval-secret", "wrong"):
        try:
            api.browser_context_approve(request, "browser-secret", approval_secret)
        except Exception as exc:
            assert getattr(exc, "status_code", None) == 410
        else:
            raise AssertionError("A shared secret must not issue a browser approval ticket")


def test_context_approval_api_rejects_low_risk_and_blocked_actions(monkeypatch):
    import browser_agent_api as api
    monkeypatch.setenv("CHERRY_BROWSER_AGENT_TOKEN", "browser-secret")
    monkeypatch.setenv("CHERRY_BROWSER_CONTEXT_APPROVAL_TOKEN", "human-approval-secret")
    for action in ("inspect", "purchase"):
        request = api.BrowserContextApprovalRequest(action=action, session_id="s1")
        try:
            api.browser_context_approve(request, "browser-secret", "human-approval-secret")
        except Exception as exc:
            assert getattr(exc, "status_code", None) == 410
        else:
            raise AssertionError(f"Unexpected approval ticket for {action}")
